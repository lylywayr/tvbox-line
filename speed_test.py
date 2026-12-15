#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""家庭网络测速：对 config.json 里的接口源实测「取片单 → 解析播放地址 → 拉首片」速度
输出：
  docs/speed.json  —— 每站测速明细 + 排行
  docs/fast.json   —— 按实测速度排序的单仓配置（测出速度的在前，未测的在后）
用法：python3 speed_test.py [--src URL] [--workers 10] [--out docs] [--no-push] [--limit N]
"""
import os, sys, re, json, time, argparse, datetime, subprocess, urllib.parse
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import pipeline as P

SRC = 'https://raw.githubusercontent.com/lylywayr/tvbox-auto/main/docs/local.json'
UA_PLAYER = 'okhttp/3.15.0'

def http(url, timeout=8, max_bytes=300000, headers=None):
    h = {'User-Agent': UA_PLAYER, 'Accept': '*/*', 'Accept-Encoding': 'identity'}
    if headers: h.update(headers)
    req = __import__('urllib.request').request.Request(P.qurl(url), headers=h)
    t0 = time.time()
    with P._opener().open(req, timeout=timeout) as r:
        ttfb_t = time.time() - t0
        first = r.read(1)
        data = first
        while len(data) < max_bytes:
            chunk = r.read(min(65536, max_bytes - len(data)))
            if not chunk: break
            data += chunk
        total = time.time() - t0
        return r.status, data, ttfb_t, total

def extract_play_urls(cfg_item):
    urls = []
    pu = cfg_item.get('vod_play_url') or ''
    for ep in re.split(r'#', pu):
        m = re.search(r'\$(https?://[^\s$#]+)', ep)
        if m: urls.append(m.group(1))
    return urls

def test_site(site):
    api = site['api']
    name = site['name']
    r = {'name': name[:28], 'type': site['type'], 'ok': False, 'ttfb_ms': None, 'kbps': None, 'host': '', 'note': ''}
    try:
        # 1) 取第一页片单
        u = api if 'ac=' in api else api + ('&' if '?' in api else '?') + 'ac=videolist&pg=1'
        j = None
        for attempt in range(2):
            try:
                st, b, _, _ = http(u, timeout=9, max_bytes=3_000_000)
                j = json.loads(b.decode('utf-8', 'ignore'))
                break
            except Exception as e:
                if '403' in str(e) or 'timed out' in str(e).lower():
                    time.sleep(0.8); continue
                raise
        if not j: r['note'] = '列表接口失败'; return r
        lst = j.get('list') or []
        if not lst: r['note'] = '空列表'; return r
        v = lst[0]
        urls = extract_play_urls(v)
        if not urls:
            try:
                d = json.loads(http(api + ('&' if '?' in api else '?') + 'ac=detail&ids=' + str(v.get('vod_id')), timeout=8, max_bytes=2_500_000)[1].decode('utf-8', 'ignore'))
                urls = extract_play_urls((d.get('list') or [{}])[0])
            except Exception:
                pass
        if not urls:
            r['note'] = '无播放地址'; return r
        # 2) 优选 m3u8 / 直链
        m3u8s = [x for x in urls if '.m3u8' in x.lower()]
        target = m3u8s[0] if m3u8s else urls[0]
        r['host'] = urllib.parse.urlsplit(target).netloc
        if '.m3u8' in target.lower() or 'm3u8' in target.lower():
            st, b, ttfb, tot = http(target, timeout=8, max_bytes=65536)
            if st != 200 or b'#EXT' not in b:
                r['note'] = f'playlist http{st} 非m3u8'; return r
            text = b.decode('utf-8', 'ignore')
            if '#EXT-X-STREAM-INF' in text:
                lines = [x.strip() for x in text.splitlines() if x.strip() and not x.startswith('#')]
                if lines:
                    target = urllib.parse.urljoin(target, lines[0])
                    st, b, ttfb, tot = http(target, timeout=8, max_bytes=65536)
                    text = b.decode('utf-8', 'ignore')
            lines = [x.strip() for x in text.splitlines() if x.strip()]
            seg = None
            for i, ln in enumerate(lines):
                if ln.startswith('#EXTINF') and i + 1 < len(lines) and not lines[i + 1].startswith('#'):
                    seg = lines[i + 1]; break
            if not seg:
                segs = [x for x in lines if not x.startswith('#')]
                seg = segs[0] if segs else None
            if not seg:
                r['note'] = 'm3u8 无分片'; return r
            seg_url = urllib.parse.urljoin(target, seg)
            r['host'] = urllib.parse.urlsplit(seg_url).netloc
            st, data, ttfb, tot = http(seg_url, timeout=9, max_bytes=262144)
            if st != 200 or not data:
                r['note'] = f'分片 http{st}'; return r
        else:
            # 直链（mp4/ts 或解析页）
            if any(x in target.lower() for x in ('/share/', 'mgtv.com', '.html')):
                r['note'] = '解析/网页型地址'; return r
            try:
                st, data, ttfb, tot = http(target, timeout=9, max_bytes=262144, headers={'Range': 'bytes=0-262143'})
            except Exception:
                origin = urllib.parse.urlsplit(target).scheme + '://' + urllib.parse.urlsplit(target).netloc + '/'
                st, data, ttfb, tot = http(target, timeout=9, max_bytes=262144, headers={'Range': 'bytes=0-262143', 'Referer': origin})
            if st not in (200, 206) or not data:
                r['note'] = f'直链 http{st}'; return r
        dl = max(tot - ttfb, 0.001)
        kbps = int(len(data) * 8 / dl / 1000)
        r.update({'ok': True, 'ttfb_ms': int(ttfb * 1000), 'kbps': kbps, 'note': f'{len(data)//1024}KB'})
    except Exception as e:
        r['note'] = P.short(e, 60)
    return r

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=SRC)
    ap.add_argument('--workers', type=int, default=10)
    ap.add_argument('--out', default=str(BASE / 'docs'))
    ap.add_argument('--no-push', action='store_true')
    ap.add_argument('--limit', type=int, default=0)
    args = ap.parse_args()
    if args.src.startswith('http'):
        b = P.fetch_smart(args.src, timeout=20, max_bytes=6_000_000)[2]
    else:
        b = Path(args.src).read_bytes()
    cfg = json.loads(b.decode('utf-8', 'ignore'))
    sites = cfg.get('sites') or []
    targets = [s for s in sites if s['type'] in (0, 1)]
    if args.limit: targets = targets[:args.limit]
    print(f'[{time.strftime("%H:%M:%S")}] speed test {len(targets)} type0/1 sites, workers={args.workers}', flush=True)
    t0 = time.time()
    results = []
    with ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(test_site, s): s for s in targets}
        done = 0
        for f in as_completed(futs):
            try: r = f.result()
            except Exception as e: r = {'name': futs[f]['name'][:28], 'type': futs[f]['type'], 'ok': False, 'note': P.short(e, 50)}
            results.append(r)
            done += 1
            if done % 30 == 0: print(f'  {done}/{len(targets)} {time.time()-t0:.0f}s ok={sum(1 for x in results if x["ok"])}', flush=True)
    ok = [r for r in results if r['ok']]
    ok.sort(key=lambda r: r['kbps'] or 0, reverse=True)
    speeds = [r['kbps'] for r in ok]
    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    stats = {
        'generated_at': now, 'probe_from': 'home-ubuntu (家庭宽带)', 'elapsed_s': round(time.time() - t0, 1),
        'tested': len(targets), 'ok': len(ok),
        'median_kbps': sorted(speeds)[len(speeds)//2] if speeds else None,
        'avg_kbps': int(sum(speeds)/len(speeds)) if speeds else None,
        'results': ok + [r for r in results if not r['ok']],
    }
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    (out / 'speed.json').write_text(json.dumps(stats, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    # fast.json：按实测速度排序的站点顺序（ok 的按 kbps 降序在前）
    ok_names = [r['name'] for r in ok]
    order = {r['name']: i for i, r in enumerate(ok)}
    fast_sites = sorted(cfg['sites'], key=lambda s: (0, order.get(s['name'][:28], 10**6)) if order.get(s['name'][:28]) is not None else (1, 0))
    fast = dict(cfg); fast['sites'] = fast_sites
    (out / 'fast.json').write_text(json.dumps(fast, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'[{time.strftime("%H:%M:%S")}] done ok={len(ok)}/{len(targets)} median={stats["median_kbps"]}kbps avg={stats["avg_kbps"]}kbps elapsed={stats["elapsed_s"]}s', flush=True)
    print('top10:', [(r['name'], r['kbps'], r['ttfb_ms']) for r in ok[:10]], flush=True)
    if not args.no_push:
        try:
            subprocess.run(['git', '-C', str(BASE), 'pull', '-q', '--rebase', 'origin', 'main'], timeout=60)
            subprocess.run(['git', '-C', str(BASE), 'add', 'docs/speed.json', 'docs/fast.json'], check=True)
            r = subprocess.run(['git', '-C', str(BASE), 'commit', '-q', '-m', f'speed: 家庭宽带测速 {now}'], capture_output=True, text=True)
            if r.returncode == 0:
                p = subprocess.run(['git', '-C', str(BASE), 'push', '-q', 'origin', 'main'], timeout=90)
                print('git push rc', p.returncode, flush=True)
            else:
                print('nothing to commit', flush=True)
        except Exception as e:
            print('push failed:', P.short(str(e), 120), flush=True)

if __name__ == '__main__':
    main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""影视仓环境模拟测速：用 drpy-node（drpyS 引擎，端口 5757）跑 type3 的 drpy JS 爬虫源
链路：ext 规则写入 spider/js → /api/<id> 首页 → 分类列表 → 详情 → 播放地址 → 拉流测速
输出合并进 docs/speed.json / docs/fast.json（带断点续跑 state/spider_speed_state.json）
用法：python3 spider_speed.py [--workers 6] [--limit 0] [--no-push]
"""
import os, sys, re, json, time, hashlib, argparse, threading, datetime, subprocess, urllib.parse
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import pipeline as P

DRPY_BASE = os.environ.get('DRPY_BASE', 'http://127.0.0.1:5757')
DRPY_HOME = os.environ.get('DRPY_HOME', '/root/drpy-node')
JSDIR = Path(DRPY_HOME) / 'spider/js'
STATE = BASE / 'state'
STATE_F = STATE / 'spider_speed_state.json'


def drpy_api(module, **params):
    qs = urllib.parse.urlencode(params)
    u = f'{DRPY_BASE}/api/{urllib.parse.quote(module)}' + ('?' + qs if qs else '')
    st, _, b = P.fetch(u, timeout=30, max_bytes=3_000_000)
    return json.loads(b.decode('utf-8', 'ignore'))


def http_stream(url, timeout=8, max_bytes=262144, headers=None):
    import urllib.request
    h = {'User-Agent': 'okhttp/3.15.0', 'Accept': '*/*', 'Accept-Encoding': 'identity'}
    if headers: h.update(headers)
    req = urllib.request.Request(P.qurl(url), headers=h)
    t0 = time.time()
    with P._opener().open(req, timeout=timeout) as r:
        ttfb_t = time.time() - t0
        data = r.read(1)
        while len(data) < max_bytes:
            chunk = r.read(min(65536, max_bytes - len(data)))
            if not chunk: break
            data += chunk
        tot = time.time() - t0
        return r.status, data, ttfb_t, tot


def measure_url(g, timeout=8):
    """对播放地址测速：m3u8 解到首个分片；直链 Range 取 256KB；返回 (ok, kbps, ttfb_ms, note)"""
    try:
        target = g
        if '.m3u8' in target.lower() or 'm3u8' in target.lower():
            st, b, ttfb_t, tot = http_stream(target, timeout=8, max_bytes=65536)
            if st != 200 or b'#EXT' not in b:
                return False, None, None, f'playlist http{st}'
            text = b.decode('utf-8', 'ignore')
            if '#EXT-X-STREAM-INF' in text:
                lines = [x.strip() for x in text.splitlines() if x.strip() and not x.startswith('#')]
                if lines:
                    target = urllib.parse.urljoin(target, lines[0])
                    st, b, ttfb_t, tot = http_stream(target, timeout=8, max_bytes=65536)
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
                return False, None, None, 'm3u8 无分片'
            seg_url = urllib.parse.urljoin(target, seg)
            st, data, ttfb_t, tot = http_stream(seg_url, timeout=9, max_bytes=262144)
            if st != 200 or not data:
                return False, None, None, f'分片 http{st}'
        else:
            if any(x in target.lower() for x in ('/share/', 'mgtv.com', '.html')):
                return False, None, None, '解析/网页型地址'
            try:
                st, data, ttfb_t, tot = http_stream(target, timeout=9, max_bytes=262144, headers={'Range': 'bytes=0-262143'})
            except Exception:
                p = urllib.parse.urlsplit(target)
                origin = p.scheme + '://' + p.netloc + '/'
                st, data, ttfb_t, tot = http_stream(target, timeout=9, max_bytes=262144, headers={'Range': 'bytes=0-262143', 'Referer': origin})
            if st not in (200, 206) or not data:
                return False, None, None, f'直链 http{st}'
        dl = max(tot - ttfb_t, 0.001)
        kbps = int(len(data) * 8 / dl / 1000)
        return True, kbps, int(ttfb_t * 1000), f'{len(data)//1024}KB'
    except Exception as e:
        return False, None, None, P.short(str(e), 50)


def first_play_url(v):
    """vod_play_url 形如 '第1集$http://...#第2集$http://...'"""
    pu = v.get('vod_play_url') or ''
    if isinstance(pu, list):
        return None
    for ep in re.split(r'#', pu):
        m = re.search(r'\$([^\s$#]+)', ep)
        if m:
            v = m.group(1).strip()
            if v: return v
    return None


def process_drpy(site):
    name = site['name']
    mid = 'sp_' + hashlib.md5(name.encode()).hexdigest()[:10]
    res = {'name': name[:28], 'type': 3, 'engine': 'drpy', 'ok': False, 'ttfb_ms': None, 'kbps': None, 'host': '', 'note': ''}
    try:
        api = str(site.get('api') or '')
        raw_ext = site.get('ext')
        api_path = api.split('?')[0].lower()
        # 两种写法：① 旧写法 ext=规则 URL（我们的 52 站多是 api=引擎js, ext=规则js）② api 本身就是规则 .js（他的站大量如此）
        if isinstance(raw_ext, str) and raw_ext.startswith('http'):
            rule_url = raw_ext
        elif api_path.endswith('.js'):
            rule_url = api
        else:
            res['note'] = 'ext 非 URL'; return res
        st, _, b = P.fetch(rule_url, timeout=12, max_bytes=600000)
        rule = b.decode('utf-8', 'ignore')
        # cat.js 型 ES module（import ... assets://，影视仓 SpiderFm 用的）drpy-node 跑不了 → 跳过不算失败
        head = rule.lstrip()[:400]
        if head.startswith('import') or 'assets://' in rule[:2000]:
            res['note'] = 'cat.js 型 JS（drpy-node 不支持）'; res['skip'] = True; return res
        if 'rule' not in rule[:3000] and 'export' not in rule[:2000] and 'function' not in rule[:2000]:
            res['note'] = 'ext 非 drpy 规则'; return res
        JSDIR.mkdir(parents=True, exist_ok=True)
        (JSDIR / f'{mid}.js').write_text(rule, encoding='utf-8')
        h = drpy_api(mid)
        cls = h.get('class') or []
        if not cls:
            res['note'] = '首页无分类'; return res
        t = cls[0].get('type_id')
        c = drpy_api(mid, ac='videolist', t=str(t), pg='1')
        lst = c.get('list') or []
        if not lst:
            res['note'] = '分类列表空'; return res
        v = lst[0]
        d = drpy_api(mid, ac='detail', ids=str(v.get('vod_id')))
        dlist = d.get('list') or []
        item = dlist[0] if dlist else v
        purl = first_play_url(item) or first_play_url(v)
        if not purl:
            res['note'] = '无播放地址'; return res
        if '.m3u8' not in purl.lower():
            flag = ''
            froms = item.get('vod_play_from') or v.get('vod_play_from') or ''
            if isinstance(froms, str) and froms: flag = froms.split('$$$')[0]
            try:
                pl = drpy_api(mid, play=purl, flag=flag)
                u2 = pl.get('url') if isinstance(pl, dict) else None
                if isinstance(u2, list) and u2: u2 = u2[0] if isinstance(u2[0], str) else None
                if u2 and u2.startswith('http'): purl = u2
            except Exception:
                pass
        res['host'] = urllib.parse.urlsplit(purl).netloc
        ok, kbps, ttfb, note = measure_url(purl)
        res.update({'ok': ok, 'kbps': kbps, 'ttfb_ms': ttfb, 'note': note})
        return res
    except Exception as e:
        res['note'] = P.short(str(e), 70)
        return res



PYDIR = Path(DRPY_HOME) / 'spider/py'


def process_py(site):
    """hipy 引擎（do=py）跑 .py 蜘蛛"""
    name = site['name']
    mid = 'pp_' + hashlib.md5(name.encode()).hexdigest()[:10]
    res = {'name': name[:28], 'type': 3, 'engine': 'py', 'ok': False, 'ttfb_ms': None, 'kbps': None, 'host': '', 'note': ''}
    try:
        api = str(site['api'])
        st, _, b = P.fetch(api, timeout=15, max_bytes=800000)
        code = b.decode('utf-8', 'ignore')
        if 'class Spider' not in code:
            res['note'] = '非 py 蜘蛛'; return res
        PYDIR.mkdir(parents=True, exist_ok=True)
        (PYDIR / f'{mid}.py').write_text(code, encoding='utf-8')
        h = drpy_api(mid, do='py')
        cls = h.get('class') or []
        lst = h.get('list') or []
        if not lst and cls:
            t = cls[0].get('type_id')
            c = drpy_api(mid, do='py', ac='videolist', t=str(t), pg='1')
            lst = c.get('list') or []
        if not lst and cls:
            t = cls[1].get('type_id') if len(cls) > 1 else cls[0].get('type_id')
            c = drpy_api(mid, do='py', ac='videolist', t=str(t), pg='1')
            lst = c.get('list') or []
        if not lst:
            res['note'] = '列表空'; return res
        v = lst[0]
        d = drpy_api(mid, do='py', ac='detail', ids=str(v.get('vod_id')))
        dl = d.get('list') or []
        item = dl[0] if dl else v
        purl = first_play_url(item) or first_play_url(v)
        if not purl:
            res['note'] = '无播放地址'; return res
        if '.m3u8' not in purl.lower():
            flag = ''
            froms = item.get('vod_play_from') or v.get('vod_play_from') or ''
            if isinstance(froms, str) and froms: flag = froms.split('$$$')[0]
            try:
                pl = drpy_api(mid, do='py', play=purl, flag=flag)
                u2 = pl.get('url') if isinstance(pl, dict) else None
                if isinstance(u2, list) and u2: u2 = u2[0] if isinstance(u2[0], str) else None
                if u2 and u2.startswith('http'): purl = u2
            except Exception:
                pass
        res['host'] = urllib.parse.urlsplit(purl).netloc
        ok, kbps, ttfb, note = measure_url(purl)
        res.update({'ok': ok, 'kbps': kbps, 'ttfb_ms': ttfb, 'note': note})
        return res
    except Exception as e:
        res['note'] = P.short(str(e), 70)
        return res


def process(site):
    api = str(site.get('api') or '').split('?')[0].lower()
    if api.endswith('.py'):
        return process_py(site)
    return process_drpy(site)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--no-push', action='store_true')
    args = ap.parse_args()
    cfg = json.loads((BASE / 'docs/config.json').read_text())
    cands = [s for s in cfg['sites'] if s['type'] == 3 and str(s.get('ext') or '').startswith('http')
             and '.js' in s['api'].lower()]
    cands += [s for s in cfg['sites'] if s['type'] == 3 and str(s['api']).split('?')[0].lower().endswith('.py')]
    if args.limit: cands = cands[:args.limit]
    state = {}
    if STATE_F.exists():
        try: state = json.loads(STATE_F.read_text())
        except Exception: state = {}
    ttl = 6 * 3600
    now = time.time()
    todo = [s for s in cands if not (s['name'] in state and now - state[s['name']].get('ts', 0) < ttl)]
    print(f'[{time.strftime("%H:%M:%S")}] drpy sources: {len(cands)} total, {len(todo)} to test (resume)', flush=True)
    lock = threading.Lock()
    done = 0
    t0 = time.time()
    with ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(process, s): s for s in todo}
        for f in as_completed(futs):
            s = futs[f]
            try: r = f.result()
            except Exception as e: r = {'name': s['name'][:28], 'type': 3, 'engine': 'drpy', 'ok': False, 'note': P.short(str(e), 50)}
            r['ts'] = now
            with lock:
                state[s['name']] = r
                done += 1
                if done % 10 == 0:
                    STATE_F.write_text(json.dumps(state, ensure_ascii=False))
                    okn = sum(1 for v in state.values() if v.get('ok'))
                    print(f'  {done}/{len(todo)} {time.time()-t0:.0f}s ok={okn}', flush=True)
    STATE_F.write_text(json.dumps(state, ensure_ascii=False))
    fresh = {s['name']: state.get(s['name']) for s in cands if s['name'] in state}
    results = list(fresh.values())
    ok = sorted([r for r in results if r.get('ok')], key=lambda r: r.get('kbps') or 0, reverse=True)
    (BASE / 'docs/speed_drpy.json').write_text(json.dumps({
        'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'probe_from': 'home-ubuntu + drpy-node (模拟影视仓 drpy 爬虫)', 'tested': len(results), 'ok': len(ok),
        'results': ok + [r for r in results if not r.get('ok')],
    }, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    sp = json.loads((BASE / 'docs/speed.json').read_text())
    base_res = [r for r in sp.get('results', []) if r.get('engine') not in ('drpy', 'py')]
    merged = base_res + [r for r in results if r.get('ok')] + [r for r in results if not r.get('ok')]
    all_ok = sorted([r for r in merged if r.get('ok')], key=lambda r: r.get('kbps') or 0, reverse=True)
    speeds = [r['kbps'] for r in all_ok]
    sp.update({'results': all_ok + [r for r in merged if not r.get('ok')],
               'ok': len(all_ok), 'tested': len(merged),
               'median_kbps': sorted(speeds)[len(speeds)//2] if speeds else None,
               'avg_kbps': int(sum(speeds)/len(speeds)) if speeds else None,
               'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')})
    (BASE / 'docs/speed.json').write_text(json.dumps(sp, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    order = {r['name']: i for i, r in enumerate(all_ok)}
    fast_sites = sorted(cfg['sites'], key=lambda s: (0, order[s['name'][:28]]) if s['name'][:28] in order else (1, 0))
    fast = dict(cfg); fast['sites'] = fast_sites
    (BASE / 'docs/fast.json').write_text(json.dumps(fast, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'[{time.strftime("%H:%M:%S")}] done drpy tested={len(results)} ok={len(ok)}; combined ok={sp["ok"]} median={sp["median_kbps"]}kbps', flush=True)
    print('drpy top:', [(r['name'], r['kbps'], r['ttfb_ms']) for r in ok[:10]], flush=True)
    if not args.no_push:
        try:
            subprocess.run(['git', '-C', str(BASE), 'pull', '-q', '--rebase', 'origin', 'main'], timeout=60)
            subprocess.run(['git', '-C', str(BASE), 'add', 'docs/speed.json', 'docs/speed_drpy.json', 'docs/fast.json', 'spider_speed.py'], check=True)
            r = subprocess.run(['git', '-C', str(BASE), 'commit', '-q', '-m', f'drpy: 模拟影视仓测速 {len(results)}试/{len(ok)}成'], capture_output=True, text=True)
            if r.returncode == 0:
                p = subprocess.run(['git', '-C', str(BASE), 'push', '-q', 'origin', 'main'], timeout=90)
                print('git push rc', p.returncode, flush=True)
        except Exception as e:
            print('push failed:', P.short(str(e), 120), flush=True)


if __name__ == '__main__':
    main()

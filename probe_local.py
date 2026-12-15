#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地（家庭宽带）二次探活：从本机网络实测每个站点的可达性与延迟
输出：
  docs/local.json        —— 按本机实测延迟排序的合并单仓配置（alive 优先，其次 builtin）
  docs/local_stats.json  —— 本机探活统计 + 延迟榜
用法：python3 probe_local.py [--src URL_OR_FILE] [--workers 64] [--out docs] [--no-push]
"""
import os, sys, json, time, argparse, subprocess, datetime, threading
import urllib.request, urllib.error
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import pipeline as P

SRC_DEFAULT = 'https://raw.githubusercontent.com/lylywayr/tvbox-auto/main/docs/config.json'

def probe_local(site, timeout=7):
    """返回 (state, ms, info): alive 可达 / dead 不可达 / builtin 内嵌无外链"""
    t = site['type']; api = site['api']; ext = site.get('ext')
    t0 = time.time()
    def ms(): return int((time.time() - t0) * 1000)
    try:
        if t in (1, 0, 2):
            u = api if 'ac=' in api else api + ('&' if '?' in api else '?') + 'ac=list'
            st, _, b = P.fetch(u, timeout=timeout, max_bytes=150000)
            if st != 200:
                if 'ac=list' in u:
                    try:
                        st2, _, b2 = P.fetch(u.replace('ac=list', 'ac=videolist'), timeout=timeout, max_bytes=150000)
                        if st2 == 200 and len(b2) > 200:
                            return ('alive', ms(), f'http{st2}')
                    except Exception:
                        pass
                return ('dead', ms(), f'http{st}')
            if t == 1:
                try:
                    j = json.loads(b.decode('utf-8', 'ignore'))
                except Exception:
                    j = None
                if isinstance(j, dict):
                    for path in (('list',), ('data', 'list'), ('result', 'list'), ('data',), ('result',), ('vod',)):
                        v = j
                        for p in path:
                            v = v.get(p) if isinstance(v, dict) else None
                        if isinstance(v, list) and v:
                            return ('alive', ms(), 'json list')
                    return ('dead', ms(), '空列表')
                return ('alive', ms(), 'text') if b'"list"' in b else ('dead', ms(), '非JSON')
            return ('alive', ms(), 'xml') if len(b) > 200 else ('dead', ms(), '内容短')
        elif t == 4:
            st, _, b = P.fetch(api, timeout=timeout, max_bytes=4, headers={'Range': 'bytes=0-3'})
            return ('alive', ms(), f'jar http{st}') if (st in (200, 206) and b[:2] == b'PK') else ('dead', ms(), f'jar {st}')
        else:
            target = P.ext_url(ext) or (api if api.startswith('http') else None)
            if not target:
                return ('builtin', 0, '内嵌')
            st, _, _ = P.fetch(target, timeout=timeout, max_bytes=512, headers={'Range': 'bytes=0-511'})
            if 200 <= st < 400: return ('alive', ms(), f'ext {st}')
            if st < 500: return ('builtin', ms(), f'ext {st}')
            return ('dead', ms(), f'ext {st}')
    except Exception as e:
        return ('dead', ms(), P.short(e, 40))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=SRC_DEFAULT)
    ap.add_argument('--workers', type=int, default=64)
    ap.add_argument('--out', default=str(BASE / 'docs'))
    ap.add_argument('--timeout', type=int, default=7)
    ap.add_argument('--no-push', action='store_true')
    ap.add_argument('--max-sites', type=int, default=0)
    args = ap.parse_args()

    src = args.src
    if src.startswith('http'):
        _, _, b = P.fetch_smart(src, timeout=15, max_bytes=5_000_000)
    else:
        b = Path(src).read_bytes()
    cfg = json.loads(b.decode('utf-8', 'ignore'))
    sites = cfg.get('sites') or []
    if args.max_sites: sites = sites[:args.max_sites]
    print(f'[{time.strftime("%H:%M:%S")}] local probe of {len(sites)} sites, workers={args.workers}, timeout={args.timeout}s', flush=True)

    res = []
    lock = threading.Lock()
    t0 = time.time()
    with ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(probe_local, s, args.timeout): i for i, s in enumerate(sites)}
        done = 0
        for f in as_completed(futs):
            i = futs[f]
            try: st, ms, info = f.result()
            except Exception: st, ms, info = 'dead', 0, 'err'
            res.append((i, st, ms, info))
            done += 1
            if done % 200 == 0: print(f'  {done}/{len(sites)} {time.time()-t0:.0f}s', flush=True)
    res.sort(key=lambda x: x[0])
    alive = builtin = dead = 0
    lat = []
    for i, st, ms, info in res:
        if st == 'alive': alive += 1; lat.append((ms, sites[i]['name'], sites[i]['type'], info))
        elif st == 'builtin': builtin += 1
        else: dead += 1
    lat.sort()
    # 输出：alive 按延迟升序 + builtin 原序（附探活状态不写入站点字段，只排序/筛选）
    good_idx = [i for (i, st, ms, info) in res if st == 'alive']
    good_idx.sort(key=lambda i: next(ms for (j, st, ms, info) in res if j == i))
    builtin_idx = [i for (i, st, ms, info) in res if st == 'builtin']
    local_sites = [sites[i] for i in good_idx] + [sites[i] for i in builtin_idx]
    out = dict(cfg); out['sites'] = local_sites
    outdir = Path(args.out); outdir.mkdir(parents=True, exist_ok=True)
    (outdir / 'local.json').write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    stats = {
        'generated_at': now, 'probe_from': 'home-ubuntu (家庭宽带)', 'elapsed_s': round(time.time() - t0, 1),
        'total': len(sites), 'alive': alive, 'builtin': builtin, 'dead': dead,
        'alive_avg_ms': int(sum(x[0] for x in lat) / len(lat)) if lat else None,
        'alive_median_ms': lat[len(lat) // 2][0] if lat else None,
        'fastest': [{'name': nm[:24], 'type': tp, 'ms': ms, 'info': info} for ms, nm, tp, info in lat[:40]],
    }
    (outdir / 'local_stats.json').write_text(json.dumps(stats, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'[{time.strftime("%H:%M:%S")}] done alive={alive} builtin={builtin} dead={dead} avg={stats["alive_avg_ms"]}ms median={stats["alive_median_ms"]}ms elapsed={stats["elapsed_s"]}s', flush=True)
    if not args.no_push:
        try:
            subprocess.run(['git', '-C', str(BASE), 'pull', '-q', '--rebase', 'origin', 'main'], timeout=60)
            subprocess.run(['git', '-C', str(BASE), 'add', 'docs/local.json', 'docs/local_stats.json'], check=True)
            r = subprocess.run(['git', '-C', str(BASE), 'commit', '-q', '-m', f'local: 家庭宽带探活 {now}'], capture_output=True, text=True)
            if r.returncode == 0:
                p = subprocess.run(['git', '-C', str(BASE), 'push', '-q', 'origin', 'main'], timeout=90)
                print('git push rc', p.returncode, flush=True)
            else:
                print('nothing to commit', flush=True)
        except Exception as e:
            print('push failed:', P.short(str(e), 120), flush=True)

if __name__ == '__main__':
    main()

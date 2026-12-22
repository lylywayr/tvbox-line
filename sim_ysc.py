#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""影视仓环境模拟：按影视仓的加载方式（多仓→单仓→站点）对精选配置做全链路测试
链路：多仓 urls/storeHouse → 单仓 sites → 首页/分类列表 → 详情 → 播放地址 → 拉流测速
引擎：type0/1 直连 maccms；type3 .py 走 drpy-node hipy 引擎；type3 drpy JS 走 drpyS 引擎
输出：docs/ysc_report.json
"""
import sys, json, time, argparse, datetime, threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import pipeline as P
import speed_test as ST
import spider_speed as SS


def load_multi(multi_src):
    """模拟影视仓读取多仓配置：优先 urls，其次 storeHouse"""
    if multi_src.startswith('http'):
        b = P.fetch_smart(multi_src, timeout=15, max_bytes=1_000_000)[2]
    else:
        b = Path(multi_src).read_bytes()
    j = P.jloads(b)
    if not isinstance(j, dict):
        return None, '多仓配置解析失败'
    urls = []
    if isinstance(j.get('urls'), list):
        for x in j['urls']:
            if isinstance(x, dict) and x.get('url'): urls.append((x.get('name') or '', x['url']))
            elif isinstance(x, str): urls.append(('', x))
    if not urls and isinstance(j.get('storeHouse'), list):
        for x in j['storeHouse']:
            if isinstance(x, dict) and x.get('sourceUrl'): urls.append((x.get('sourceName') or '', x['sourceUrl']))
    if not urls:
        return None, '多仓配置里没有可用地址'
    return {'entries': urls, 'has_storehouse': isinstance(j.get('storeHouse'), list)}, ''


def load_single(url, local_fallback=None):
    """读取单仓配置：先试本地 docs/ysc/<name>.json（GH workflow 里不吃 gh-proxy 缓存/网络），再走 URL"""
    try:
        _u = str(url)
        if '/docs/ysc/' in _u:
            _lp = BASE / 'docs/ysc' / _u.split('/docs/ysc/', 1)[1].split('?')[0]
            if _lp.exists() and _lp.suffix == '.json':
                _j = P.jloads(_lp.read_bytes())
                if isinstance(_j, dict) and isinstance(_j.get('sites'), list):
                    return _j
    except Exception:
        pass
    try:
        b = P.fetch_smart(url, timeout=15, max_bytes=5_000_000)[2]
        j = P.jloads(b)
        if isinstance(j, dict) and isinstance(j.get('sites'), list):
            return j
    except Exception:
        pass
    if local_fallback and Path(local_fallback).exists():
        return P.jloads(Path(local_fallback).read_bytes())
    return None


def site_key(s):
    """站点去重键：多仓里分组仓可能复用同一站点"""
    ext = s.get('ext')
    if isinstance(ext, (dict, list)):
        ext = json.dumps(ext, sort_keys=True, ensure_ascii=False, default=str)
    return (str(s.get('api') or s.get('url') or ''), str(ext or ''), str(s.get('name') or ''), int(s.get('type') or 0))


def run_site(s):
    r = {'name': s['name'], 'type': s['type'], 'key': list(site_key(s)), 'engine': '', 'ok': False, 'kbps': None, 'ttfb_ms': None, 'note': ''}
    try:
        if s['type'] in (0, 1):
            r['engine'] = 'api'
            x = ST.test_site(s)
        elif s['type'] == 3:
            api = str(s['api']).split('?')[0].lower()
            if api.startswith('csp_'):
                r['engine'] = 'csp'; r['skip'] = True; r['note'] = '影视仓 dex 内置爬虫，模拟环境不跑'
                return r
            if api.endswith('.py'):
                r['engine'] = 'py'
                x = SS.process_py(s)
            else:
                r['engine'] = 'drpy'
                x = SS.process_drpy(s)
        else:
            r['note'] = f"type {s['type']} 无法在模拟环境运行"
            return r
        r.update({'ok': bool(x.get('ok')), 'kbps': x.get('kbps'), 'ttfb_ms': x.get('ttfb_ms'), 'note': x.get('note', '')})
        if x.get('skip'):
            r['skip'] = True
    except Exception as e:
        r['note'] = P.short(str(e), 70)
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--multi', default=str(BASE / 'docs/multi-pro.json'))
    ap.add_argument('--fallback-single', default=str(BASE / 'docs/pro.json'))
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--no-push', action='store_true')
    args = ap.parse_args()
    t0 = time.time()
    info, err = load_multi(args.multi)
    if err:
        print('多仓加载失败:', err); sys.exit(2)
    print(f"[{time.strftime('%H:%M:%S')}] 多仓加载 OK: {len(info['entries'])} 个仓, storeHouse={info['has_storehouse']}")
    # 影视仓多仓：逐仓加载，全部仓的站点去重后统一测
    repo_results = []
    site_map = {}
    site_order = []
    for name, url in info['entries']:
        cfg = load_single(url, args.fallback_single)
        ok = bool(cfg and cfg.get('sites'))
        entry = {'name': name, 'url': url, 'ok': ok, 'sites': len(cfg['sites']) if ok else 0}
        print(f"  仓: {name} -> {'OK' if ok else 'FAIL'} sites={len(cfg['sites']) if ok else 0}")
        if ok and cfg.get('sites'):
            keys = []
            for s in cfg['sites']:
                k = site_key(s)
                keys.append(k)
                if k not in site_map:
                    site_map[k] = s; site_order.append(k)
            entry['keys'] = keys
        repo_results.append(entry)
    sites_all = [site_map[k] for k in site_order]
    if not sites_all:
        print('没有可测站点'); sys.exit(2)
    print(f"[{time.strftime('%H:%M:%S')}] 多仓共 {sum(r['sites'] for r in repo_results)} 站（去重 {len(sites_all)}），开始全链路模拟测试（workers={args.workers}）", flush=True)
    results = []
    lock = threading.Lock(); done = 0
    with ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(run_site, s): s for s in sites_all}
        for f in as_completed(futs):
            r = f.result()
            with lock:
                results.append(r); done += 1
                if done % 10 == 0:
                    okn = sum(1 for x in results if x['ok'])
                    print(f"  {done}/{len(sites_all)} ok={okn} {time.time()-t0:.0f}s", flush=True)
    pos = {k: i for i, k in enumerate(site_order)}
    results.sort(key=lambda r: pos.get(tuple(r.get('key') or ()), 999))
    for r in results:
        r.pop('key', None)
    ok_idx = {i: (None if r.get('skip') else r['ok']) for i, r in enumerate(results)}
    for entry in repo_results:
        keys = entry.pop('keys', None) or []
        entry['ok_sites'] = sum(1 for k in keys if ok_idx.get(pos.get(k)) is True)
        entry['skipped_sites'] = sum(1 for k in keys if ok_idx.get(pos.get(k)) is None)
        entry['unique_sites'] = len(set(keys))
    tested = [r for r in results if not r.get('skip')]
    skipped = [r for r in results if r.get('skip')]
    okn = sum(1 for r in tested if r['ok'])
    by_engine = {}
    for r in tested:
        e = r.get('engine') or 'other'
        d = by_engine.setdefault(e, {'ok': 0, 'fail': 0})
        d['ok' if r['ok'] else 'fail'] += 1
    report = {
        'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'simulator': '影视仓环境模拟 (多仓→单仓→站点 全链路)',
        'elapsed_s': round(time.time() - t0, 1),
        'multi': {'entries': len(info['entries']), 'has_storehouse': info['has_storehouse'], 'repos': repo_results},
        'sites_total': len(results), 'skipped': len(skipped), 'tested': len(tested),
        'ok': okn, 'fail': len(tested) - okn,
        'by_engine': by_engine,
        'results': results,
    }
    (BASE / 'docs/ysc_report.json').write_text(json.dumps(report, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"[{time.strftime('%H:%M:%S')}] 完成: {okn}/{len(tested)} 全链路通过（另跳过 {len(skipped)} 个 csp 内置站）, 引擎 {by_engine}, 耗时 {report['elapsed_s']}s")
    for r in results:
        if not r['ok'] and not r.get('skip'):
            print('   FAIL', r['name'][:20], r['type'], r.get('note', ''))
    if not args.no_push:
        import subprocess
        try:
            subprocess.run(['git', '-C', str(BASE), 'pull', '-q', '--rebase', 'origin', 'main'], timeout=60)
            subprocess.run(['git', '-C', str(BASE), 'add', 'docs/ysc_report.json', 'sim_ysc.py'], check=True)
            r = subprocess.run(['git', '-C', str(BASE), 'commit', '-q', '-m', f'ysc: 影视仓环境模拟测试 {okn}/{len(results)}'], capture_output=True, text=True)
            if r.returncode == 0:
                p = subprocess.run(['git', '-C', str(BASE), 'push', '-q', 'origin', 'main'], timeout=90)
                print('git push rc', p.returncode)
        except Exception as e:
            print('push failed:', P.short(str(e), 100))


if __name__ == '__main__':
    main()

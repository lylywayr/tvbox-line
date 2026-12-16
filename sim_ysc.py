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
    """读取单仓配置"""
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


def run_site(s):
    r = {'name': s['name'], 'type': s['type'], 'engine': '', 'ok': False, 'kbps': None, 'ttfb_ms': None, 'note': ''}
    try:
        if s['type'] in (0, 1):
            r['engine'] = 'api'
            x = ST.test_site(s)
        elif s['type'] == 3:
            api = str(s['api']).split('?')[0].lower()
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
    # 影视仓多仓：逐仓加载（一般只会显示仓列表）
    repo_results = []
    sites_all = []
    for name, url in info['entries']:
        cfg = load_single(url, args.fallback_single)
        ok = bool(cfg and cfg.get('sites'))
        repo_results.append({'name': name, 'url': url, 'ok': ok, 'sites': len(cfg['sites']) if ok else 0})
        print(f"  仓: {name} -> {'OK' if ok else 'FAIL'} sites={len(cfg['sites']) if ok else 0}")
        if ok and cfg.get('sites'):
            sites_all = cfg['sites']
    if not sites_all:
        print('没有可测站点'); sys.exit(2)
    print(f"[{time.strftime('%H:%M:%S')}] 单仓站点 {len(sites_all)}，开始全链路模拟测试（workers={args.workers}）", flush=True)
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
    order = {s['name']: i for i, s in enumerate(sites_all)}
    results.sort(key=lambda r: order.get(r['name'], 999))
    okn = sum(1 for r in results if r['ok'])
    by_engine = {}
    for r in results:
        e = r.get('engine') or 'other'
        d = by_engine.setdefault(e, {'ok': 0, 'fail': 0})
        d['ok' if r['ok'] else 'fail'] += 1
    report = {
        'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'simulator': '影视仓环境模拟 (多仓→单仓→站点 全链路)',
        'elapsed_s': round(time.time() - t0, 1),
        'multi': {'entries': len(info['entries']), 'has_storehouse': info['has_storehouse'], 'repos': repo_results},
        'sites_total': len(results), 'ok': okn, 'fail': len(results) - okn,
        'by_engine': by_engine,
        'results': results,
    }
    (BASE / 'docs/ysc_report.json').write_text(json.dumps(report, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"[{time.strftime('%H:%M:%S')}] 完成: {okn}/{len(results)} 全链路通过, 引擎 {by_engine}, 耗时 {report['elapsed_s']}s")
    for r in results:
        if not r['ok']:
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

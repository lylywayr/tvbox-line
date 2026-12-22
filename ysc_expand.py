#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动扩充：每天从大候选池（docs/config.json ~1500）挑一批没试过的站做体检，
通过的自动收进「主仓附加名单」 state/ysc_expand.json -> accepted[]，build_ysc.py 会把它拼进主仓。

规则：
- 候选：type0/1（http 接口）或 type3 且 api 以 .py/.js 结尾（csp_* 不测）；过成人/外网词；与主仓不重名/不重 api/不重品牌
- 每个 api 只试一次；失败的 7 天后可再试（--retry-days）；通过的不再试
- 排序：type1 接口优先 → type0 → 符合规则的爬虫
- 通过 → accepted 里加一条（key = xp_<md5前8位>），之后每天体检和主仓其他站一样受 ysc_daily 管理（连挂2天会被 excluded 滤掉，复出后回来）
- 状态：state/ysc_expand.json = {"updated_at": ..., "tried": {api: {...}}, "accepted": [site, ...]}
"""
import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import curate as C
import sim_ysc as S

BASE = Path(__file__).resolve().parent
STATE = BASE / 'state'

SITE_FIELDS = ['key', 'name', 'type', 'api', 'searchable', 'quickSearch', 'filterable',
               'changeable', 'style', 'ext', 'playerType', 'timeout']


def load(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8'))
    except Exception:
        return default


def api_key(a):
    return str(a or '').strip()


def testable(s):
    a = str(s.get('api') or '')
    t = s.get('type')
    if a.startswith('csp_'):
        return False
    if t in (0, 1):
        return a.startswith('http')
    if t == 3:
        return a.lower().split('?')[0].endswith(('.py', '.js'))
    return False


def make_site(s, used_keys):
    a = api_key(s.get('api'))
    key = 'xp_' + hashlib.md5(a.encode('utf-8')).hexdigest()[:8]
    if key in used_keys:
        i = 2
        while f'{key}_{i}' in used_keys:
            i += 1
        key = f'{key}_{i}'
    out = {'key': key, 'name': s.get('name'), 'type': s.get('type'), 'api': s.get('api'),
           'searchable': 1, 'quickSearch': 1}
    for k in ('filterable', 'changeable', 'style', 'ext', 'playerType', 'timeout'):
        if s.get(k) not in (None, ''):
            out[k] = s[k]
    used_keys.add(key)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=60)
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--retry-days', type=float, default=3)
    ap.add_argument('--max-accepted', type=int, default=200)
    ap.add_argument('--state', default=str(STATE / 'ysc_expand.json'))
    args = ap.parse_args()

    st = load(args.state, {}) or {}
    tried = st.get('tried') or {}
    accepted = st.get('accepted') or []
    now_ts = time.time()
    today = time.strftime('%Y-%m-%d', time.gmtime())

    main_cfg = load(BASE / 'docs/ysc/main.json', {}) or {}
    main_sites = main_cfg.get('sites') or []
    main_names = {s.get('name') for s in main_sites}
    main_apis = {api_key(s.get('api')) for s in main_sites}
    main_brands = {C.brand(s.get('name') or '') for s in main_sites}
    used_keys = {s.get('key') for s in main_sites} | {s.get('key') for s in accepted}

    cfg = load(BASE / 'docs/config.json', {}) or {}
    pool = cfg.get('sites') or []

    seen_api = set()
    cands = []
    for s in pool:
        if not testable(s):
            continue
        nm = s.get('name') or ''
        a = api_key(s.get('api'))
        if not nm or not a:
            continue
        if nm in main_names or a in main_apis or a in seen_api:
            continue
        if C.is_adult(nm) or C.is_indirect(nm):
            continue
        if C.brand(nm) in main_brands:
            continue
        seen_api.add(a)
        t = tried.get(a)
        if t:
            if t.get('ok'):
                continue
            if now_ts - float(t.get('ts') or 0) <= args.retry_days * 86400:
                continue
        cands.append(s)

    cands.sort(key=lambda s: (0 if s.get('type') == 1 else 1 if s.get('type') == 0 else 2, str(s.get('name'))))
    batch = cands[:args.limit]
    print(f'[ysc_expand] 池={len(pool)} 可试候选={len(cands)} 本轮试={len(batch)} accepted={len(accepted)}')
    if not batch:
        return 0

    results = {}
    with ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(S.run_site, dict(s, key=s.get('key') or api_key(s.get('api')))): s for s in batch}
        for f in as_completed(futs):
            s = futs[f]
            a = api_key(s.get('api'))
            try:
                r = f.result()
            except Exception as e:  # noqa
                r = {'ok': False, 'note': str(e)[:80]}
            results[a] = r
            print('  ', 'OK ' if r.get('ok') else 'FAIL', (s.get('name') or '')[:20], s.get('type'),
                  r.get('kbps'), (r.get('note') or '')[:50])

    # 失败的同一轮再试一次（降网络抖动假失败）
    retry = [s for s in batch if not (results.get(api_key(s.get('api'))) or {}).get('ok')]
    if retry:
        with ThreadPoolExecutor(args.workers) as ex:
            futs2 = {ex.submit(S.run_site, dict(s, key=s.get('key') or api_key(s.get('api')))): s for s in retry}
            for f in as_completed(futs2):
                s = futs2[f]; a = api_key(s.get('api'))
                try:
                    r2 = f.result()
                except Exception as e:  # noqa
                    r2 = {'ok': False, 'note': str(e)[:80]}
                if r2.get('ok'):
                    results[a] = r2
                    print('   RETRY-OK', (s.get('name') or '')[:20], s.get('type'), r2.get('kbps'))

    added = 0
    for s in batch:
        a = api_key(s.get('api'))
        r = results.get(a) or {}
        ok = bool(r.get('ok'))
        t = tried.get(a) or {}
        t.update({'name': s.get('name'), 'ok': ok, 'kbps': r.get('kbps'),
                  'ts': now_ts, 'checked': today,
                  'fails': 0 if ok else int(t.get('fails') or 0) + 1})
        tried[a] = t
        if ok and len(accepted) < args.max_accepted:
            if not any(api_key(x.get('api')) == a for x in accepted):
                accepted.append(make_site(s, used_keys))
                added += 1

    st = {'updated_at': time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()),
          'tried': tried, 'accepted': accepted}
    Path(args.state).write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'[ysc_expand] 本轮通过新增 accepted += {added}（共 {len(accepted)}）；tried 共 {len(tried)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

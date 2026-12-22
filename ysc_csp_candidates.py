#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多源 csp 候选接入（来源：docs/config.json 聚合池，不止某一条多仓线路）：

prepare：从聚合池 csp_* 站里挑候选——
    * 类名在我们镜像的 spider dex 里（docs/ysc/spider.png）
    * 排除工具类（Push/Market/Config/...）与成人/外网词；不与主仓重 api/重名
    * state/ysc_csp_expand.json 记 tried；通过的不再试，失败 3 天后可重试
    * 取前 --limit 个写 /tmp/sp/csp_candidates.json（workflow 把它并进 /tmp/sp/main.json 交 JVM 体检）
apply：读 csp_report.json（JVM 体检结果）→ 通过的把站点写进 state/ysc_expand.json 的 accepted[]（build_ysc 会拼进主仓）
"""
import argparse
import hashlib
import json
import re
import time
import zipfile
from pathlib import Path

import curate as C

BASE = Path(__file__).resolve().parent
STATE = BASE / 'state'
TOOL_CLASSES = {'Push', 'Market', 'Config', 'LocalFile', 'Proxy', 'Init', 'Spider', 'Demo',
                'JSDemo', 'Danmu', 'Wallpaper', 'Samba', 'WebDAV', 'AList', 'Wogg'}


def _classes_of(png):
    z = zipfile.ZipFile(png)
    blob = b''.join(z.read(n) for n in z.namelist() if n.endswith('.dex'))
    return set(m.decode() for m in re.findall(rb'Lcom/github/catvod/spider/([A-Za-z0-9_]+)(?:\$[A-Za-z0-9_]+)?;', blob))


def dex_classes():
    return _classes_of(BASE / 'docs/ysc/spider.png')


def extra_dex_classes():
    """jar_5.png（mymine/CatVodSpider 编出来的 dex）里的类：这些类不在主 spider dex，要靠站点 jar 指向 jar_5"""
    try:
        return _classes_of(BASE / 'docs/ysc/jar_5.png')
    except Exception:
        return set()


def jar5_url():
    try:
        import build_ysc as B
        pub = B.PUBLIC_BASE
        m = load(STATE / 'ysc_mirror.json', {}) or {}
        for md5, fn in (m.get('by_md5') or {}).items():
            if fn == 'jar_5.png':
                return f'{pub}/jar_5.png;md5;{md5}'
    except Exception:
        pass
    return '' 


def site_id(s):
    raw = str(s.get('api')) + '|' + json.dumps(s.get('ext'), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.md5(raw.encode('utf-8')).hexdigest()[:12]


def load(p, d=None):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8'))
    except Exception:
        return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['prepare', 'apply'])
    ap.add_argument('--limit', type=int, default=40)
    ap.add_argument('--out', default='/tmp/sp/csp_candidates.json')
    ap.add_argument('--report', default=str(BASE / 'docs/ysc/csp_report.json'))
    args = ap.parse_args()

    sf = STATE / 'ysc_csp_expand.json'
    st = load(sf, {}) or {}
    tried = st.get('tried') or {}
    acc_f = STATE / 'ysc_expand.json'
    acc = load(acc_f, {}) or {}
    accepted = acc.get('accepted') or []

    if args.cmd == 'prepare':
        have = dex_classes()
        extra = extra_dex_classes() - have
        j5 = jar5_url()
        cfg = load(BASE / 'docs/config.json', {}) or {}
        main = load(BASE / 'docs/ysc/main.json', {}) or {}
        main_apis = {str(s.get('api')) for s in main.get('sites') or []}
        main_names = {s.get('name') for s in main.get('sites') or []}
        acc_apis = {str(s.get('api')) for s in accepted}
        now = time.time()
        cands, seen = [], set()
        for s in cfg.get('sites') or []:
            api = str(s.get('api') or '')
            if not api.startswith('csp_'):
                continue
            cls = api[4:]
            if (cls not in have and cls not in extra) or cls in TOOL_CLASSES:
                continue
            nm = s.get('name') or ''
            if not nm or api in main_apis or api in acc_apis or nm in main_names:
                continue
            if C.is_adult(nm) or C.is_indirect(nm):
                continue
            sid = site_id(s)
            if sid in seen:
                continue
            seen.add(sid)
            t = tried.get(sid)
            if t and (t.get('ok') or now - float(t.get('ts') or 0) <= 3 * 86400):
                continue
            out = {'key': 'xc_' + sid[:8], 'name': nm, 'type': s.get('type') or 3, 'api': api,
                   'searchable': int(s.get('searchable') or 1), 'quickSearch': int(s.get('quickSearch') or 1)}
            for k in ('ext', 'style', 'filterable', 'changeable', 'playerType', 'timeout', 'jar'):
                if s.get(k) not in (None, ''):
                    out[k] = s[k]
            if cls in extra and not out.get('jar') and j5:
                out['jar'] = j5
            cands.append((sid, out))
        cands.sort(key=lambda x: x[1]['name'])
        batch = cands[:args.limit]
        outp = Path(args.out)
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(json.dumps([x[1] for x in batch], ensure_ascii=False), encoding='utf-8')
        st['pending'] = {x[1]['name']: x[0] for x in batch}
        st['tried'] = tried
        sf.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'[csp_expand] 池候选 {len(cands)}，本轮 {len(batch)} → {outp}')
        return 0

    # apply
    rep = load(args.report, []) or []
    pend = st.get('pending') or {}
    cand_by_name = {c.get('name'): c for c in (load(args.out, []) or [])}
    now = time.time()
    today = time.strftime('%Y-%m-%d', time.gmtime())
    added = 0
    for r in rep:
        nm = r.get('name') if isinstance(r, dict) else None
        if nm not in pend:
            continue
        sid = pend[nm]
        ok = bool(r.get('ok'))
        tried[sid] = {'name': nm, 'ok': ok, 'ts': now, 'checked': today}
        if ok and len(accepted) < 200 and not any(site_id(x) == sid for x in accepted):
            c = cand_by_name.get(nm)
            if c:
                accepted.append(c)
                added += 1
    acc['accepted'] = accepted
    acc_f.write_text(json.dumps(acc, ensure_ascii=False, indent=1), encoding='utf-8')
    st['tried'] = tried
    st['pending'] = {}
    sf.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'[csp_expand] apply: 本轮试 {len([1 for r in rep if isinstance(r, dict) and r.get("name") in pend])} 新增 accepted {added}（共 {len(accepted)}）')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

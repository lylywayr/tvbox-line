#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日动态开关：读两份体检报告（sim 模拟 + csp JVM），更新健康状态与排除名单。

规则：
- 报告里 ok → fails=0，并把它从排除名单拿出来（复出）
- 报告里 fail → fails += 1
- skip（cisp_* 在模拟器里被跳过）→ 忽略
- 报告里没有的站 → 不动
- fails >= FAIL_DAYS（默认 2）→ 进 state/ysc_excluded.json，build_ysc 会把它从主仓剔掉
- 兜底：报告为空 / ok 比例太低（< --min-ok-ratio）→ 不改状态，直接退出

状态：state/ysc_health.json
  {"updated_at": "...", "fail_days": 2, "sites": {"<name>": {"fails": n, "ok": bool, "kbps": x, "checked_at": "..."}}}
输出：state/ysc_excluded.json
  {"updated_at": "...", "excluded": ["<name>", ...]}
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
STATE = BASE / 'state'

# 夹具/模拟环境层面的失败（不是站点真的坏）——不计入失败天数
SOFT_SIM = ['ext 非 URL', 'ext 非 drpy 规则', 'cat.js', '解析/网页型地址', 'unknown url type',
            '分片 http206', 'StackOverflow', 'dex 内置爬虫']
SOFT_CSP = ['NoSuchMethodError', 'NoClassDefFoundError', 'StackOverflowError',
            'NullPointerException', 'JSONException', 'cipherSuite']


def _soft_sim(r):
    note = r.get('note') or ''
    return any(x in note for x in SOFT_SIM)


def _soft_csp(r):
    err = r.get('err') or ''
    return any(x in err for x in SOFT_CSP)


def site_id(api, ext=None):
    """稳定 id：api + ext 的 md5 前 12 位（站改名不丢状态）"""
    t = str(api or '').strip()
    if ext not in (None, ''):
        try:
            t += '|' + json.dumps(ext, sort_keys=True, ensure_ascii=False)
        except Exception:
            t += '|' + str(ext)
    return hashlib.md5(t.encode('utf-8')).hexdigest()[:12] if t else ''


def load_name2id():
    try:
        m = json.loads((BASE / 'docs/ysc/main.json').read_text(encoding='utf-8'))
        return {s.get('name'): site_id(s.get('api'), s.get('ext')) for s in (m.get('sites') or []) if s.get('name')}
    except Exception:
        return {}


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8'))
    except Exception:
        return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sim', default=str(BASE / 'docs/ysc_report.json'))
    ap.add_argument('--csp', default=str(BASE / 'docs/ysc/csp_report.json'))
    ap.add_argument('--state', default=str(STATE / 'ysc_health.json'))
    ap.add_argument('--excluded', default=str(STATE / 'ysc_excluded.json'))
    ap.add_argument('--fail-days', type=int, default=2)
    ap.add_argument('--min-ok-ratio', type=float, default=0.25)
    ap.add_argument('--retire-days', type=float, default=30)
    ap.add_argument('--purge-days', type=float, default=180)
    args = ap.parse_args()

    sim = load_json(args.sim) or {}
    csp = load_json(args.csp) or []
    if not isinstance(csp, list):
        csp = []

    results = {}  # name -> {'ok': bool, 'kbps': float|None, 'src': 'sim'|'csp'}
    tested = 0
    for r in (sim.get('results') or []):
        if not isinstance(r, dict) or r.get('skip'):
            continue
        nm = r.get('name')
        if not nm:
            continue
        tested += 1
        results[nm] = {'ok': bool(r.get('ok')), 'kbps': r.get('kbps'), 'src': 'sim', 'soft': _soft_sim(r)}
    for r in csp:
        if not isinstance(r, dict):
            continue
        nm = r.get('name')
        if not nm:
            continue
        tested += 1
        results[nm] = {'ok': bool(r.get('ok')), 'kbps': None, 'src': 'csp', 'soft': _soft_csp(r)}

    okn = sum(1 for v in results.values() if v['ok'])
    ratio = (okn / tested) if tested else 0.0
    print(f'[ysc_daily] 体检结果: tested={tested} ok={okn} ratio={ratio:.2%}')
    if tested < 20 or ratio < args.min_ok_ratio:
        print(f'[ysc_daily] 报告不足或通过率过低（< {args.min_ok_ratio:.0%}），本次不改状态（兜底保留上一版）')
        return 0

    st = load_json(args.state) or {}
    sites = st.get('sites') or {}
    name2id = load_name2id()
    # 迁移：旧版以 name 为 key → 迁到 site_id（entry 里保留 name 供排除名单用）
    migrated = {}
    for k, ent in sites.items():
        nm = ent.get('name') or k
        sid = name2id.get(nm) or (k if (len(k) == 12 and all(c in '0123456789abcdef' for c in k)) else '')
        ent['name'] = nm
        migrated[sid or k] = ent
    sites = migrated
    now = time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime())  # 统一用 UTC（GitHub runner 是 UTC，本地是 CST，口径要一致）

    today = now[:10]
    for nm, res in results.items():
        _sid = name2id.get(nm) or nm
        ent = sites.get(_sid) or {'fails': 0, 'name': nm}
        ent['name'] = nm
        same_day = str(ent.get('checked_at') or '')[:10] == today
        if res['ok']:
            ent['fails'] = 0
            ent['ok'] = True
            if res.get('kbps') is not None:
                ent['kbps'] = res.get('kbps')
        elif res.get('soft'):
            # 夹具/环境限制导致的失败：不算站点的锅，不改 fails
            ent['checked_at'] = now
            ent['src'] = res['src']
            ent.pop('ok', None)
            sites[_sid] = ent
            continue
        else:
            # 同一天多处（GitHub + 本地）跑体检不重复计数
            if not same_day:
                ent['fails'] = int(ent.get('fails') or 0) + 1
            ent['ok'] = False
        ent['checked_at'] = now
        ent['src'] = res['src']
        sites[_sid] = ent

    # 复检复活：被排除超过 7 天的站，放回主仓重新测（每 7 天一轮）；retired 的不复活
    now_ts = time.time()
    for nm, ent in sites.items():
        if ent.get('retired'):
            continue
        if int(ent.get('fails') or 0) >= args.fail_days:
            try:
                ts = time.mktime(time.strptime(str(ent.get('checked_at') or ''), '%Y-%m-%d %H:%M:%S'))
                if now_ts - ts > 7 * 86400:
                    ent['fails'] = 1
            except Exception:
                pass

    # 失效超过 retire-days(30) 天 → retired（永不复活，记入 state/ysc_retired.json；build_ysc 也会滤掉）
    retired_f = STATE / 'ysc_retired.json'
    retired = set()
    try:
        retired = set((load_json(retired_f, {}) or {}).get('names') or [])
    except Exception:
        pass
    # 只有「动态扩充出来的站」（accepted: xp_/xc_）才可以被 retired/清理；源站点（我们 52 + 他的 104 + 豆瓣）永远不 retired
    try:
        _acc = load_json(BASE / 'state/ysc_expand.json', {}) or {}
        dynamic_names = {a.get('name') for a in (_acc.get('accepted') or []) if a.get('name')}
    except Exception:
        dynamic_names = set()
    for nm, ent in sites.items():
        _name = ent.get('name') or nm
        if _name not in dynamic_names:
            continue
        if ent.get('retired') or int(ent.get('fails') or 0) >= args.fail_days:
            try:
                ts = time.mktime(time.strptime(str(ent.get('checked_at') or ''), '%Y-%m-%d %H:%M:%S'))
                if now_ts - ts > args.retire_days * 86400:
                    ent['retired'] = True
                    retired.add(_name)
            except Exception:
                pass
    # 过期清理：retired 超 purge-days(180) 的从状态里删掉；更早的 tried 过期删掉；history 只留最近 120 行
    for k in [k for k, ent in sites.items() if ent.get('retired')]:
        try:
            ts = time.mktime(time.strptime(str(sites[k].get('checked_at') or ''), '%Y-%m-%d %H:%M:%S'))
            if now_ts - ts > args.purge_days * 86400:
                sites.pop(k, None)
        except Exception:
            pass
    try:
        ef = BASE / 'state/ysc_expand.json'
        ed = load_json(ef, {}) or {}
        t = ed.get('tried') or {}
        for k in [k for k, v in t.items() if now_ts - float(v.get('ts') or 0) > 90 * 86400]:
            t.pop(k, None)
        ed['tried'] = t
        ef.write_text(json.dumps(ed, ensure_ascii=False, indent=1), encoding='utf-8')
    except Exception:
        pass
    try:
        hf = STATE / 'ysc_history.jsonl'
        if hf.exists():
            ls = [x for x in hf.read_text(encoding='utf-8').splitlines() if x.strip()][-120:]
            hf.write_text('\n'.join(ls) + '\n', encoding='utf-8')
    except Exception:
        pass
    try:
        retired_f.write_text(json.dumps({'updated_at': now, 'names': sorted(retired)}, ensure_ascii=False, indent=1), encoding='utf-8')
    except Exception:
        pass

    excluded = sorted({ent.get('name') or k for k, ent in sites.items() if int(ent.get('fails') or 0) >= args.fail_days})
    st = {'updated_at': now, 'fail_days': args.fail_days, 'sites': sites}
    Path(args.state).write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding='utf-8')
    Path(args.excluded).write_text(json.dumps({'updated_at': now, 'excluded': excluded}, ensure_ascii=False, indent=1), encoding='utf-8')

    print(f'[ysc_daily] 状态已更新: 站={len(sites)} 连续失败{args.fail_days}天被排除={len(excluded)}')
    if excluded:
        print('[ysc_daily] 排除名单:', ', '.join(excluded[:30]))
    return 0


if __name__ == '__main__':
    sys.exit(main())

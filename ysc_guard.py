#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""体检后守门（生产级）：

- 汇总当天体检结果（sim + csp）→ 写 state/ysc_status.json、追加 state/ysc_history.jsonl
- 生成可观测页：docs/ysc/status.json + docs/ysc/status.html（最近 30 天历史）
- 异常判定（任一命中）：
    * 主仓站数比上次骤减 > 25%
    * 主仓 < 80
    * 体检通过率 < 25%
    * 排除名单一天内暴涨 > 30
  → 回滚 docs/ysc 到上一版（git checkout -- docs/ysc）、写 state/ysc_alert.json、开 GitHub Issue 报警、exit 1
- 正常：写 state/ysc_alert.json = alerts: []
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
STATE = BASE / 'state'
DOCS = BASE / 'docs'


def load(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8'))
    except Exception:
        return default


def make_issue(title, body):
    tok = os.environ.get('ALERT_TOKEN') or os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN')
    repo = os.environ.get('ALERT_REPO') or os.environ.get('GITHUB_REPOSITORY')
    if not tok or not repo:
        print('[guard] 无 GITHUB_TOKEN / GITHUB_REPOSITORY，跳过 Issue')
        return
    owner = repo.split('/')[0] if repo else ''
    if owner:
        body = '@' + owner + ' ' + body
    payload = {'title': title, 'body': body}
    if owner:
        payload['assignees'] = [owner]
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(
        f'https://api.github.com/repos/{repo}/issues', data=data,
        headers={'Authorization': 'Bearer ' + tok, 'Accept': 'application/vnd.github+json',
                 'Content-Type': 'application/json; charset=utf-8'})
    try:
        r = urllib.request.urlopen(req, timeout=20)
        print('[guard] issue created:', r.status)
    except Exception as e:  # noqa
        print('[guard] issue fail:', e)


def main():
    main_cfg = load(DOCS / 'ysc/main.json', {}) or {}
    total = len(main_cfg.get('sites') or [])
    rep = load(DOCS / 'ysc_report.json', {}) or {}
    csp = load(DOCS / 'ysc/csp_report.json', []) or []
    if not isinstance(csp, list):
        csp = []
    csp_ok = sum(1 for x in csp if isinstance(x, dict) and x.get('ok'))
    sim_ok = int(rep.get('ok') or 0)
    sim_tested = int(rep.get('tested') or 0)
    ok = sim_ok + csp_ok
    tested = sim_tested + len(csp)
    ratio = (ok / tested) if tested else 0.0
    ex = load(STATE / 'ysc_excluded.json', {}).get('excluded') or []
    exp = load(STATE / 'ysc_expand.json', {}) or {}
    prev = load(STATE / 'ysc_status.json', {}) or {}
    now = time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime())

    alerts = []
    if prev:
        pt = int(prev.get('main_sites') or 0)
        if pt and total < pt * 0.75:
            alerts.append(f'主仓骤减: {pt} -> {total}')
        d_ex = len(ex) - int(prev.get('excluded') or 0)
        if d_ex > 30:
            alerts.append(f'排除名单暴涨: +{d_ex}')
    if total < 80:
        alerts.append(f'主仓过小: {total}')
    try:
        chk = load(DOCS / 'ysc/structure_check.json', {}) or {}
        grp = {g.get('slug'): g.get('sites') for g in (chk.get('groups') or [])}
        for slug in ('live', 'audio', 'kids', 'vod'):
            if int(grp.get(slug) or 0) < 5:
                alerts.append(f'分组过少 quota: {slug}={grp.get(slug)}')
    except Exception:
        pass
    if tested >= 20 and ratio < 0.25:
        alerts.append(f'体检通过率过低: {ratio:.0%}')

    cur = {
        'updated_at': now, 'main_sites': total, 'tested': tested, 'ok': ok,
        'ratio': round(ratio, 3), 'excluded': len(ex),
        'accepted': len(exp.get('accepted') or []), 'tried': len(exp.get('tried') or {}),
        'alerts': alerts,
    }
    # 历史
    hist = STATE / 'ysc_history.jsonl'
    try:
        with open(hist, 'a', encoding='utf-8') as f:
            f.write(json.dumps({k: cur[k] for k in ('updated_at', 'main_sites', 'tested', 'ok', 'ratio', 'excluded', 'accepted', 'tried')}, ensure_ascii=False) + '\n')
    except Exception:
        pass
    keep = dict(cur)
    keep['prev'] = {k: prev.get(k) for k in ('updated_at', 'main_sites', 'ok', 'tested')} if prev else None
    (STATE / 'ysc_status.json').write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding='utf-8')
    (STATE / 'ysc_alert.json').write_text(json.dumps({'updated_at': now, 'alerts': alerts}, ensure_ascii=False, indent=1), encoding='utf-8')

    # 可观测页
    lines = []
    try:
        for ln in hist.read_text(encoding='utf-8').splitlines()[-30:]:
            try:
                lines.append(json.loads(ln))
            except Exception:
                pass
    except Exception:
        pass
    (DOCS / 'ysc/status.json').write_text(json.dumps({'current': cur, 'history': lines}, ensure_ascii=False, indent=1), encoding='utf-8')
    rows = ''.join(
        f"<tr><td>{x.get('updated_at','')}</td><td>{x.get('main_sites','')}</td><td>{x.get('ok','')}/{x.get('tested','')}</td>"
        f"<td>{int((x.get('ratio') or 0)*100)}%</td><td>{x.get('excluded','')}</td><td>{x.get('accepted','')}</td><td>{x.get('tried','')}</td></tr>"
        for x in lines)
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>智选多仓 · 体检状态</title><style>body{{background:#0d1117;color:#e6edf3;font:14px/1.7 -apple-system,sans-serif;margin:0;padding:24px}}
table{{border-collapse:collapse;width:100%;max-width:860px}}td,th{{border:1px solid #30363d;padding:6px 10px;font-size:13px}}
th{{background:#161b22}}.mut{{color:#8b949e}}a{{color:#58a6ff}}</style></head><body>
<h2>⚡ 智选多仓 · 体检状态</h2>
<p class="mut">最新: {now} UTC · 主仓 {total} 站 · 通过 {ok}/{tested} ({ratio:.0%}) · 排除 {len(ex)} · 自动扩充 accepted {cur['accepted']} / tried {cur['tried']}</p>
<p><a href="../">← 返回线路首页</a></p>
<table><tr><th>时间(UTC)</th><th>主仓站数</th><th>通过/实测</th><th>通过率</th><th>排除</th><th>扩充accepted</th><th>扩充tried</th></tr>{rows}</table>
</body></html>"""
    (DOCS / 'ysc/status.html').write_text(html, encoding='utf-8')

    if alerts:
        print('[guard] ALERT:', alerts)
        # 回滚 docs/ysc 到仓库上一版（丢弃这次生成的坏产物）
        try:
            subprocess.run(['git', '-C', str(BASE), 'checkout', '--', 'docs/ysc'], check=False, timeout=60)
        except Exception as e:  # noqa
            print('[guard] rollback fail:', e)
        make_issue('ysc 体检异常告警 ' + now,
                   '自动守门触发：\n\n' + '\n'.join('- ' + a for a in alerts) + f'\n\n时间: {now} UTC\n')
        return 1
    print('[guard] OK:', {k: cur[k] for k in ('main_sites', 'ok', 'tested', 'ratio', 'excluded', 'accepted', 'tried')})
    return 0


if __name__ == '__main__':
    sys.exit(main())

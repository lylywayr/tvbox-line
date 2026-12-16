#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TVBox / 影视仓 多仓全自动聚合管线
候选仓 -> BFS 展开多仓 -> 站点探活 -> 去重合并 -> 多仓索引/单仓配置/面板 -> Cloudflare KV
纯标准库，无第三方依赖。
"""
import os, re, sys, json, time, base64, hashlib, ssl, argparse, datetime, threading
import urllib.request, urllib.error, urllib.parse
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = Path(__file__).resolve().parent
DIST = BASE / 'dist'
STATE = BASE / 'state'
PUBLIC = os.environ.get('TVBOX_PUBLIC_BASE', 'https://lylywayr.github.io/tvbox-auto').rstrip('/')
UA = 'okhttp/3.15.0'
CF_ACC = 'd7188ce6f9d91238465a652049f1898b'
CF_KV_NAME = 'tvbox-auto-kv'
UA_JSON = {'User-Agent': UA, 'Accept': '*/*', 'Accept-Encoding': 'identity'}
DEADLINE = None
def time_left():
    return 10**9 if DEADLINE is None else DEADLINE - time.time()

_L = threading.local()
def _opener():
    o = getattr(_L, 'op', None)
    if o is None:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        o = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), urllib.request.HTTPRedirectHandler())
        _L.op = o
    return o

def qurl(u):
    u = (u or '').strip()
    try:
        p = urllib.parse.urlsplit(u)
        host = p.hostname or ''
        if host and not host.isascii():
            host = host.encode('idna').decode('ascii')
        port = p.port
        netloc = host + (f':{port}' if port else '')
        path = urllib.parse.quote(p.path, safe="/%:@!$&'()*+,;=")
        query = urllib.parse.quote(p.query, safe="/%:@!$&'()*+,;=?")
        return urllib.parse.urlunsplit((p.scheme, netloc, path, query, ''))
    except Exception:
        return urllib.parse.quote(u, safe=":/?#[]@!$&'()*+,;=%")

def fetch(url, timeout=10, max_bytes=5_000_000, headers=None):
    h = dict(UA_JSON)
    if headers: h.update(headers)
    req = urllib.request.Request(qurl(url), headers=h)
    with _opener().open(req, timeout=timeout) as r:
        return r.status, r.geturl(), r.read(max_bytes)

PROXIES = ['https://ghfast.top/{u}', 'https://gh-proxy.org/{u}', 'https://gh-proxy.com/{u}']

def _is_gh(u):
    return ('raw.githubusercontent.com' in u or 'github.com' in u or 'gitlab.com' in u or 'jsdelivr.net' in u)

def fetch_smart(url, timeout=10, max_bytes=5_000_000, headers=None):
    last = None
    for attempt in range(2):
        try:
            return fetch(url, timeout=timeout, max_bytes=max_bytes, headers=headers)
        except Exception as e:
            last = e
        if _is_gh(url):
            for p in PROXIES:
                try:
                    return fetch(p.format(u=url), timeout=timeout, max_bytes=max_bytes, headers=headers)
                except Exception as e:
                    last = e
    if url.startswith('https://') and not _is_gh(url):
        try:
            return fetch('http://' + url[8:], timeout=timeout, max_bytes=max_bytes, headers=headers)
        except Exception as e:
            last = e
    raise last

def short(e, n=80):
    return re.sub(r'\s+', ' ', str(e))[:n]

def log(msg):
    print(f'[{datetime.datetime.now().strftime("%H:%M:%S")}] {msg}', flush=True)

def _strip_js_comments(t):
    t = re.sub(r'/\*.*?\*/', '', t, flags=re.S)
    out = []; i = 0; n = len(t); ins = False; esc = False
    while i < n:
        c = t[i]
        if ins:
            out.append(c)
            if esc: esc = False
            elif c == '\\': esc = True
            elif c == '"': ins = False
            i += 1; continue
        if c == '"':
            ins = True; out.append(c); i += 1; continue
        if c == '/' and i + 1 < n and t[i + 1] == '/':
            j = t.find('\n', i); i = (n if j < 0 else j); continue
        out.append(c); i += 1
    s = ''.join(out)
    return re.sub(r',\s*([}\]])', r'\1', s)

def jloads(b):
    if not b: return None
    if b[:3] == b'\xef\xbb\xbf': b = b[3:]
    t = b.decode('utf-8', 'ignore').strip()
    if not t: return None
    for txt in (t, _strip_js_comments(t)):
        for strict in (True, False):
            try:
                j = json.loads(txt, strict=strict)
                if isinstance(j, (dict, list)): return j
            except Exception:
                pass
    if len(t) > 20 and re.fullmatch(r'[A-Za-z0-9+/=\s]+', t[:4096]):
        try:
            j = json.loads(base64.b64decode(t).decode('utf-8', 'ignore'))
            if isinstance(j, (dict, list)): return j
        except Exception: pass
    i, k = t.find('{'), t.rfind('}')
    if 0 <= i < k and k - i > 2:
        try: return json.loads(t[i:k + 1])
        except Exception: pass
    return None

# ---------------------------------------------------------------- 候选发现

DISCOVERY_LISTS = [
    ('https://raw.githubusercontent.com/ShanguiL/tvbox-multi/main/upstreams.json', 'multi'),
    ('https://raw.githubusercontent.com/zhuzhuyule/juhe-subhub/main/state/sources.json', 'auto'),
    ('https://raw.githubusercontent.com/h836219688-lang/tvbox-src/main/config/sources.json', 'auto'),
    ('https://raw.githubusercontent.com/sylvan97/tvbox-hub/main/data/upstream.json', 'hub'),
]
BAD_WORDS = ['🔞', 'adult', 'Adult', '成人', '色情', '福利']

def is_bad(name):
    return any(w in (name or '') for w in BAD_WORDS)

def discover():
    found = {}
    for url, kind in DISCOVERY_LISTS:
        try:
            _, _, b = fetch_smart(url, timeout=12, max_bytes=2_000_000)
            j = jloads(b)
        except Exception as e:
            log(f'discover fail {url[:60]}: {short(e)}'); continue
        items = []
        if isinstance(j, dict):
            if kind == 'hub':
                for x in (j.get('multi_warehouses') or []): items.append((x.get('name', ''), x.get('url', ''), 'multi'))
                for x in (j.get('upstream_single_sources') or []): items.append((x.get('name', ''), x.get('url', ''), 'single'))
            else:
                src = j.get('upstreams') if isinstance(j.get('upstreams'), list) else []
                for x in src:
                    if isinstance(x, dict): items.append((x.get('name', ''), x.get('url', ''), 'multi'))
                for x in (j.get('directs') or []):
                    if isinstance(x, dict): items.append((x.get('name', ''), x.get('url', ''), 'single'))
                if isinstance(j.get('sources'), list):
                    for x in j['sources']:
                        if isinstance(x, dict) and x.get('enabled', True):
                            items.append((x.get('name', ''), x.get('url', ''), 'auto'))
        elif isinstance(j, list):
            for x in j:
                if isinstance(x, dict): items.append((x.get('name', ''), x.get('url', ''), 'auto'))
        for name, u, k in items:
            if isinstance(u, str) and u.startswith('http') and not is_bad(name):
                found[u.strip()] = {'name': (name or u)[:40].strip(), 'url': u.strip(), 'kind': k, 'from': 'discover'}
    return found

# ---------------------------------------------------------------- 站点字段清洗

SITE_KEEP = ['key', 'name', 'type', 'api', 'ext', 'searchable', 'quickSearch', 'filterable', 'style',
             'jar', 'playUrl', 'playerType', 'categories', 'changeable', 'timeout', 'hide']

def norm_ext(ext):
    if ext is None: return ''
    if isinstance(ext, str): return ext.strip()
    try: return json.dumps(ext, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    except Exception: return str(ext)

def norm_site(s):
    if not isinstance(s, dict): return None
    api = str(s.get('api') or '').strip()
    if not api: return None
    name = str(s.get('name') or '').strip() or api[-28:]
    try: t = int(s.get('type'))
    except Exception: t = 3
    if t not in (0, 1, 2, 3, 4): t = 3
    out = {}
    for k in SITE_KEEP:
        if k in s and s[k] not in (None, ''): out[k] = s[k]
    nm = re.sub(r'[\x00-\x1f]', '', name)[:40]
    if any(w in nm for w in ('🔞', '成人', '色情', '里番', '无码', '福利姬', '偷拍')):
        return None
    out['name'] = nm
    out['type'] = t
    out['api'] = api
    out['key'] = str(s.get('key') or '').strip()
    return out

def canon_url(u):
    """URL 规范化：scheme 统一、host 小写去 www.、去尾斜杠、丢弃分页/格式参数（保留 url/key 等业务参数）"""
    try:
        p = urllib.parse.urlsplit((u or '').strip())
        host = (p.netloc or '').lower()
        if host.startswith('www.'): host = host[4:]
        if host.endswith(':80') or host.endswith(':443'): host = host.rsplit(':', 1)[0]
        path = re.sub(r'/+', '/', p.path or '/').rstrip('/')
        drop = {'ac', 'pg', 'wd', 'ids', 't', 'h', 'from', 'at'}
        q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if k.lower() not in drop]
        qs = urllib.parse.urlencode(sorted(q))
        return f'{host}{path}' + (('?' + qs) if qs else '')
    except Exception:
        return (u or '').strip().lower()

def name_key(name):
    """品牌名规范化：去 emoji/符号/空格，小写"""
    return re.sub(r'[^\w\u4e00-\u9fff]+', '', name or '').lower()

def fp_site(s):
    """探活/去重指纹：type0/1/2/4 按规范化 API，type3 按 api+ext"""
    t = s['type']; api = s['api'].strip(); ext = norm_ext(s.get('ext'))
    if t in (0, 1, 2, 4) and api.startswith('http'):
        return (t, 'u:' + canon_url(api), '')
    return (t, api, ext)

def ext_url(ext):
    if isinstance(ext, str):
        e = ext.strip()
        if e.startswith('http'): return e
        if e.startswith('{'):
            try:
                j = json.loads(e)
                for k in ('url', 'api', 'host', 'site', 'baseUrl'):
                    v = j.get(k)
                    if isinstance(v, str) and v.startswith('http'): return v
            except Exception: pass
    if isinstance(ext, dict):
        for k in ('url', 'api', 'host', 'site'):
            v = ext.get(k)
            if isinstance(v, str) and v.startswith('http'): return v
    return None

# ---------------------------------------------------------------- BFS 展开多仓

def parse_config_bytes(b, final_url, base_url):
    """返回 ('multi', [(name,url)]) | ('single', cfg) | (None, None)"""
    j = jloads(b)
    if not isinstance(j, dict): return None, None
    urls = j.get('urls')
    if isinstance(urls, list) and urls and 'sites' not in j:
        out = []
        for it in urls[:80]:
            if isinstance(it, str): out.append(('', it))
            elif isinstance(it, dict) and it.get('url'):
                out.append((str(it.get('name') or ''), str(it.get('url'))))
        return 'multi', out
    if 'sites' in j or 'parses' in j or 'lives' in j or 'spider' in j:
        return 'single', j
    return None, None

def collect(candidates):
    """BFS 逐层并发展开多仓（最多4层，全局URL去重，最多2500个URL）。
    返回 (leaves, urls_fetched, fails): leaves={cand_idx: [(name, cfg), ...]}"""
    cache = {}          # url -> (kind, val)  kind in single/multi/None
    leaves = {i: [] for i in range(len(candidates))}
    fails = set()
    level = [(i, c['name'], c['url']) for i, c in enumerate(candidates)]
    max_urls = 2500
    for depth in range(4):
        if not level: break
        if time_left() < 90:
            log('  deadline near, stop expanding'); break
        todo = {}
        for i, nm, u in level:
            u = u.strip()
            if u and u not in cache: todo.setdefault(u, (i, nm))
        if len(cache) + len(todo) > max_urls:
            todo = dict(list(todo.items())[:max(0, max_urls - len(cache))])
        if todo:
            with ThreadPoolExecutor(48) as ex:
                def g(u):
                    try:
                        _, fu, b = fetch_smart(u, timeout=10, max_bytes=5_000_000)
                        kind, val = parse_config_bytes(b, fu, u)
                        return kind, val, fu
                    except Exception as e:
                        return None, short(e, 60), u
                futs = {ex.submit(g, u): u for u in todo}
                for f in as_completed(futs):
                    u = futs[f]
                    try: kind, val, fu = f.result()
                    except Exception: kind, val, fu = None, 'err', u
                    cache[u] = (kind, val)
                    if kind is None:
                        fails.add(u)
            log(f'  depth {depth}: fetched {len(todo)} urls (cache {len(cache)}, fails {len(fails)})')
        next_level = []
        for i, nm, u in level:
            u = u.strip()
            if u not in cache: continue
            kind, val = cache[u]
            if kind == 'single':
                leaves[i].append((nm or candidates[i]['name'], val))
            elif kind == 'multi':
                for nm2, u2 in (val or [])[:80]:
                    if not u2.startswith('http'):
                        u2 = urllib.parse.urljoin(u, u2)
                    next_level.append((i, nm2 or nm or candidates[i]['name'], u2))
        level = next_level
    leaves = {i: v for i, v in leaves.items() if v}
    return leaves, len(cache), sorted(fails)

# ---------------------------------------------------------------- 探活

PROBE = {}
PROBE_MS = {}
def _probe_site(site):
    """返回 (state, info): alive=可验证存活 / builtin=内嵌爬虫无需验证 / dead=确认失效"""
    k = fp_site(site)
    if k in PROBE: return PROBE[k]
    t, api, ext = site['type'], site['api'], site.get('ext')
    res = ('builtin', '内嵌')
    try:
        if api.startswith('csp') or t == 3:
            targets = []
            if api.startswith('http'): targets.append(api)
            eu = ext_url(ext)
            if eu: targets.append(eu)
            if not targets:
                res = ('builtin', '内嵌爬虫')
            else:
                ok = False; dead = True; info = ''
                for u in targets:
                    try:
                        st, _, _ = fetch(u, timeout=8, max_bytes=1024, headers={'Range': 'bytes=0-511'})
                        info = f'ext {st}'
                        if 200 <= st < 400: ok = True; dead = False; break
                        if st < 500: dead = False  # 4xx 可能只是 UA/Referer，保留
                    except Exception as e:
                        info = 'ext ' + short(e, 40)
                res = ('alive', info) if ok else (('dead', info) if dead else ('builtin', info))
        elif t in (1, 0, 2):
            def try_api(u):
                st, _, b = fetch(u, timeout=8, max_bytes=200000)
                if st != 200: return ('dead', f'http {st}')
                if t == 1:
                    try: j = json.loads(b.decode('utf-8', 'ignore'))
                    except Exception: j = None
                    if isinstance(j, dict):
                        for path in (('list',), ('data', 'list'), ('result', 'list'), ('data',), ('result',), ('vod',)):
                            v = j
                            for p in path:
                                v = v.get(p) if isinstance(v, dict) else None
                            if isinstance(v, list) and v:
                                return ('alive', 'json list')
                        return ('dead', '空列表')
                    if isinstance(j, list): return ('alive', 'json') if j else ('dead', '空列表')
                    return ('alive', 'text') if b'"list"' in b else ('dead', '非JSON')
                return ('alive', 'xml') if len(b) > 200 else ('dead', '内容短')
            base = api
            u = base if 'ac=' in base else base + ('&' if '?' in base else '?') + 'ac=list'
            res = try_api(u)
            if res[0] == 'dead' and 'ac=list' in u:
                r2 = try_api(u.replace('ac=list', 'ac=videolist'))
                if r2[0] == 'alive': res = r2
        elif t == 4:
            if api.startswith('http'):
                st, _, b = fetch(api, timeout=10, max_bytes=4, headers={'Range': 'bytes=0-3'})
                res = ('alive', 'jar') if (st in (200, 206) and b[:2] == b'PK') else ('dead', f'jar {st}')
            else:
                res = ('builtin', '内嵌spider')
    except Exception as e:
        res = ('dead', short(e, 50))
    PROBE[k] = res
    return res

def probe(site):
    k = fp_site(site)
    if k in PROBE: return PROBE[k]
    t0 = time.time()
    res = _probe_site(site)
    PROBE_MS[k] = int((time.time() - t0) * 1000)
    return res

def probe_many(sites, workers=64):
    todo = []; seen = set()
    for s in sites:
        k = fp_site(s)
        if k not in seen and k not in PROBE:
            seen.add(k); todo.append(s)
    if not todo: return
    t0 = time.time(); done = 0
    CH = 400
    with ThreadPoolExecutor(workers) as ex:
        for i in range(0, len(todo), CH):
            if time_left() < 25:
                log(f'  probe deadline, skipped {len(todo)-i}'); break
            chunk = todo[i:i + CH]
            futs = [ex.submit(probe, s) for s in chunk]
            for f in as_completed(futs):
                done += 1
                try: f.result()
                except Exception: pass
            if done % 400 < CH: log(f'  probe {done}/{len(todo)} ({time.time()-t0:.0f}s)')
    log(f'  probe finished {done}/{len(todo)} sites in {time.time()-t0:.0f}s')

# ---------------------------------------------------------------- 健康判定 & 合并

DECISION = {}   # fp -> (status, info) 本轮缓存

def decide(site, health):
    fp = fp_site(site)
    if fp in DECISION: return DECISION[fp]
    h = hashlib.md5((str(fp[0]) + '|' + fp[1] + '|' + fp[2]).encode('utf-8', 'ignore')).hexdigest()[:16]
    st, info = probe(site)
    rec = health.get(h, {'fails': 0})
    if st == 'dead':
        rec['fails'] = int(rec.get('fails', 0)) + 1
        rec['last'] = 'dead'; rec['info'] = info
        status = 'grace' if rec['fails'] < 2 else 'dead'
    else:
        rec['fails'] = 0; rec['last'] = st; rec['info'] = info
        status = 'alive' if st == 'alive' else 'builtin'
    rec['h'] = h
    health[h] = rec
    DECISION[fp] = (status, info)
    return status, info

def uniq_key(site, used):
    base = site.get('key') or hashlib.sha1((site['name'] + '|' + site['api'] + '|' + str(site['type'])).encode()).hexdigest()[:8]
    k = base; n = 2
    while k in used:
        k = f'{base}_{n}'; n += 1
    used.add(k)
    return k

def clean_sites(raw_sites, health):
    stat = {'raw': 0, 'dup': 0, 'dup_name': 0, 'dead': 0, 'alive': 0, 'builtin': 0, 'grace': 0}
    seen = set(); picked = []
    for rs in raw_sites:
        s = norm_site(rs)
        if not s: continue
        stat['raw'] += 1
        fp = fp_site(s)
        if fp in seen: stat['dup'] += 1; continue
        seen.add(fp)
        status, info = decide(s, health)
        if status == 'dead':
            stat['dead'] += 1; continue
        stat[status] = stat.get(status, 0) + 1
        ms = PROBE_MS.get(fp, 99999) if status != 'builtin' else 99999
        picked.append((s, status, ms))
    # 品牌名去重 + 选优（alive 优先 → 延迟低 → 名字短）
    def q(x):
        s, st, ms = x
        if st == 'alive': return (0, ms, 0)
        return (1, 0, 0)  # builtin 保持输入顺序（稳定排序）
    picked.sort(key=q)
    kept = []; seen_nm = set()
    for s, st, ms in picked:
        nk = name_key(s['name'])
        if nk and nk in seen_nm:
            stat['dup_name'] += 1; continue
        if nk: seen_nm.add(nk)
        kept.append(s)
    # 名称/Key 唯一化
    used_names = set(); used_keys = set(); out = []
    for s in kept:
        nm = s['name']
        if nm in used_names:
            i = 2
            while f'{nm} {i}' in used_names: i += 1
            nm = f'{nm} {i}'; s['name'] = nm
        used_names.add(nm)
        s['key'] = uniq_key(s, used_keys)
        out.append(s)
    return out, stat

def merge_parses(leafs, cap=80):
    seen = set(); out = []
    for _, cfg in leafs:
        for p in (cfg.get('parses') or []):
            if not isinstance(p, dict): continue
            u = str(p.get('url') or '').strip(); nm = str(p.get('name') or '').strip()
            if not u or not nm: continue
            k = (canon_url(u), p.get('type'))
            if k in seen: continue
            seen.add(k)
            q = {x: p[x] for x in ('name', 'type', 'url', 'ext', 'header', 'flag') if x in p and p[x] not in (None, '')}
            out.append(q)
            if len(out) >= cap: return out
    return out

def merge_lives(leafs, cap=500):
    seen = set(); out = []
    for _, cfg in leafs:
        lv0 = cfg.get('lives')
        if not isinstance(lv0, list): continue
        for lv in lv0:
            if not isinstance(lv, dict): continue
            u = str(lv.get('url') or '').strip(); nm = str(lv.get('name') or '').strip()
            if not u: continue
            k = (nm, canon_url(u))
            if k in seen: continue
            seen.add(k)
            out.append({x: lv[x] for x in ('group', 'name', 'url', 'ua', 'epg', 'logo', 'playerType', 'tv', 'headers') if x in lv and lv[x] not in (None, '')})
            if len(out) >= cap: return out
    return out

def merge_flags(leafs):
    out = []
    for _, cfg in leafs:
        fl = cfg.get('flags')
        if isinstance(fl, list):
            for x in fl:
                if x not in out: out.append(x)
    return out[:30]

# ---------------------------------------------------------------- 面板

DASH_TPL = r'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>影视仓 · 多仓聚合面板</title>
<style>
:root{--bg:#0d1117;--card:#161b22;--line:#30363d;--tx:#e6edf3;--mut:#8b949e;--ok:#3fb950;--acc:#58a6ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1040px;margin:0 auto;padding:24px 16px 60px}
h1{font-size:22px;margin:0 0 4px}h1 span{color:var(--acc)}
.sub{color:var(--mut);font-size:13px;margin-bottom:18px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card .v{font-size:24px;font-weight:700}.card .l{color:var(--mut);font-size:12px}
.box{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:12px}
.box h2{font-size:15px;margin:0 0 8px}
.urow{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.url{flex:1;min-width:220px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px;background:#0d1117;border:1px solid var(--line);border-radius:6px;padding:7px 10px;word-break:break-all}
button{background:var(--acc);color:#0d1117;border:0;border-radius:6px;padding:7px 14px;font-weight:600;cursor:pointer;font-size:13px}
button:active{opacity:.7}
.hint{color:var(--mut);font-size:12px;margin-top:6px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--mut);font-weight:500;position:sticky;top:0;background:var(--card)}
td.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.b{display:inline-block;padding:1px 7px;border-radius:10px;font-size:12px;border:1px solid var(--line);color:var(--ok);border-color:#238636}
.mut{color:var(--mut)}
input.search{width:100%;background:#0d1117;color:var(--tx);border:1px solid var(--line);border-radius:6px;padding:7px 10px;margin-bottom:8px}
.sbox{max-height:520px;overflow:auto}
</style></head><body><div class="wrap">
<h1>📺 影视仓 · <span>多仓聚合面板</span></h1>
<div class="sub">自动抓取 · 站点探活 · 去重合并 · 定时发布 ｜ 更新于 <span id="ts"></span></div>
<div class="cards" id="cards"></div>
<div class="box" style="border-color:#238636"><h2>⭐ 无黄高速精选（首选 · 已去黄/去翻墙/实测≥3Mbps）</h2>
<div class="urow"><div class="url" id="u-pro"></div><button onclick="cp('u-pro')">复制</button></div>
<div class="hint">只保留家里宽带直连可看、实测不卡的源，53 站左右；嫌全量太多太卡就用这个。</div></div>
<div class="box"><h2>① 影视仓 / TVBox 多仓订阅地址（全量）</h2>
<div class="urow"><div class="url" id="u-multi"></div><button onclick="cp('u-multi')">复制</button></div>
<div class="hint">影视仓 → 设置 → 配置地址 → 粘贴该地址。内含各路精选仓，失效站点已剔除。</div></div>
<div class="box"><h2>② 合并单仓地址（全部有效站点合为一份）</h2>
<div class="urow"><div class="url" id="u-single"></div><button onclick="cp('u-single')">复制</button></div>
<div class="hint">适合不支持多仓的壳（TVBox 单仓 / FongMi 配置）。</div></div>
<div class="box"><h2>③ 家庭宽带实测优选（本地二次探活）</h2>
<div class="urow"><div class="url" id="u-local"></div><button onclick="cp('u-local')">复制</button></div>
<div class="hint">从家里 Ubuntu 实测延迟排序，剔除本机不可达的站点。</div></div>
<div class="box"><h2>④ 极速榜（家庭宽带实测播放速度）</h2>
<div class="urow"><div class="url" id="u-fast"></div><button onclick="cp('u-fast')">复制</button></div>
<div class="hint">对每个源实测「取片单 → 解析播放地址 → 拉首片」的下载速度，快的排前面。</div>
<div id="speedbox" class="hint">加载测速数据…</div></div>
<div class="box"><h2>③ 分仓配置列表</h2><input class="search" id="q" placeholder="搜索仓名…" oninput="flt()">
<div class="sbox"><table><thead><tr><th>#</th><th>仓库</th><th>站点</th><th>探活通过</th><th>订阅地址</th></tr></thead><tbody id="rows"></tbody></table></div></div>
</div>
<script>
const D = __STATS__;
function cp(id){const t=document.getElementById(id).innerText;if(navigator.clipboard){navigator.clipboard.writeText(t).then(()=>toast('已复制'))}else{prompt('复制',t)}}
function toast(m){const d=document.createElement('div');d.textContent=m;d.style.cssText='position:fixed;left:50%;bottom:30px;transform:translateX(-50%);background:#238636;color:#fff;padding:6px 16px;border-radius:16px;font-size:13px;z-index:9';document.body.appendChild(d);setTimeout(()=>d.remove(),1200)}
document.getElementById('ts').textContent = D.generated_at || '-';
document.getElementById('u-multi').textContent = D.multi_url;
document.getElementById('u-pro').textContent = D.multi_url.replace(/multi\.json$/,'multi-pro.json');
document.getElementById('u-single').textContent = D.single_url;
document.getElementById('u-local').textContent = D.single_url.replace(/config\.json$/,'local.json');
document.getElementById('u-fast').textContent = D.single_url.replace(/config\.json$/,'fast.json');
const cards=[['有效站点',D.sites_alive+D.sites_builtin],['多仓数量',D.repos.length],['可用来源',D.sources_ok+' / '+D.sources_total],['去重剔除',(D.dup_api||0)+(D.dup_name||0)],['剔除失效',D.sites_dead],['抓取站点',D.sites_raw]];
document.getElementById('cards').innerHTML=cards.map(c=>`<div class="card"><div class="v">${c[1]}</div><div class="l">${c[0]}</div></div>`).join('');
function flt(){const q=document.getElementById('q').value.trim().toLowerCase();document.querySelectorAll('#rows tr').forEach(tr=>{tr.style.display=(!q||tr.innerText.toLowerCase().includes(q))?'':'none'})}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
document.getElementById('rows').innerHTML = D.repos.map((r,i)=>`<tr><td class="num mut">${i+1}</td><td>${esc(r.name)}</td><td class="num">${r.sites}</td><td><span class="b">${r.alive}</span></td><td><a href="${r.url}" style="color:var(--acc)">${esc(r.url)}</a></td></tr>`).join('');
fetch('speed.json?t='+Date.now()).then(r=>r.ok?r.json():null).then(s=>{if(!s)return;const box=document.getElementById('speedbox');const ok=(s.results||[]).filter(x=>x.ok).slice(0,12);if(!ok.length){box.textContent='暂无测速数据';return}const rows=ok.map((x,i)=>`${i+1}. ${esc(x.name)} · <b>${x.kbps} kbps</b> · TTFB ${x.ttfb_ms}ms`).join('<br>');box.innerHTML=`<div style="margin-top:8px">测速 ${esc(s.generated_at)} · 达标 ${s.ok}/${s.tested} · 中位 ${s.median_kbps||'-'} kbps</div><div style="margin-top:6px;font-size:13px;line-height:1.9">${rows}</div>`}).catch(()=>{});
</script></body></html>'''

# ---------------------------------------------------------------- 发布

def cf_api(path, method='GET', body=None):
    email = os.environ.get('CLOUDFLARE_EMAIL'); key = os.environ.get('CLOUDFLARE_GLOBAL_API_KEY')
    if not email or not key: raise RuntimeError('缺少 CLOUDFLARE_EMAIL / CLOUDFLARE_GLOBAL_API_KEY')
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request('https://api.cloudflare.com/client/v4' + path, data=data, method=method,
                                 headers={'X-Auth-Email': email, 'X-Auth-Key': key, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try: return json.loads(e.read().decode())
        except Exception: return {'success': False, 'errors': [{'message': f'HTTP {e.code}'}]}

def get_kv_ns():
    f = STATE / 'cf.json'
    if f.exists():
        try:
            d = json.loads(f.read_text())
            if d.get('kv_ns'): return d['kv_ns']
        except Exception: pass
    d = cf_api(f'/accounts/{CF_ACC}/storage/kv/namespaces')
    ns = None
    for it in (d.get('result') or []):
        if it.get('title') == CF_KV_NAME: ns = it['id']
    if not ns:
        d = cf_api(f'/accounts/{CF_ACC}/storage/kv/namespaces', 'POST', {'title': CF_KV_NAME})
        ns = (d.get('result') or {}).get('id')
        if not ns: raise RuntimeError('创建 KV 命名空间失败: ' + json.dumps(d.get('errors'))[:200])
    f.write_text(json.dumps({'kv_ns': ns, 'title': CF_KV_NAME}))
    return ns

def publish_kv(files):
    ns = get_kv_ns()
    items = [{'key': k, 'value': v} for k, v in files.items()]
    ok = 0
    for i in range(0, len(items), 60):
        chunk = items[i:i + 60]
        d = cf_api(f'/accounts/{CF_ACC}/storage/kv/namespaces/{ns}/bulk', 'PUT', chunk)
        if d.get('success'): ok += len(chunk)
        else: log(f'  KV bulk fail chunk {i}: {json.dumps(d.get("errors"), ensure_ascii=False)[:200]}')
    d = cf_api(f'/accounts/{CF_ACC}/storage/kv/namespaces/{ns}/keys?limit=1000')
    old = [k['name'] for k in (d.get('result') or [])]
    stale = [k for k in old if k not in files]
    if stale:
        cf_api(f'/accounts/{CF_ACC}/storage/kv/namespaces/{ns}/bulk/delete', 'POST', stale)
    log(f'publish: wrote {ok}/{len(items)} keys, removed {len(stale)} stale (ns={ns})')
    return ok

# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out-dir', default=str(DIST))
    ap.add_argument('--publish-kv', action='store_true')
    ap.add_argument('--limit-sources', type=int, default=0)
    ap.add_argument('--no-probe', action='store_true')
    ap.add_argument('--no-discovery', action='store_true')
    ap.add_argument('--max-probe', type=int, default=12000)
    ap.add_argument('--max-merged', type=int, default=1500)
    ap.add_argument('--deadline', type=int, default=1500, help='整个管线时间预算(秒)')
    args = ap.parse_args()
    global DEADLINE
    t_start = time.time(); DEADLINE = t_start + args.deadline
    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True); (out / 'repo').mkdir(parents=True, exist_ok=True); STATE.mkdir(parents=True, exist_ok=True)

    seed = json.loads((BASE / 'sources.json').read_text())
    cands = []; seen_u = set()
    for s in seed['sources']:
        if s['url'] in seen_u: continue
        seen_u.add(s['url']); cands.append({'name': s['name'], 'url': s['url'], 'kind': s.get('kind', 'auto')})
    if not args.no_discovery:
        dis = discover(); n = 0
        for u, it in dis.items():
            if u not in seen_u:
                seen_u.add(u); cands.append(it); n += 1
        log(f'discovery: +{n} new candidates')
    log(f'candidates total: {len(cands)}')
    if args.limit_sources: cands = cands[:args.limit_sources]

    t0 = time.time()
    leaves, fetched, fails = collect(cands)
    log(f'collect: {len(leaves)}/{len(cands)} sources with leaves, {sum(len(v) for v in leaves.values())} leaf configs, {len(fails)} url fails, {time.time()-t0:.0f}s')

    raw_sites = []
    for i, lv in leaves.items():
        for _, cfg in lv:
            raw_sites.extend(cfg.get('sites') or [])
    uniq = []; seen = set()
    for rs in raw_sites:
        s = norm_site(rs)
        if not s: continue
        fp = fp_site(s)
        if fp in seen: continue
        seen.add(fp); uniq.append(s)
    log(f'sites: raw={len(raw_sites)} unique={len(uniq)}')
    if not args.no_probe:
        probe_many(uniq[:args.max_probe])
        for s in uniq:
            PROBE.setdefault(fp_site(s), ('builtin', '未探活(预算用尽)'))
    else:
        for s in uniq:
            PROBE.setdefault(fp_site(s), ('builtin', '未探活'))

    hf = STATE / 'health.json'
    health = {}
    if hf.exists():
        try: health = json.loads(hf.read_text())
        except Exception: health = {}

    def srank(s):
        st = DECISION.get(fp_site(s), ('builtin', ''))[0]
        if st == 'alive': return (0, PROBE_MS.get(fp_site(s), 99999), 0)
        return (1, 0, 0)

    repos = []
    for i in sorted(leaves.keys()):
        lv = leaves[i]; c = cands[i]
        rs = []
        for _, cfg in lv: rs.extend(cfg.get('sites') or [])
        if not rs: continue
        sites, stat = clean_sites(rs, health)
        if not sites: continue
        sites.sort(key=srank)
        rname = (lv[0][0] if len(lv) == 1 else c['name']) or c['name'] or lv[0][0]
        rname = re.sub(r'[^\w\u4e00-\u9fff·\-— ：:()+&.]+', '', rname).strip()[:30] or f'仓库{i}'
        pub = sites[:400]
        alive_pub = sum(1 for s in pub if DECISION.get(fp_site(s), ('builtin', ''))[0] == 'alive')
        repos.append({'idx': i, 'name': rname, 'sites': pub, 'stat': stat, 'leafs': lv, 'total': len(sites), 'alive_pub': alive_pub})

    repos.sort(key=lambda r: (r['alive_pub'], len(r['sites'])), reverse=True)

    # 合并单仓：全局按 API 指纹 + 品牌名去重，alive → 延迟 → 名称长度 排序
    allc = []
    for r in repos:
        for s in r['sites']:
            allc.append(s)
    allc.sort(key=srank)
    merged_pool = []; seen_fp = set(); seen_nm = set(); gdup_api = 0; gdup_nm = 0
    for s in allc:
        fp = fp_site(s); nk = name_key(s['name'])
        if fp in seen_fp: gdup_api += 1; continue
        if nk and nk in seen_nm: gdup_nm += 1; continue
        seen_fp.add(fp); seen_nm.add(nk); merged_pool.append(s)
    merged_pool = merged_pool[:args.max_merged]
    merged_sites = []; used_names = set(); used_keys = set()
    for s in merged_pool:
        s = dict(s)
        nm = s['name']
        if nm in used_names:
            j = 2
            while f'{nm} {j}' in used_names: j += 1
            nm = f'{nm} {j}'; s['name'] = nm
        used_names.add(nm); s['key'] = uniq_key(s, used_keys)
        merged_sites.append(s)
    all_leafs = [it for lv in leaves.values() for it in lv]
    merged = {'sites': merged_sites, 'parses': merge_parses(all_leafs), 'lives': merge_lives(all_leafs), 'flags': merge_flags(all_leafs)}
    for k in ('parses', 'lives', 'flags'):
        if not merged[k]: merged.pop(k)

    files = {'config.json': json.dumps(merged, ensure_ascii=False, separators=(',', ':'))}
    urls = [{'name': f"🔥 全量聚合 · {len(merged_sites)}站", 'url': f'{PUBLIC}/config.json'}]
    repo_stats = [{'name': '全量聚合（合并单仓）', 'url': f'{PUBLIC}/config.json', 'sites': len(merged_sites),
                   'alive': sum(1 for s in merged_sites if DECISION.get(fp_site(s), ('builtin', ''))[0] == 'alive')}]
    kept = 0
    for i, r in enumerate(repos):
        if kept >= 60: break
        key = f"repo/{i+1:02d}-{hashlib.md5(r['name'].encode('utf-8')).hexdigest()[:6]}.json"
        rc = {'sites': r['sites'], 'parses': merge_parses(r['leafs']), 'lives': merge_lives(r['leafs']), 'flags': merge_flags(r['leafs'])}
        for _, cfg in r['leafs']:
            if cfg.get('spider'): rc['spider'] = cfg['spider']; break
        for k in ('parses', 'lives', 'flags'):
            if not rc[k]: rc.pop(k)
        files[key] = json.dumps(rc, ensure_ascii=False, separators=(',', ':'))
        rurl = f'{PUBLIC}/{key}'
        label = r['name'][:24]
        urls.append({'name': f"{i+1}. {label} · {len(r['sites'])}站", 'url': rurl})
        repo_stats.append({'name': label, 'url': rurl, 'sites': len(r['sites']), 'alive': r['alive_pub']})
        kept += 1
    files['multi.json'] = json.dumps({'urls': urls, 'storeHouse': [{'sourceName': u['name'], 'sourceUrl': u['url']} for u in urls]}, ensure_ascii=False, separators=(',', ':'))

    stat = {'alive': 0, 'builtin': 0, 'dead': 0, 'grace': 0}
    for r in repos:
        for k in stat: stat[k] += r['stat'].get(k, 0)
    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    stats = {
        'generated_at': now, 'elapsed_s': round(time.time() - t_start, 1),
        'sources_total': len(cands), 'sources_ok': len(leaves),
        'sites_raw': len(raw_sites), 'sites_unique': len(uniq),
        'sites_alive': sum(1 for s in merged_sites if DECISION.get(fp_site(s), ('builtin', ''))[0] == 'alive'),
        'sites_builtin': sum(1 for s in merged_sites if DECISION.get(fp_site(s), ('builtin', ''))[0] != 'alive'),
        'sites_dead': stat['dead'], 'sites_grace': stat['grace'],
        'dup_api': sum(r['stat'].get('dup', 0) for r in repos) + gdup_api,
        'dup_name': sum(r['stat'].get('dup_name', 0) for r in repos) + gdup_nm,
        'merged_sites': len(merged_sites), 'repos_total': len(repos), 'repos_published': kept,
        'repos': repo_stats, 'multi_url': f'{PUBLIC}/multi.json', 'single_url': f'{PUBLIC}/config.json',
    }
    files['stats.json'] = json.dumps(stats, ensure_ascii=False, separators=(',', ':'))
    files['dashboard.html'] = DASH_TPL.replace('__STATS__', json.dumps(stats, ensure_ascii=False))

    for k, v in files.items():
        p = out / k; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(v, encoding='utf-8')
    keeprepo = set(os.path.basename(k) for k in files if k.startswith('repo/'))
    for f in (out / 'repo').glob('*.json'):
        if f.name not in keeprepo: f.unlink()
    # 只保留本轮体检过的历史
    live_h = {rec.get('h'): rec for rec in health.values() if rec.get('h')}
    seen_h = {hashlib.md5((str(fp_site(s)[0]) + '|' + fp_site(s)[1] + '|' + fp_site(s)[2]).encode('utf-8', 'ignore')).hexdigest()[:16] for s in uniq}
    hf.write_text(json.dumps({k: v for k, v in live_h.items() if k in seen_h}, ensure_ascii=False))
    with (STATE / 'history.jsonl').open('a') as f:
        f.write(json.dumps({'at': now, 'sources_ok': len(leaves), 'merged_sites': len(merged_sites), 'repos': kept,
                            'alive': stats['sites_alive'], 'builtin': stats['sites_builtin'], 'dead': stat['dead'],
                            'elapsed': stats['elapsed_s']}, ensure_ascii=False) + '\n')
    log(f"built merged={len(merged_sites)} alive={stats['sites_alive']} builtin={stats['sites_builtin']} dead={stat['dead']} repos={kept} elapsed={stats['elapsed_s']}s")

    if args.publish_kv:
        try:
            publish_kv(files)
        except Exception as e:
            log('publish failed: ' + short(e, 200)); sys.exit(2)
    log('done')

if __name__ == '__main__':
    main()

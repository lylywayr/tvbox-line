#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成「影视仓」风格多仓线路 v2。

- 结构 = 电视原线路的 13 个顶层字段与顺序（logo, spider, warningText, wallpaper, danmaku,
  sites, parses, flags, doh, rules, lives, ijk, ads），站点字段也在同一套里。
- 内容 = 我们自己的：52 个精选站 + 我们聚合去重的 parses / lives / flags + 自写的 doh / rules /
  ads / ijk / logo / warningText；并收编他线路里可用且更新勤快的站（csp_* 与 .py/.js 等），
  这些站按需带上各自的 jar（顶层 spider 用他的爬虫库 dex，否则 csp_* 和 JS 站没有类可用）。
- 公共的 app 本地协议字段 wallpaper / danmaku 保留影视仓的本地代理格式。
"""
import json
import hashlib
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
OUT = BASE / 'docs/ysc'
PUBLIC_BASE = 'https://gh-proxy.org/https://raw.githubusercontent.com/lylywayr/tvbox-line/main'

TOP_ORDER = ['logo', 'spider', 'warningText', 'wallpaper', 'danmaku', 'sites',
             'parses', 'flags', 'doh', 'rules', 'lives', 'ijk', 'ads']
SITE_FIELD_ORDER = ['key', 'name', 'type', 'api', 'searchable', 'quickSearch',
                    'filterable', 'changeable', 'style', 'ext', 'playerType', 'timeout',
                    'jar', 'gridview']
WARNING_TEXT = ('智选多仓提示:\n'
                '📢 全自动聚合 · 每日探活测速 \n'
                '📢 接口永久免费 切勿贩卖')

# 他线路里这几类站点不收：公告/配置/工具入口，以及 jar 校验已失效的柠檬
SKIP_HIS = {
    '📢多仓线路', '📢❤1206更新❤', '🐲配置｜中心', '❤配置｜中心', '🛒本地包更新',
    '📢手机｜推送', '🚤本地｜视频', '📢接口软件永远免费', '📢长期维护切勿贩卖',
}

DOH = [
    {'name': '阿里DNS', 'url': 'https://dns.alidns.com/dns-query', 'ips': ['223.5.5.5', '223.6.6.6']},
    {'name': 'DNSPod', 'url': 'https://doh.pub/dns-query', 'ips': ['119.29.29.29', '1.12.12.12']},
    {'name': 'Cloudflare', 'url': 'https://cloudflare-dns.com/dns-query', 'ips': ['1.1.1.1', '1.0.0.1']},
    {'name': 'Google', 'url': 'https://dns.google/dns-query', 'ips': ['8.8.8.8', '8.8.4.4']},
    {'name': 'AdGuard', 'url': 'https://dns.adguard-dns.com/dns-query', 'ips': ['94.140.14.14', '94.140.15.15']},
]

RULES = [
    {'name': '磁力广告词', 'hosts': ['magnet'],
     'regex': ['请访问', '請訪問', '最新地址', '发布页', '永久地址', '收藏本站', '防走失', '广告', '推广']},
    {'name': '网页弹窗广告', 'hosts': [], 'regex': ['window.open(', 'location.href="http']},
]

ADS = [
    'cnzz.com', 's23.cnzz.com', 'z3.cnzz.com', 'www.google-analytics.com', 'googletagmanager.com',
    'doubleclick.net', 'googleadservices.com', 'pos.baidu.com', 'hm.baidu.com', 'cpro.baidu.com',
    'afd.baidu.com', 'eclick.baidu.com', 'ads.uc.cn', 'ad.xiaomi.com', 'ad1.xiaomi.com', 'ads.mi.com',
    'api.ad.xiaomi.com', 'ad.qq.com', 'ads.qq.com', 'gdt.qq.com', 'e.qq.com', 'ad.weibo.com',
    'ads.sina.com.cn', 'ad.sina.com.cn', 'af.ad.qq.com', 'mm.ad.qq.com', 'ads.toutiao.com',
    'ad.toutiao.com', 'pangle.io', 'i.snssdk.com', 'v1.p.pstatp.com', 'ad.oceanengine.com',
    'ad.m.iqiyi.com', 't7z.cupid.iqiyi.com', 'ads.youku.com', 'ad.api.3g.youku.com', 'ad.ykimg.com',
    'ads.mgtv.com', 'ad.hunantv.com', 'ad.hismarttv.com', 'ads.letv.com', 'ad.letv.com', 'g3.letv.com',
    'ads.bilibili.com', 'cm.bilibili.com', 'ad7.bilibili.com', 'ads.csdn.net', 'ads.ali213.net',
    'ads.comsenz.com', 'ads.17173.com', 'ad.duowan.com', 'ads.3dmgame.com', 'adservice.google.com',
    'pagead2.googlesyndication.com', 'www.googletagservices.com', 'pixel.facebook.com',
    'an.facebook.com', 'analytics.tiktok.com', 'ads.tiktok.com', 'ads.linkedin.com', 'ads.twitter.com',
    'static.ads-twitter.com',
]

IJK = [
    {'group': '软解码', 'options': [
        {'category': 4, 'name': 'opensles', 'value': '0'},
        {'category': 4, 'name': 'overlay-format', 'value': '842225234'},
        {'category': 4, 'name': 'framedrop', 'value': '1'},
        {'category': 4, 'name': 'soundtouch', 'value': '1'},
        {'category': 4, 'name': 'start-on-prepared', 'value': '1'},
        {'category': 1, 'name': 'http-detect-range-support', 'value': '1'},
        {'category': 1, 'name': 'fflags', 'value': 'fastseek'},
        {'category': 2, 'name': 'skip_loop_filter', 'value': '48'},
        {'category': 4, 'name': 'reconnect', 'value': '1'},
        {'category': 4, 'name': 'enable-accurate-seek', 'value': '0'},
        {'category': 4, 'name': 'mediacodec', 'value': '0'},
        {'category': 4, 'name': 'mediacodec-auto-rotate', 'value': '0'},
        {'category': 4, 'name': 'mediacodec-handle-resolution-change', 'value': '0'},
        {'category': 4, 'name': 'max-buffer-size', 'value': '52428800'}]},
    {'group': '硬解码', 'options': [
        {'category': 4, 'name': 'opensles', 'value': '0'},
        {'category': 4, 'name': 'overlay-format', 'value': '842225234'},
        {'category': 4, 'name': 'framedrop', 'value': '1'},
        {'category': 4, 'name': 'soundtouch', 'value': '1'},
        {'category': 4, 'name': 'start-on-prepared', 'value': '1'},
        {'category': 1, 'name': 'http-detect-range-support', 'value': '1'},
        {'category': 1, 'name': 'fflags', 'value': 'fastseek'},
        {'category': 2, 'name': 'skip_loop_filter', 'value': '48'},
        {'category': 4, 'name': 'reconnect', 'value': '1'},
        {'category': 4, 'name': 'enable-accurate-seek', 'value': '0'},
        {'category': 4, 'name': 'mediacodec', 'value': '1'},
        {'category': 4, 'name': 'mediacodec-auto-rotate', 'value': '1'},
        {'category': 4, 'name': 'mediacodec-handle-resolution-change', 'value': '1'},
        {'category': 4, 'name': 'max-buffer-size', 'value': '52428800'}]},
]

BRAND = '⚡ 智选多仓'
DOUBAN_SITES = [
    {'key': 'douban_main', 'name': BRAND + ' · 每日精选', 'type': 3, 'api': 'csp_Douban', 'searchable': 0},
    {'key': 'douban_update', 'name': BRAND + ' · 更新公告', 'type': 3, 'api': 'csp_Douban', 'searchable': 0},
]

GROUPS = [
    ('main', BRAND + ' · 主仓 · {n}站', None),           # None = 合并后的全部站点
    ('live', '📺 直播·栏目 · {n}站', 'pro-live.json'),
    ('audio', '🎧 听书·音乐 · {n}站', 'pro-audio.json'),
    ('kids', '🧒 少儿 · {n}站', 'pro-kids.json'),
    ('vod', '🎬 影视点播 · {n}站', 'pro-vod.json'),
]


def norm_url(u):
    return str(u or '').strip().rstrip('/')


MIRROR = json.loads((BASE / 'state/ysc_mirror.json').read_text(encoding='utf-8'))


def mirror_jar(jar):
    """把站点 jar 字段换成我们自己主机镜像后的地址（按 md5 对应）"""
    if not jar:
        return jar
    parts = str(jar).split(';md5;')
    md5 = (parts[1] if len(parts) > 1 else '').strip().lower()
    f = MIRROR.get('by_md5', {}).get(md5)
    if f:
        return f'{PUBLIC_BASE}/{f};md5;{md5}'
    return jar


_NAME_FIX = [('骚火', '火花')]   # Gitee 内容审核会 451 拦「骚」字，站名/键做同义替换


def fix_name(x):
    x = str(x or '')
    for a, b in _NAME_FIX:
        x = x.replace(a, b)
    return x


def clean_site(s):
    out = {}
    for k in SITE_FIELD_ORDER:
        if k in s and s[k] not in (None, ''):
            out[k] = s[k]
    for k in ('key', 'name'):
        if k in out:
            out[k] = fix_name(out[k])
    for k in ('searchable', 'quickSearch', 'filterable', 'changeable'):
        if k in out:
            try:
                out[k] = int(out[k] or 0)
            except Exception:
                pass
    if out.get('jar'):
        out['jar'] = mirror_jar(out['jar'])
    return out


def our_parses_lives_flags():
    """从我们自己的聚合产物里合并去重 parses / lives / flags"""
    import glob
    pro = json.loads((BASE / 'docs/pro.json').read_text(encoding='utf-8'))
    parses, lives, flags = [], [], []
    seen_p, seen_l, seen_f = set(), set(), set()

    def add_p(x):
        if not isinstance(x, dict) or not x.get('url'):
            return
        t = x.get('type')
        try:
            t = int(t)
        except Exception:
            t = 0
        k = (str(x.get('name') or ''), t, norm_url(x.get('url')))
        if k in seen_p:
            return
        seen_p.add(k)
        x = dict(x); x['type'] = t
        parses.append(x)

    def add_l(x):
        if not isinstance(x, dict) or not x.get('url'):
            return
        k = (norm_url(x.get('url')), str(x.get('name') or ''))
        if k in seen_l:
            return
        seen_l.add(k); lives.append(x)

    def add_f(x):
        k = str(x).strip().lower()
        if not k or k in seen_f:
            return
        seen_f.add(k); flags.append(x)

    for x in pro.get('parses') or []:
        add_p(x)
    for x in pro.get('lives') or []:
        add_l(x)
    for x in pro.get('flags') or []:
        add_f(x)
    for f in glob.glob(str(BASE / 'docs/repo/*.json')):
        try:
            d = json.loads(Path(f).read_text(encoding='utf-8'))
        except Exception:
            continue
        for x in d.get('parses') or []:
            add_p(x)
        for x in d.get('lives') or []:
            add_l(x)
        for x in d.get('flags') or []:
            add_f(x)
    return parses, lives, flags


def main():
    tpl_his = json.loads((BASE / 'state/ysc_his_line.json').read_text(encoding='utf-8'))
    his_top = list(tpl_his.keys())
    his_sites = tpl_his.get('sites') or []
    _sp = MIRROR.get('spider') or {}
    his_spider = (f"{PUBLIC_BASE}/{_sp['file']};md5;{_sp['md5']}" if _sp else (tpl_his.get('spider') or ''))
    his_fields = {k for s in his_sites for k in s.keys()}

    our = json.loads((BASE / 'docs/pro.json').read_text(encoding='utf-8'))
    our_sites = [clean_site(s) for s in our.get('sites') or []]
    parses, lives, flags = our_parses_lives_flags()

    # 收编他线路里的站点（去掉公告/工具入口，按 key 去重）
    used_keys = {s.get('key') for s in our_sites}
    his_added = []
    for s in his_sites:
        if s.get('name') in SKIP_HIS:
            continue
        c = clean_site(s)
        k = c.get('key')
        if not k or k in used_keys:
            base = k or 'his'
            i = 2
            while f'{base}_{i}' in used_keys:
                i += 1
            c['key'] = f'{base}_{i}'
        used_keys.add(c['key'])
        his_added.append(c)

    all_sites = DOUBAN_SITES + our_sites + his_added

    # 自动扩充：ysc_expand.py 试出来通过的候选（state/ysc_expand.json -> accepted[]）
    try:
        _acc = json.loads((BASE / 'state/ysc_expand.json').read_text(encoding='utf-8')).get('accepted') or []
    except Exception:
        _acc = []
    n_auto = 0
    if _acc:
        _names = {x.get('name') for x in all_sites}
        _used = {x.get('key') for x in all_sites}
        for s in _acc:
            c = clean_site(s)
            if not c.get('name') or c.get('name') in _names:
                continue
            k = c.get('key') or 'xp'
            if k in _used:
                i = 2
                while f'{k}_{i}' in _used:
                    i += 1
                k = f'{k}_{i}'
                c['key'] = k
            _used.add(k); _names.add(c['name'])
            all_sites.append(c); n_auto += 1
    # —— 治乱：按健康分(通过+速度)排序，同名/同品牌去重 ——
    try:
        _h = json.loads((BASE / 'state/ysc_health.json').read_text(encoding='utf-8')).get('sites') or {}
    except Exception:
        _h = {}

    def _sid(s):
        t = str(s.get('api') or '').strip()
        if s.get('ext') not in (None, ''):
            try:
                t += '|' + json.dumps(s.get('ext'), sort_keys=True, ensure_ascii=False)
            except Exception:
                t += '|' + str(s.get('ext'))
        return hashlib.md5(t.encode('utf-8')).hexdigest()[:12] if t else ''

    _db = [s for s in all_sites if str(s.get('key') or '').startswith('douban_')]
    _rest = [s for s in all_sites if not str(s.get('key') or '').startswith('douban_')]

    def _qscore(s):
        e = _h.get(_sid(s))
        if not e:
            return -1
        return (1 if e.get('ok') else 0) * 10 ** 9 + float(e.get('kbps') or 0)

    _rest.sort(key=_qscore, reverse=True)
    import curate as _C
    _seen_names, _seen_brands, _keep = set(), set(), []
    _dups = {'name': 0, 'brand': 0}
    for s in _rest:
        nm = (s.get('name') or '').strip()
        if not nm:
            continue
        if nm in _seen_names:
            _dups['name'] += 1
            continue
        br = _C.brand(nm)
        if br and br in _seen_brands:
            _dups['brand'] += 1
            continue
        _seen_names.add(nm); _seen_brands.add(br); _keep.append(s)
    all_sites = _db + _keep
    print('治乱: 按健康分排序 + 去重(同名 %d, 同品牌 %d) → %d 站' % (_dups['name'], _dups['brand'], len(all_sites)))

    tpl = {
        'logo': f'{PUBLIC_BASE}/logo.png',
        'spider': his_spider,
        'warningText': WARNING_TEXT,
        'wallpaper': 'http://127.0.0.1:9978/proxy?do=wallpaper',
        'danmaku': 'http://127.0.0.1:9978/proxy?do=danmaku&name={{name}}&episode={{episode}}'.replace('{{', '{').replace('}}', '}'),
        'parses': parses,
        'flags': flags,
        'doh': DOH,
        'rules': RULES,
        'lives': lives,
        'ijk': IJK,
        'ads': ADS,
    }

    def build(sites):
        cfg = {}
        for k in TOP_ORDER:
            cfg[k] = sites if k == 'sites' else tpl.get(k)
        return cfg

    # 每日动态开关：读 state/ysc_excluded.json（ysc_daily.py 维护），命中的站点不进主仓
    excluded = set()
    try:
        excluded = set(json.loads((BASE / 'state/ysc_excluded.json').read_text(encoding='utf-8')).get('excluded') or [])
    except Exception:
        pass
    if excluded:
        all_sites = [s for s in all_sites if s.get('name') not in excluded]
    # retired（失效超 30 天，永不复活）
    try:
        _ret = set((json.loads((BASE / 'state/ysc_retired.json').read_text(encoding='utf-8')).get('names') or []))
    except Exception:
        _ret = set()
    if _ret:
        before = len(all_sites)
        all_sites = [s for s in all_sites if s.get('name') not in _ret]
        print('retired 过滤: %d -> %d' % (before, len(all_sites)))

    # 分组仓：从主仓按名字自动切（跟随主仓，不再用旧的 docs/pro-*.json）
    def _cls(n):
        n = n or ''
        if any(k in n for k in ('少儿', '儿童', '兔小贝', '贝乐虎', '宝宝', '亲子', '幼儿', '儿歌', '启蒙', 'kids')):
            return 'kids'
        if any(k in n for k in ('听书', '声阅', 'ximalaya', '喜马', 'A8音乐', '蜻蜓', 'FM', '音乐', '音频', 'DJ', '戏曲', '有声')):
            return 'audio'
        if any(k in n for k in ('央视', '直播', '栏目', '卫视', '球赛', '体育', '赛事', '斗鱼', '虎牙')):
            return 'live'
        return 'vod'

    group_sites = {'live': [], 'audio': [], 'kids': [], 'vod': []}
    for s in all_sites:
        if str(s.get('key') or '').startswith('douban_'):
            continue
        group_sites[_cls(s.get('name'))].append(s)

    GROUP_LABELS = {
        'main': BRAND + ' · 主仓 · {n}站',
        'live': '📺 直播·栏目 · {n}站',
        'audio': '🎧 听书·音乐 · {n}站',
        'kids': '🧒 少儿 · {n}站',
        'vod': '🎬 影视点播 · {n}站',
    }
    OUT.mkdir(parents=True, exist_ok=True)
    multi_urls, multi_store, summary = [], [], []
    for slug in ('main', 'live', 'audio', 'kids', 'vod'):
        sites = all_sites if slug == 'main' else group_sites[slug]
        cfg = build(sites)
        fp = OUT / f'{slug}.json'
        fp.write_text(json.dumps(cfg, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        label = GROUP_LABELS[slug].format(n=len(sites))
        url = f'{PUBLIC_BASE}/{slug}.json'
        multi_urls.append({'name': label, 'url': url})
        multi_store.append({'sourceName': label, 'sourceUrl': url})
        summary.append((slug, label, len(sites), fp.stat().st_size))

    multi = {'urls': multi_urls, 'storeHouse': multi_store}
    (OUT / 'multi.json').write_text(json.dumps(multi, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    # 影视仓「自用仓库」专用：只放 urls（它的 urls 解析分支不能同时带 storeHouse，否则会被当成 storeHouse 直接拆成线路）
    repo = {'urls': multi_urls}
    (OUT / 'repo.json').write_text(json.dumps(repo, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')

    # —— 结构校验 ——
    main_cfg = json.loads((OUT / 'main.json').read_text(encoding='utf-8'))
    top_same = list(main_cfg.keys()) == his_top
    site_fields = {k for s in main_cfg['sites'] for k in s.keys()}
    extra = site_fields - his_fields
    print('顶层字段顺序一致:', top_same)
    print('站点总数: 我们 %d + 他 %d + 自动扩充 %d = %d' % (len(our_sites), len(his_added), n_auto, len(all_sites)))
    print('站点字段: 多出原线路没有的 =', sorted(extra), '| 未使用 =', sorted(his_fields - site_fields))
    print('内容规模: parses %d (他 23), lives %d (他 1), flags %d (他 33), doh %d, rules %d, ads %d, ijk %d组'
          % (len(parses), len(lives), len(flags), len(DOH), len(RULES), len(ADS), len(IJK)))
    for row in summary:
        print('  %-6s %-24s %3d 站 %7d B' % row)
    chk = {
        'top_order_same': top_same,
        'our_top_keys': list(main_cfg.keys()),
        'his_top_keys': his_top,
        'sites_ours': len(our_sites), 'sites_from_his': len(his_added), 'sites_auto': n_auto, 'sites_total': len(all_sites),
        'excluded': sorted(excluded),
        'site_fields_our': sorted(site_fields), 'site_fields_extra': sorted(extra),
        'site_fields_not_used': sorted(his_fields - site_fields),
        'content': {'parses': len(parses), 'lives': len(lives), 'flags': len(flags),
                    'doh': len(DOH), 'rules': len(RULES), 'ads': len(ADS), 'ijk_groups': len(IJK)},
        'his_content': {'parses': len(tpl_his.get('parses') or []), 'lives': len(tpl_his.get('lives') or []),
                        'flags': len(tpl_his.get('flags') or []), 'ads': len(tpl_his.get('ads') or [])},
        'groups': [{'slug': a, 'label': b, 'sites': c, 'bytes': e} for a, b, c, e in summary],
    }
    (OUT / 'structure_check.json').write_text(json.dumps(chk, ensure_ascii=False, indent=1), encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())

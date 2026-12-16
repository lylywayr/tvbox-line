#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""精挑细选：从家庭测速结果(local.json + speed.json)中筛出「无黄 + 直连可看 + 高速」的精选线路
规则：成人关键词过滤、需翻墙/外网/机场/梯子标记过滤、实测下载 >= 3000 kbps 且 TTFB <= 2000ms、
      品牌归一化去重只留最快的一条
输出：docs/pro.json、docs/pro-api.json、docs/pro-spider.json、docs/multi-pro.json、docs/pro_stats.json
"""
import re, json, datetime
from pathlib import Path
from urllib.parse import urlparse

BASE = Path(__file__).resolve().parent
PUBLIC = 'https://lylywayr.github.io/tvbox-auto'

CN_BAD = ['瑟', '色情', '色剧场', '好色', '女优', '无码', '有码', '里番', '成人', '18禁', '🔞', '黑料', '吃瓜',
          '探花', '偷拍', '自拍', '约炮', '少妇', '人妻', '萝莉', '乱伦', '三级', '禁片', '骚', '淫', '撸',
          '嫩模', '国产资源', '小姐姐', '未流出', '爽爽', '夜色', '杏吧', '猫咪', '黄瓜', '麻豆', '草榴',
          '蜜桃', '约啪', '伦理片', '鲨鱼', '沙鱼', '小鸡', 'AV', '暗网', '番号', '色戒', 'asmr', '色欲', '18+', '(18)']
EN_BAD = ['av', 'xxx', 'xnxx', 'xvideo', 'porn', 'erotic', 'sex', 'hentai', 'adult', 'nsfw']
INDIRECT_BAD = ['翻墙', 'FQ', '🪜', '外网', '机场', '• 外', '•外', '(外)', '（外）']


def is_adult(name):
    l = (name or '').lower()
    for k in CN_BAD:
        if k.lower() in l:
            return k
    for k in EN_BAD:
        if re.search(r'(?<![a-z])' + k + r'(?![a-z])', l):
            return k
    return None


def is_indirect(name):
    u = (name or '').upper()
    for k in INDIRECT_BAD:
        if k.upper() in u or k in name:
            return k
    return None


def brand(name):
    n = re.sub(r'\[[^\]]*\]', '', name or '')
    n = re.sub(r'[（(][^）)]*[）)]', '', n)
    n = re.sub(r'[^\w\u4e00-\u9fff]+', '', n).lower()
    if not n.isdigit():
        n = re.sub(r'\d+$', '', n)
    for suf in ('资源站', '资源', '影视', '采集', '点播', '秒播', '在线', '线路', '接口'):
        if n.endswith(suf) and len(n) > len(suf):
            n = n[:-len(suf)]
    core = n
    m = re.sub(r'^\d+', '', n)
    if m: n = m
    m = re.sub(r'\d+$', '', n)
    if m: n = m
    return n or core or 'raw:' + (name or '')



def _norm_cfg(d):
    """iOS TVBox-Swift 严格 Codable：数值字段必须为 int，不能是字符串/bool"""
    for k in ('sites', 'parses', 'lives'):
        for x in d.get(k, []) or []:
            for f in ('type', 'searchable', 'filterable', 'quickSearch', 'playerType'):
                v = x.get(f)
                if isinstance(v, bool): x[f] = int(v)
                elif isinstance(v, str) and v.strip().lstrip('-').isdigit(): x[f] = int(v)
    return d

def main():
    loc = json.loads((BASE / 'docs/local.json').read_text())
    sp = json.loads((BASE / 'docs/speed.json').read_text())
    by = {s['name'][:28]: s for s in loc['sites']}
    ok = [r for r in sp['results'] if r.get('ok') and r['name'] in by]
    reasons = {'adult': [], 'indirect': [], 'slow': [], 'dup': [], 'unstable': []}
    sel = []
    for r in ok:
        nm = r['name']; kb = r.get('kbps') or 0; tt = r.get('ttfb_ms') or 9999
        a = is_adult(nm)
        if a:
            reasons['adult'].append(nm); continue
        d = is_indirect(nm)
        if d:
            reasons['indirect'].append(nm); continue
        if kb < 3000 or tt > 2000:
            reasons['slow'].append(nm); continue
        sel.append(r)
    best = {}
    for r in sel:
        b = brand(r['name'])
        if b in best:
            reasons['dup'].append(r['name'])
            if (r.get('kbps') or 0) > (best[b].get('kbps') or 0):
                best[b] = r
        else:
            best[b] = r
    # 模拟测试中复测仍失败的不稳定源：直接剔除
    STABLE_EXCLUDE = {'布布追剧', '👖裤佬丨八戒丨PY', '无尽CC'}
    for r in list(best.values()):
        if r.get('name') in STABLE_EXCLUDE:
            best.pop(brand(r['name']), None)
            reasons.setdefault('unstable', []).append(r['name'])
    chosen = sorted(best.values(), key=lambda r: -(r.get('kbps') or 0))
    sites = [by[r['name']] for r in chosen]
    # 重新分配 key
    used = set(); out = []
    for s in sites:
        s = dict(s)
        if not s.get('key') or s['key'] in used:
            base = s.get('key') or 'pro'
            i = 2
            while f'{base}_{i}' in used: i += 1
            s['key'] = base if base not in used else f'{base}_{i}'
        used.add(s['key'])
        out.append(s)

    def pack(sites_list, name):
        cfg = {'sites': sites_list}
        for k in ('parses', 'lives', 'flags'):
            if loc.get(k): cfg[k] = loc[k]
        return _norm_cfg(cfg)

    # 全部显式开启搜索（影视仓搜索时才显示所有源；缺省值虽然也是 1，但显式写死最稳）
    for s in out:
        s['searchable'] = 1
        s['quickSearch'] = 1
    # 站点分类回填（对齐 sylvan97/tvbox-hub 做法：全站带 categories）
    catf = BASE / 'state' / 'categories.json'
    cats = {}
    if catf.exists():
        try: cats = json.loads(catf.read_text())
        except Exception: cats = {}
    for s in out:
        c = cats.get(s['name'])
        if c and not s.get('categories'):
            s['categories'] = c[:12]
    api_sites = [s for s, r in zip(out, chosen) if s['type'] in (0, 1)]
    spider_sites = [s for s, r in zip(out, chosen) if s['type'] == 3]
    docs = BASE / 'docs'
    (docs / 'pro.json').write_text(json.dumps(pack(out, 'pro'), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    (docs / 'pro-api.json').write_text(json.dumps(pack(api_sites, 'api'), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    (docs / 'pro-spider.json').write_text(json.dumps(pack(spider_sites, 'spider'), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    def _cls(n):
        if any(k in n for k in ('少儿', '儿童', '兔小贝')): return 'kids'
        if any(k in n for k in ('听书', '声阅', 'ximalaya', 'A8音乐', '蜻蜓FM', '音乐', '音频')): return 'audio'
        if any(k in n for k in ('央视', '直播', '栏目', 'b站', '哔哩', '综艺')): return 'live'
        return 'vod'
    groups = {'vod': [], 'live': [], 'audio': [], 'kids': []}
    for s in out:
        groups[_cls(s['name'])].append(s)
    labels = {'vod': '🎬 影视点播', 'live': '📺 直播·栏目', 'audio': '🎧 听书·音乐', 'kids': '🧒 少儿'}
    for k, arr in groups.items():
        (docs / f'pro-{k}.json').write_text(json.dumps(pack(arr, k), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    multi = {'urls': [
        {'name': f'⭐ 推荐 · 总仓 · {len(out)}站', 'url': f'{PUBLIC}/pro.json'},
    ] + [
        {'name': f'{labels[k]} · {len(groups[k])}站', 'url': f'{PUBLIC}/pro-{k}.json'}
        for k in ('live', 'audio', 'kids', 'vod') if groups[k]
    ]}
    multi['storeHouse'] = [{'sourceName': u['name'], 'sourceUrl': u['url']} for u in multi['urls']]
    (docs / 'multi-pro.json').write_text(json.dumps(multi, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    # 二级：接口/爬虫分组「多线路」
    split = {'urls': [
        {'name': f'⚡ 接口源 · {len(api_sites)}站', 'url': f'{PUBLIC}/pro-api.json'},
        {'name': f'🧲 爬虫源 · {len(spider_sites)}站', 'url': f'{PUBLIC}/pro-spider.json'},
    ]}
    split['storeHouse'] = [{'sourceName': u['name'], 'sourceUrl': u['url']} for u in split['urls']]
    (docs / 'multi-split.json').write_text(json.dumps(split, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    # 多仓地址：多个「多线路」汇合（每条指向一个多线路文件）
    repo = {'urls': [
        {'name': f'⭐ 无黄高速精选仓 · {len(out)}站', 'url': f'{PUBLIC}/multi-pro.json'},
        {'name': f'🧩 接口/爬虫分组仓 · {len(out)}站', 'url': f'{PUBLIC}/multi-split.json'},
        {'name': '📚 全量聚合仓 · 61线路', 'url': f'{PUBLIC}/multi.json'},
    ]}
    repo['storeHouse'] = [{'sourceName': u['name'], 'sourceUrl': u['url']} for u in repo['urls']]
    (docs / 'multi-repo.json').write_text(json.dumps(repo, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    (docs / 'pro-lite.json').write_text(json.dumps({'sites': _norm_cfg({'sites': [dict(x) for x in out]})['sites']}, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    stats = {
        'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'selected': len(out), 'api': len(api_sites), 'spider': len(spider_sites),
        'removed': {k: len(v) for k, v in reasons.items()},
        'sites': [{'name': s['name'], 'type': s['type'], 'kbps': r.get('kbps'), 'ttfb_ms': r.get('ttfb_ms'),
                   'engine': r.get('engine', 'api'), 'host': urlparse(s['api']).netloc} for s, r in zip(out, chosen)],
    }
    (docs / 'pro_stats.json').write_text(json.dumps(stats, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print('selected', len(out), 'api', len(api_sites), 'spider', len(spider_sites))
    print('removed', {k: len(v) for k, v in reasons.items()})
    for s, r in zip(out, chosen):
        print(f"{r.get('kbps'):>7} t{s['type']} {s['name']}")


if __name__ == '__main__':
    main()

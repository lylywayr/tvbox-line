# tvbox-auto — 影视仓 / TVBox 全自动多仓线路

自动抓取公开多仓源 → BFS 展开子仓 → 站点探活 → 去重合并 → 生成多仓索引 / 单仓配置 / 体检面板 → GitHub Pages 发布。每天由 GitHub Actions 自动跑一轮。

## 订阅地址

| 用途 | 地址 |
| --- | --- |
| ⭐ **无黄高速精选多仓**（首选） | `https://lylywayr.github.io/tvbox-auto/multi-pro.json` |
| ⭐ 无黄高速精选单仓（约 58 站） | `https://lylywayr.github.io/tvbox-auto/pro.json` |
| 🎯 影视仓 / TVBox **多仓**（全量） | `https://lylywayr.github.io/tvbox-auto/multi.json` |
| 合并且探活的**单仓**配置 | `https://lylywayr.github.io/tvbox-auto/config.json` |
| 家庭宽带实测优选（本地探活排序） | `https://lylywayr.github.io/tvbox-auto/local.json` |
| 极速榜（家庭宽带实测下载速度排序） | `https://lylywayr.github.io/tvbox-auto/fast.json` |
| iOS 专用单仓（仅 type0/1，按速度排序） | `https://lylywayr.github.io/tvbox-auto/ios.json` |
| 测速明细（API + 爬虫源） | `https://lylywayr.github.io/tvbox-auto/speed.json` |
| 爬虫源测速明细（drpy/py） | `https://lylywayr.github.io/tvbox-auto/speed_drpy.json` |
| 体检面板 | `https://lylywayr.github.io/tvbox-auto/` |
| 统计 JSON | `https://lylywayr.github.io/tvbox-auto/stats.json` |

国内加速镜像（同内容，任选其一）：

- jsDelivr：`https://cdn.jsdelivr.net/gh/lylywayr/tvbox-auto@main/docs/multi.json`
- raw：`https://raw.githubusercontent.com/lylywayr/tvbox-auto/main/docs/multi.json`
- gh-proxy：`https://gh-proxy.org/https://raw.githubusercontent.com/lylywayr/tvbox-auto/main/docs/multi.json`

> 多仓索引里的每条分仓配置都指向本仓库 `docs/repo/*.json`，所以只要这一个订阅地址即可。

## 仓库结构

```
pipeline.py              聚合管线（纯 Python 标准库）
sources.json             种子源清单（182 条：多仓索引 + 直接单仓）
state/health.json        跨轮健康记录（连续 2 轮探活失败才剔除，抗抖动）
state/history.jsonl      每轮统计历史
docs/                    生成产物（GitHub Pages 发布目录）
docs/multi.json          多仓索引（urls → docs/repo/*.json + 合并单仓）
docs/config.json         全量合并单仓
docs/repo/NN-xxxx.json   各分仓清洗后的单仓配置
docs/stats.json          本轮统计
docs/index.html          体检面板
.github/workflows/update.yml  每日定时构建 + 提交
```

## 工作流程

1. **候选源**：`sources.json` 种子 + 每轮从 4 个公开维护仓库（ShanguiL/tvbox-multi、zhuzhuyule/juhe-subhub、h836219688-lang/tvbox-src、sylvan97/tvbox-hub）自动发现新源。
2. **展开**：支持 `urls` 多仓格式，BFS 最多 4 层、全局 URL 去重、单轮上限 2500 个地址。
3. **探活**：
   - `type 1 / 0 / 2`（远程 JSON/XML 接口）：请求 `ac=list`，校验返回列表非空；失败再试 `ac=videolist`。
   - `type 4`（远程 jar）：Range 取前 4 字节校验 ZIP 头。
   - `type 3`（csp 爬虫）：`ext`/`api` 若是 URL 则探测可达性；内嵌爬虫标记为「内嵌」，不误杀。
   - 连续 2 轮失败才剔除（`state/health.json`），单轮波动保留。
4. **合并**：两级去重 —— API 指纹（type 0/1/2/4 按规范化 API：scheme/host/www/尾斜杠统一、丢弃 ac/pg/wd 等分页参数，保留 url 类业务参数；type 3 按 `api+ext`）+ 品牌名（去 emoji/符号/空格/大小写，同品牌只留探活最好、延迟最低的一条）；parses/lives 按规范化 URL 去重；合并 flags、保留各分仓 `spider`。
5. **发布**：写入 `docs/`，Actions 自动 commit，GitHub Pages 直接托底；整轮有 25 分钟时间预算，超时自动降级收尾。

## 本地运行

```bash
python3 pipeline.py --out-dir docs            # 完整一轮
python3 pipeline.py --limit-sources 5 --no-discovery --out-dir /tmp/t  # 调试
```

家庭网络二次探活与测速：`python3 probe_local.py`、`python3 speed_test.py`（家用宽带直测 maccms 接口源，288 源）、`python3 spider_speed.py`（模拟影视仓环境跑爬虫源）。

### 影视仓环境模拟（爬虫源测速）

- 运行时：[drpy-node](https://github.com/Hululu007/drpy-node)（`/root/drpy-node`，端口 5757；`./sim_env.sh` 启动）
  - drpyS 引擎：`spider/js/*.js`（drpy2/drpy3 规则），接口 `/api/<module>`
  - hipy 引擎 + T4 python 守护：`spider/py/*.py`（`.py` 蜘蛛），接口 `/api/<module>?do=py`
  - 安装：`apk add nodejs npm py3-requests py3-lxml py3-beautifulsoup4 py3-cryptography py3-pycryptodome`；`npm install --ignore-scripts`
  - 两处兼容补丁：`spider/py/base/spider.py` 的 `localProxy/isVideoFormat/manualVideoCheck` 改为默认实现；`spider/py/core/t4_daemon.py` 的 `Spider(t4_api=...)` 加无参构造 fallback
- 测速脚本 `spider_speed.py`：type3 中 `.py` / `drpy JS` 源 → 写规则/蜘蛛 → 首页→分类→详情→播放地址→拉流测速，断点续跑 `state/spider_speed_state.json`
- 覆盖：`.py` 350 源测出 59 个可播，drpy JS 322 源测出 7 个（drpy2 旧语法在 drpy3 引擎上兼容有限），`csp_*`（Android dex，568 个）需真机 ART 才能跑，未模拟
- 合并后总榜：989 源试速、176 源测出速度，中位 9.5 Mbps

可选参数：`--deadline 1500`、`--max-merged 1500`、`--max-probe 12000`、`--publish-kv`（额外推送 Cloudflare KV 镜像）。

## 自定义

- 增删种子源：改 `sources.json` 的 `sources` 数组（`name` / `url` / `kind`: `multi|single|auto`）。
- 屏蔽关键词：`pipeline.py` 的 `BAD_WORDS`。
- 改发布域名：环境变量 `TVBOX_PUBLIC_BASE`。
- 定时：`.github/workflows/update.yml` 的 cron（UTC）。

## 触发方式

- 定时：每天 20:15 UTC（北京时间 04:15）
- 手动：Actions → tvbox-auto update → Run workflow
- 修改 `pipeline.py` / `sources.json` / workflow 后自动触发一轮

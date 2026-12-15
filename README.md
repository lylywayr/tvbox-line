# tvbox-auto — 影视仓 / TVBox 全自动多仓线路

自动抓取公开多仓源 → BFS 展开子仓 → 站点探活 → 去重合并 → 生成多仓索引 / 单仓配置 / 体检面板 → GitHub Pages 发布。每天由 GitHub Actions 自动跑一轮。

## 订阅地址

| 用途 | 地址 |
| --- | --- |
| 🎯 影视仓 / TVBox **多仓**（推荐） | `https://lylywayr.github.io/tvbox-auto/multi.json` |
| 合并且探活的**单仓**配置 | `https://lylywayr.github.io/tvbox-auto/config.json` |
| 家庭宽带实测优选（本地探活排序） | `https://lylywayr.github.io/tvbox-auto/local.json` |
| 极速榜（家庭宽带实测下载速度排序） | `https://lylywayr.github.io/tvbox-auto/fast.json` |
| 测速明细 | `https://lylywayr.github.io/tvbox-auto/speed.json` |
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

家庭网络二次探活与测速：`python3 probe_local.py`、`python3 speed_test.py`（均在 Ubuntu 家用宽带上跑，产出 local.json / fast.json / speed.json 并推回仓库）。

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

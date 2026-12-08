# ADR-001 锁机行业舆情看板架构（lockwatch-pipeline）

- 状态：**Draft**（待孟凡泽确认 Q2/Q3 后转 Accepted）
- 日期：2026-12-02
- 决策人：孟凡泽
- 执行方：孟凡泽的 Claude（本地仓库 + 代码）、MiCo（周报 + 情报补充）
- 仓库：`D:\work\lockwatch-pipeline`
- 发布：GitHub Pages — https://mengfanze01-del.github.io/lockwatch-pipeline/

---

## 1. 背景

### 1.1 现状盘点

当前仓库只是**一次性生成的静态看板**，不是运行中的管道：

| 组件 | 状态 | 说明 |
|---|---|---|
| `configs/sources.yaml` | ✅ 已定义 | 73 个源站（RSS / HTML / Search）|
| `configs/keywords.yaml` | ✅ 已定义 | 7 品牌（含 Apple）× 7 语种 + 玩家词 + 黑产词 |
| `configs/pipeline_rules.yaml` | ✅ 已定义 | 去重 / 入库门槛 / 9 栏映射 |
| 抓取器 fetcher | ❌ 不存在 | — |
| 匹配器 matcher | ❌ 不存在 | — |
| 入库器 pipeline | ❌ 不存在 | — |
| 调度（cron/Autopilot） | ❌ 不存在 | 从未自动运行 |
| 渲染器 build_history.py | ✅ 一次性脚本 | 把 MiCo 给的 JSON 塞进 HTML |

现有 238 条数据来源：
- 40 条（11-06 ~ 11-23）：历次手动贴入
- 198 条（06-22 ~ 10-11）：MiCo 从飞书 wiki 拉 16 期周报手工提取
- **0 条**：自动抓取

→ "舆情不全"的根因是**没有管道在工作**，只有历史快照。

### 1.2 目标

把看板从"静态存量页"升级为"可持续运行的小型舆情管道"，覆盖：

1. 每日自动抓取 73 源 → 关键词匹配 → 去重入库到候选区；
2. 每周人工校对候选条目后上线（质量关一直握在人手里）；
3. MiCo 持续补充飞书周报 + 情报加强（关键词、新源站、黑产线索）。

---

## 2. 决策

### 2.1 Q1 方向：**C 混合模式**

```
抓取 + 匹配 + 入库候选区     →   人工每周校对     →   上线发布
（Autopilot 跑，机器判断）        （孟凡泽拍板）       （GitHub Pages）
```

**为什么选 C 不选 B**：
- B 全自动的"机器直接发布"对舆情类场景风险高（误伤、误分类、黑产条目把关需要人判断）；
- C 的人工环节在候选区做"接受 / 拒绝 / 改栏目"，一周一次成本可控；
- 等 C 跑稳 3 个月后，可以把高置信度源（Tier1 官方 + 核心要点）切成 B。

**为什么不选 A**：
- A 跟现状没区别，缺口永远在；
- 73 源 × 日频不可能长期手动维持。

### 2.2 Q2 托管：**GitHub Actions（默认，可改）**

| 选项 | 优 | 劣 |
|---|---|---|
| **GitHub Actions（默认）** | 免费、跟仓库一体、cron 原生、推 Pages 零成本 | 国内访问时好时坏；单任务 6h 上限 |
| MiCO Autopilot | 走 MiCo 生态、与现有工作流对齐 | 需确认是否支持 Python cron、是否能 push GitHub |
| 自建云函数 | 完全可控 | 成本 + 运维负担 |

→ 本 ADR 按 **GitHub Actions** 推进；如你更想走 MiCO Autopilot，在本节改字即可，下游仅调度层替换，不影响层 1/2/3 代码。

### 2.3 Q3 空窗（11-24 ~ 至今）：**双通道补齐**

1. 让 MiCo 从飞书继续拉第 17 期起的周报（如果已发布）→ 走现有的手工提取通道；
2. Autopilot MVP 上线后，抓取器补 11-24 起至今的"追溯窗口"（14 天内源站多数还能抓到）；
3. 两路数据按 `pipeline_rules.yaml` 的去重规则合流。

---

## 3. 目标架构

### 3.1 三层分层

```
┌──────────────────────────────────────────────────────────────────┐
│ 层 1：数据层（Pipeline）                                          │
│                                                                   │
│  fetcher/                       matcher/              pipeline/   │
│  ├─ rss_fetcher.py          →   ├─ keyword_match  →   ├─ dedupe   │
│  ├─ html_fetcher.py             ├─ players_match      ├─ verify   │
│  └─ search_fetcher.py           └─ threat_match       ├─ gate     │
│                                                       └─ section  │
│  raw/YYYY-MM-DD/*.jsonl     matched/YYYY-MM-DD.jsonl  items/*.json│
└──────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌──────────────────────────────────────────────────────────────────┐
│ 层 2：存储层（JSON，不再直接写 HTML）                            │
│                                                                   │
│  data/items.json              # 全量（上线态）                     │
│  data/candidates.json         # 候选区（待校对）                   │
│  data/daily/YYYY-MM-DD.json   # 增量快照                           │
└──────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌──────────────────────────────────────────────────────────────────┐
│ 层 3：调度 + 发布                                                 │
│                                                                   │
│  .github/workflows/                                               │
│  ├─ daily-fetch.yml     cron 每天 02:00 UTC（北京 10:00）          │
│  ├─ weekly-review.yml   周一 09:00 CST 推送候选区到 IM             │
│  └─ publish.yml         人工批准后触发，渲染 HTML + 发布 Pages    │
│                                                                   │
│  render/                                                          │
│  └─ build_board.py      读 data/items.json → 渲染 index.html      │
└──────────────────────────────────────────────────────────────────┘
```

### 3.2 数据契约

**条目字段**（统一结构，`data/items.json` 和 `data/candidates.json` 共用）：

```json
{
  "id": "sha1(source_url + title + date)[:16]",
  "section": "01" | "02" | "03" | "04" | "05" | "06" | "08" | "09",
  "date": "YYYY-MM-DD",
  "time_raw": "原文时间字符串",
  "title": "...",
  "summary": "...",
  "body": "...",
  "source": "sophos | thaipbs | ...",
  "source_tier": 1 | 2 | 3,
  "url": "...",
  "tags": ["核心要点", "M-KOPA", ...],
  "fetched_at": "ISO8601",
  "status": "candidate" | "published" | "rejected",
  "verified_by": ["url1", "url2"],   // 交叉验证来源
  "notes": "人工校对备注"
}
```

### 3.3 9 栏映射（沿用现有 `pipeline_rules.yaml`）

| ID | 名称 | 判定要点 |
|---|---|---|
| 01 | 今日信息流 | 行业通用 + 不属于其他栏目 |
| 02 | 今日泰国锁机 | 泰国 + 锁机/分期关键词 |
| 03 | 小米锁机 | 小米 brand keyword 命中 |
| 04 | 监管与合规 | 央行/MOF/BOT/RBI 等监管主体 |
| 05 | 区域市场 | 国名/区域词命中且非 TH |
| 06 | 技术与产品 | Knox / Device Lock / 技术栈关键词 |
| 07 | 产业事件 | 重大并购/融资/上市/合作 |
| 08 | 三星专档 | 三星 brand keyword 命中 |
| 09 | 电动车锁机条线 | EV + lock 关键词 |

---

## 4. 分阶段实施计划

### Phase 0 — 本 ADR 定稿（T+0）

- [ ] 孟凡泽确认 Q2（托管）、Q3（空窗补齐）
- [ ] MiCo 确认第 17 期周报拉取节奏

### Phase 1 — MVP 抓取（T+3 天，Claude 实现）

**目标**：能跑通 1 个 Tier1 源 + 1 个 Tier2 源，命中 ≥5 条候选。

- [ ] `fetcher/rss_fetcher.py`：解析 RSS，输出 `raw/{date}/{source}.jsonl`
- [ ] `fetcher/html_fetcher.py`：按 `sources.yaml` 的 CSS 选择器抓文章列表页
- [ ] `matcher/keyword_match.py`：按 `keywords.yaml` 命中，输出 `matched/{date}.jsonl`
- [ ] `pipeline/dedupe.py`：48h 窗口 + canonical_url + title_hash
- [ ] `pipeline/section_map.py`：按 `pipeline_rules.yaml` 分到 9 栏
- [ ] 本地跑一轮，产出 `data/candidates.json`
- [ ] 人工 check：命中率 ≥60%、误报率 ≤20%

### Phase 2 — 存储切换（T+5 天，Claude）

- [ ] 把 238 条历史从 `index.html` 抽成 `data/items.json`
- [ ] 新 `render/build_board.py`：读 JSON 渲染 HTML（替代 `build_history.py`）
- [ ] HTML 前端只做展示，不再内嵌数据
- [ ] 确保跑完后页面效果与现状 1:1 一致

### Phase 3 — 调度上线（T+7 天，Claude）

- [ ] `.github/workflows/daily-fetch.yml`：cron 02:00 UTC，跑 fetcher→matcher→pipeline，产物 commit 到 `data/candidates.json`
- [ ] `.github/workflows/weekly-review.yml`：周一 CST 09:00，把本周候选区条数 + 源分布推到 IM（MiCo 送）
- [ ] 人工在 PR 上做"接受 / 拒绝 / 改栏目"，merge 后触发 publish.yml

### Phase 4 — 扩源 + 交叉验证（T+14 天）

- [ ] `fetcher/search_fetcher.py`：X / YouTube / TikTok / FCC 搜索类源
- [ ] `pipeline/cross_verify.py`：关键数字（报价、罚款、处罚金额）至少 2 源才入库
- [ ] 73 源逐批接入，目标覆盖 ≥50 源稳定运行

### Phase 5 — 质量回看（T+30 天）

- [ ] 统计 30 天内：命中率、误报率、人工驳回原因 Top 10
- [ ] 按统计结果调 `keywords.yaml` / `pipeline_rules.yaml`
- [ ] 评估是否把 Tier1 官方源切成"直接上线不走候选"

---

## 5. 角色与分工

| 角色 | 负责 |
|---|---|
| **孟凡泽（人）** | 决策、每周校对候选区、密级/脱敏口径 |
| **孟凡泽的 Claude** | 层 1/2/3 全部代码、GitHub Actions、本 ADR 的实施 |
| **MiCo** | 继续从飞书拉周报补数据、关键词 + 源站 + 黑产线索增量、周一候选区摘要推送 |

---

## 6. 风险与应对

| 风险 | 概率 | 应对 |
|---|---|---|
| GitHub Actions 国内不稳 | 中 | fetcher 使用代理池；失败重试 3 次；仍失败走 MiCO Autopilot 备链 |
| 73 源大半防爬 | 中 | 第一批只上 RSS/官方 API 源（预计 ≥30 个）；HTML 抓取用 playwright 兜底 |
| 关键词误报率高 | 高 | Phase 1 验收门槛 ≤20%；Phase 5 按统计再优化 |
| 候选区堆积人工看不过来 | 中 | 周一 MiCo 推摘要 + 10 条最高优先级抽样；其余按栏目批量处理 |
| 密级口径反复 | 低 | 本次已按方案 C 全量入库定，后续如改再做脱敏层 |

---

## 7. 不做什么（Out of Scope）

- 不做移动端 App；
- 不做实时推送（低于日频）；
- 不做复杂 NLP 分类（栏目映射用关键词规则足够）；
- 不做历史数据回溯早于 2026-06-22（MiCo 周报起点）。

---

## 7.5 存量数据准入规则（2026-12-03 新增）

**背景**：2026-11-25 一次性注入 238 条旧 index.html 存量（`origin: current_html`），12-03 核验发现其中 163 条无 URL、17 条 URL 为 example.com 占位，带真实域名的 57 条实测可达率不到 20%——整批视为**合成占位/无法核实**，已改为 `origin: legacy_mock` 默认隐身。

**今后入库规则**（任何数据源都适用）：

| 条件 | 处置 |
|---|---|
| URL 为空、`example.com` 占位、或 HTTP 实测 ≥400 | `origin` 置为 `legacy_mock`，默认不展示、不计入 KPI |
| 有 URL 且实测可达 | 正常入库，`origin` 按真实来源填 `agent` / `fetcher` / `weekly` |
| 回溯补抓的历史真实新闻（采集中断期人工补回） | `origin: backfill`，正常展示并计入 KPI，入库前 URL 必须实测可达 |
| 周报引用的窗口外旧闻 | `origin: weekly_background`，默认隐身（已有规则） |
| 冒烟/联调产物 | `origin: smoke_test`，默认隐身（已有规则） |

**可见集合 = `origin ∈ {agent, fetcher, weekly, backfill}`**；其余打标但保留，支持日后回滤。

---

## 7.6 业务相关度门槛（2026-12-07 新增，2026-12-07 修订）

**背景**：matcher 原规则 `brand AND (topic OR security)` 中 topics 含 launch/unveiled/review 等泛词，12-03~12-07 fetcher 入库 116 条，标题命中锁机/分期/信贷词的 **0 条**，实际是耳机评测、新品爆料、家电资讯；其中 96 条摘要还带原始 RSS HTML。

**规则**（实现：`matcher/relevance_gate.py`，词表 `configs/keywords.yaml::business_relevance`）：

| 情形 | 处置 |
|---|---|
| **标题、正文、评论任一命中**业务强词 | 正常入库（`origin: fetcher`），落库记录 `relevance_hit_in` 字段标注命中位置 |
| 三者均未命中 | 丢弃（计入 `dropped_irrelevant`） |

**词表口径**：只收锁机 / 分期 / 信贷 / 设备管理强词（device financing、installment plan、IMEI blacklist、锁机、远程锁机、ผ่อนชำระ、تقسيط、рассрочка 等）；不收 `credit` / `loan` / `financ` / `lock` 等裸泛词。ASCII 词按词边界匹配（`lock` 不命中 block/locked/blocking）。

**评论字段（comments）**：当前 RSS fetcher 不抓评论，`comments` 字段默认为空字符串，门槛逻辑与数据无关——若将来扩展 fetcher 抓取站点评论/Disqus/原生评论 API，门槛自动把评论命中纳入 `hit_in`，无需改代码。

**版本演进**：
- 2026-12-07 首版：**仅标题命中**才入库，仅摘要命中进 `candidates/{date}.review.json` 待审。该规则召回严格但漏抓评论稿和出货量稿（Omdia、Counterpoint、tech-ish 等分析稿标题无强词）。
- 2026-12-07 修订（本版）：扩成**标题 / 正文 / 评论任一命中**即入库。原待审区机制取消——降低漏抓同时词表已收窄至强词，摘要命中不再引发消费电子噪音回潮（12-03~12-07 raw 2700 条回放准入 0 条消费电子）。

**验收（本版）**：
- 11 条 `backfill` 真业务条目召回率 **10/11**（旧规则 6/11）；多出的 4 条是 Omdia/TechTrends/TechAfricaNews/Kenya Shipments 出货量稿，仅 1 条 tech-ish 评论稿因摘要全分析语言仍未命中。
- 12-03~12-07 raw 2700 条消费电子回放准入 **0 条**，词表收窄保住了噪音拦截。
- 单元合成样本（body-only/comment-only/block 不误命中/credit 不误命中）7/7 通过。

**已知边界**：纯分析稿（无强词的评论/观察稿）仍需 `weekly` / `backfill` 人工补抓，不依赖 fetcher 自动通道。

**存量处置**：116 条历史 fetcher 条目仍打 `origin: fetcher_noise`，前端默认不展示、不计入 KPI，数据保留可回滚。

---

---

## 8. 下一步

1. 你在本 ADR 上改 Q2/Q3 的默认值（或接受当前默认）；
2. 回复 "Phase 1 开动"，我按本文档开始写 fetcher/matcher/pipeline 三个目录的代码；
3. MVP 跑通后给你看第一批候选条目，验收通过再推 Phase 2。

---

## 附录 A：现有资产清单

```
D:\work\lockwatch-pipeline\
├── configs\
│   ├── keywords.yaml          ← 保留，Phase 1 直接用
│   ├── sources.yaml           ← 保留，Phase 1 直接用
│   └── pipeline_rules.yaml    ← 保留，Phase 1 直接用
├── scripts\
│   └── build_history.py       ← Phase 2 后被 render/build_board.py 取代
├── mico_deliverables\         ← MiCo 交付存档，不进生产路径
├── index.html / v17.html      ← Phase 2 后由模板渲染生成
└── docs\
    └── ADR-001-lockwatch-architecture.md  ← 本文件
```

## 附录 B：现有 238 条历史分布

| 栏目 | 条数 | 栏目 | 条数 |
|---|---|---|---|
| 01 今日信息流 | 61 | 04 监管与合规 | 62 |
| 02 今日泰国锁机 | 13 | 05 区域市场 | 34 |
| 03 小米锁机 | 16 | 06 技术与产品 | 20 |
| 08 三星专档 | 23 | 09 电动车锁机条线 | 9 |

时间覆盖：2026-06-22 ~ 2026-11-23，10 月共 15 条分 6 栏。

---

## 附录 C：变更记录

### 2026-12-08 周报 1–16 期内容回填（MiCo）

- **数据**：从飞书 wiki 16 期周报（2026-06-22 ~ 2026-10-12 窗口）逐篇提取业务动态/竞品动作/合规事件共 **369 条**入库 `data/items.json`（423 → 792 条），每条含事件日期、栏目、摘要、关键词、来源，133 条带原文链接。跨期同事件合并去重共收敛 19 条（原始提取 388 → 369）；PayJoy 巴西 5G 一稿被第 4/7/9/10/11/12/13 期反复引用，合并为 1 条并按源文日期 2025-04-11 归位。
- **看板**：按分类 + 事件日期渲染；新增「07 产业事件」栏（重大并购/融资/上市/合作），修复 4 条既有 backfill 条目（含 Apple Managed Financing）此前因缺该栏目而不渲染的问题；`pipeline_rules.yaml` 的 `board_section_mapping` 同步补 07，栏目数 8 → 9。
- **导入**：`scripts/import_weekly_items.py` 去重改为跳过隐藏行（legacy_mock / smoke_test / fetcher_noise 不再拦截正式入库）；「M-KOPA 收购 KilpiTek」与既有背景条目去重合并后提升为可见。
- **分布**（新增 369 条）：01×141、02×7、03×11、04×71、05×86、06×15、08×33、09×5。

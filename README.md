# morning-intel

`morning-intel` 是一个本地优先的 Python 3.12+ 命令行工具，用来支持工作日 09:30-10:10 的 Morning Intelligence 信息 review。

它的目标不是“刷更多信息”，而是把论文、经典阅读、市场 / 竞品、PhD lab、当前工作情报压缩成可复查、可保存、可持续迭代的 markdown brief。

## 你可以用它做什么

- 每天从配置好的来源扫描新条目。
- 按 lane、来源等级、关键词、时效性、证据强度和重复度做确定性评分。
- 生成中文 morning brief，保留原始标题、作者、项目名和链接。
- 把有价值条目标记为 `saved`，周末生成 weekly review。
- 可选使用 DeepSeek V4 Flash 做批量语义评分和批量中文摘要。
- 所有输出都落在本地 `knowledge/morning_intel/`，方便后续写 paper card、competitor card、lab card、work idea card。

## 项目原则

- 本地优先：配置、状态、扫描结果、brief 全部在本地。
- 白名单来源：只抓取 `config.json` 中启用的来源。
- 默认零 API key：规则评分和模板 brief 不需要任何付费 API。
- 可选 LLM：DeepSeek 只处理已抓取条目的评分/摘要，不做任意网页搜索。
- 不执行远程内容：RSS/Atom 只解析 XML；static page 只取 title 和 fingerprint。
- 可复查：scan JSON、SQLite state、markdown brief 都可打开检查。

## 目录结构

```text
MyMorningWorkflow/
  AGENTS.md                         future Codex session rules
  README.md                         使用手册入口
  config.example.json               配置模板
  config.json                       本地配置，git ignore
  .env                              本地 secret，git ignore
  .env.example                      本地 secret 模板
  scripts/
    morning_intel.py                主 CLI，标准库实现
  references/
    scoring.md                      评分规则
    source_policy.md                来源与安全策略
    morning_brief_template.md       daily brief 模板
  documentation/
    design.md                       代码结构和数据流
    configuration.md                如何改阅读方向、来源、LLM、输出
    operations.md                   日常操作、排障、维护
  knowledge/
    morning_intel/
      scans/                        每次 scan 的 JSON
      daily/                        每日 brief
      weekly/                       每周 review
      state.sqlite                  本地状态库
```

## 快速开始

```bash
cd /home/lulingjie/MyMorningWorkflow
cp config.example.json config.json
cp .env.example .env
python3 scripts/morning_intel.py init-config
python3 scripts/morning_intel.py selftest
```

如果你的系统里 `python` 指向 Python 3.12+，也可以把命令里的 `python3` 换成 `python`。

## 三个最常修改的地方

### 1. 修改当前阅读方向

改 `config.json` 里的 `keywords`。

例如想让 `work` 更关注 validation-report-driven patching：

```json
"keywords": {
  "work": [
    "validation report",
    "patch verification",
    "repo-level code editing",
    "structured JSON",
    "agent evaluation"
  ]
}
```

关键词用于：

- 匹配条目标题、摘要和 tag。
- 增加 `keyword_match_score`。
- 驱动 brief 中的模板化中文解释。
- 帮助 DeepSeek 摘要 prompt 聚焦。

### 2. 修改信息源

改 `config.json` 里的 `sources`。

一个来源长这样：

```json
{
  "id": "aider-releases",
  "name": "aider Releases",
  "type": "github_releases",
  "url": "https://github.com/Aider-AI/aider/releases.atom",
  "lane": "work",
  "tier": "T0",
  "enabled": true,
  "weight": 1.1
}
```

支持的 `type`：

- `rss`：普通 RSS/Atom。
- `arxiv`：arXiv Atom API，使用 `query`。
- `github_releases`：GitHub public `releases.atom`。
- `static_page`：只抓 title 和内容 fingerprint，不总结 HTML 全文。

`tier` 含义：

- `T0`：一手来源，如 official docs/blog、论文、GitHub repo、lab page。
- `T1`：高质量聚合，如 arXiv query。
- `T2`：高质量解读或市场报告。
- `T3`：社交媒体、newsletter、公开讨论，基础分较低。

### 3. 修改总结方式

默认是模板化中文解释，不用 API。DeepSeek 有两个可选能力：

- `summary_enabled`：对高分 Top N 条做批量中文摘要。
- `semantic_scoring_enabled`：在关键词评分后做批量语义相关性评分，并把结果写入 `semantic_relevance`。

如果你要使用 DeepSeek V4 Flash：

1. 在 `.env` 填 key：

```bash
DEEPSEEK_API_KEY=你的真实 DeepSeek API key
```

2. 在 `config.json` 开启：

```json
"language": {
  "llm_summary_enabled": true
},
"llm": {
  "enabled": true,
  "summary_enabled": true,
  "provider": "deepseek",
  "base_url": "https://api.deepseek.com",
  "model": "deepseek-v4-flash",
  "api_key_env": "DEEPSEEK_API_KEY",
  "max_items_per_run": 5,
  "min_score": 8.0,
  "max_input_chars": 1600,
  "max_output_tokens": 420,
  "temperature": 0.2,
  "thinking": "disabled",
  "daily_token_budget": 200000,
  "semantic_scoring_enabled": false,
  "max_semantic_scoring_tokens": 600
}
```

3. 运行：

```bash
python3 scripts/morning_intel.py scan --config config.json --with-llm
python3 scripts/morning_intel.py brief --config config.json --with-llm
```

成本控制点：

- `max_items_per_run`：每次最多总结几条。
- `min_score`：只有分数达到阈值才总结。
- `max_input_chars`：每条输入摘要截断长度。
- `max_output_tokens`：每条输出 token 上限。
- `daily_token_budget`：每天 LLM token 软上限，`0` 表示不限制。
- `semantic_scoring_enabled`：是否启用 LLM 批量语义评分。
- `max_semantic_scoring_tokens`：语义评分请求的输出 token 上限。
- `thinking: "disabled"`：DeepSeek V4 Flash 使用非 thinking 模式。

## 日常工作流

推荐 morning workflow：

```bash
python3 scripts/morning_intel.py daily --config config.json
```

`daily` 等价于先 `scan` 再 `brief`。如果想分步排查，可以分别运行：

```bash
python3 scripts/morning_intel.py scan --config config.json
python3 scripts/morning_intel.py brief --config config.json
```

打开当天 brief：

```text
knowledge/morning_intel/daily/YYYY-MM-DD.md
```

读完后，把值得沉淀的条目标记为 `saved`：

```bash
python3 scripts/morning_intel.py mark --id ITEM_ID --status saved --config config.json
```

不想再看到的条目标记为 `discarded`：

```bash
python3 scripts/morning_intel.py mark --id ITEM_ID --status discarded --config config.json
```

周末生成 weekly review：

```bash
python3 scripts/morning_intel.py weekly --config config.json
```

## CLI 命令

```bash
python3 scripts/morning_intel.py init-config
python3 scripts/morning_intel.py scan --config config.json
python3 scripts/morning_intel.py scan --config config.json --with-llm
python3 scripts/morning_intel.py daily --config config.json
python3 scripts/morning_intel.py brief --config config.json
python3 scripts/morning_intel.py brief --config config.json --with-llm
python3 scripts/morning_intel.py mark --id ITEM_ID --status saved --config config.json
python3 scripts/morning_intel.py weekly --config config.json
python3 scripts/morning_intel.py sample --config config.example.json
python3 scripts/morning_intel.py selftest
python3 test_llm.py --config config.json
```

命令说明：

- `init-config`：如果没有 `config.json`，从 `config.example.json` 复制一份。
- `scan`：抓取来源、去重、规则评分、可选语义评分和摘要，写入 scan JSON 和 SQLite。
- `daily`：执行 `scan + brief`，用于日常一步运行。
- `brief`：从最近一次 scan JSON 生成 daily markdown。
- `mark`：把条目标记为 `new` / `seen` / `saved` / `discarded`。
- `weekly`：从 saved 条目生成 weekly review。
- `sample`：不联网生成 mock scan 和 daily brief。
- `selftest`：离线自检，不需要网络。
- `test_llm.py`：单独测试 DeepSeek key、`/models` 和最小 chat 请求。

## 输出文件

每日 brief：

```text
knowledge/morning_intel/daily/YYYY-MM-DD.md
```

每周 review：

```text
knowledge/morning_intel/weekly/YYYY-WW.md
```

扫描 JSON：

```text
knowledge/morning_intel/scans/YYYY-MM-DD.json
```

本地状态库：

```text
knowledge/morning_intel/state.sqlite
```

## Daily Brief 长什么样

每条 Top Item 包含：

- `Lane`
- `Source`
- `Tier`
- `Link`
- `中文解读`
- `为什么重要`
- `Evidence`
- `和我工作的关系`
- `建议行动`
- `可信度说明`
- `Status`
- `原始摘要/原始描述`

如果启用 LLM，还会显示：

```text
LLM摘要：deepseek / deepseek-v4-flash，tokens=...
```

## 数据如何流动

```text
config.json
  -> fetch source
  -> parse Item
  -> normalize URL/title
  -> SQLite dedup
  -> deterministic scoring
  -> optional DeepSeek semantic scoring
  -> optional DeepSeek batch summary
  -> scans/YYYY-MM-DD.json
  -> daily/YYYY-MM-DD.md
  -> mark saved/discarded
  -> weekly/YYYY-WW.md
```

实现细节见 [documentation/design.md](documentation/design.md)。

## 配置总览

主要配置都在 `config.json`：

- `timezone`：决定 daily/weekly 的日期。
- `output_dir`：输出目录。
- `state_db`：SQLite 文件位置。
- `lookback_hours`：时效性评分窗口。
- `max_items_per_run`：每次 scan 最多保留多少条。
- `final_brief_items`：daily brief Top Items 数量。
- `arxiv_request_delay_seconds`：连续 arXiv 请求之间的等待秒数，用来降低 429 限流概率。
- `language`：中文输出和 LLM 摘要开关。
- `keywords`：各 lane 的阅读方向。
- `negative_keywords`：噪音词和标题党惩罚。
- `sources`：白名单信息源。
- `llm`：DeepSeek/OpenAI-compatible 摘要设置。
- `llm.daily_token_budget`：每日 LLM token 预算。
- `llm.semantic_scoring_enabled`：是否启用批量语义评分。

更完整的配置说明见 [documentation/configuration.md](documentation/configuration.md)。

## 评分逻辑

确定性公式：

```text
score =
  source_tier_weight
  + lane_priority
  + keyword_match_score
  + semantic_relevance
  + recency_score
  + work_relevance_bonus
  + phd_relevance_bonus
  + evidence_bonus
  - negative_keyword_penalty
  - duplicate_penalty
```

默认 lane priority：

- `work = 4`
- `papers = 4`
- `phd = 3`
- `market = 3`
- `classics = 2`

完整评分说明见 [references/scoring.md](references/scoring.md)。

## 可选 cron

工作日 09:30 America/Los_Angeles 运行扫描和 brief：

```cron
30 9 * * 1-5 cd /path/to/MyMorningWorkflow && python3 scripts/morning_intel.py scan --config config.json && python3 scripts/morning_intel.py brief --config config.json
```

如果机器系统时区不是 America/Los_Angeles，请在系统 cron 层面设置对应时区，或用你自己的调度器控制时区。

## 安全和隐私

- 本项目不依赖 OpenClaw。
- 不使用 GitHub API token。
- 默认不需要付费 API。
- DeepSeek 摘要是显式启用的可选增强。
- `.env` 已加入 `.gitignore`，不要提交真实 key。
- `config.json`、`knowledge/`、`state.sqlite` 和 scan/brief 产物默认不提交。
- 不安装依赖，不使用 `--break-system-packages`。
- 不执行远程内容。
- 不抓取未配置域名。
- static page 只提取 title 和 fingerprint。
- LLM prompt 只包含已抓取条目的元数据和摘要片段。

来源策略见 [references/source_policy.md](references/source_policy.md)。

## 排障入口

先运行：

```bash
python3 scripts/morning_intel.py selftest
```

常见问题：

- `python: command not found`：使用 `python3`。
- 没有 LLM 摘要：检查 `.env`、`config.json`、`--with-llm` 和 token 预算。
- scan 抓不到内容：检查 source `enabled`、URL、网络和 RSS/Atom 格式。
- brief 日期和本地日期不同：检查 `timezone`，默认示例是 `America/Los_Angeles`。
- 条目重复或被降分：查看 `duplicate_reason` 和 `state.sqlite`。

更多操作说明见 [documentation/operations.md](documentation/operations.md)。

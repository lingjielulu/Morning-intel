# 配置指南

本文档说明如何通过 `config.json` 控制阅读方向、信息源、评分、输出和 LLM 摘要。

推荐流程：

```bash
cp config.example.json config.json
cp .env.example .env
```

然后只改 `config.json` 和 `.env`。

## 顶层字段

```json
{
  "timezone": "America/Los_Angeles",
  "output_dir": "knowledge/morning_intel",
  "state_db": "knowledge/morning_intel/state.sqlite",
  "lookback_hours": 72,
  "max_items_per_run": 30,
  "final_brief_items": 8,
  "arxiv_request_delay_seconds": 3.0
}
```

说明：

- `timezone`：决定 daily 文件日期和 weekly 周次。
- `output_dir`：daily、weekly、scan JSON 的根目录。
- `state_db`：SQLite 状态库位置。
- `lookback_hours`：近期条目的加分窗口。
- `max_items_per_run`：一次 scan 最多保留多少条。
- `final_brief_items`：daily brief 中 Top Items 数量。
- `arxiv_request_delay_seconds`：连续 arXiv 请求之间的等待秒数；如果遇到 HTTP 429，可调大或临时关闭部分 arXiv 来源。

## 修改阅读方向

阅读方向主要改 `keywords`。

五个 lane：

- `papers`
- `classics`
- `market`
- `phd`
- `work`

例：更关注 coding/editing agent：

```json
"keywords": {
  "work": [
    "coding agent",
    "editing agent",
    "repo-level code editing",
    "validation report",
    "patch verification",
    "agent evaluation"
  ]
}
```

例：更关注 narrative generation / NPC memory：

```json
"keywords": {
  "work": [
    "story-engine",
    "AI Town",
    "NPC memory",
    "narrative generation",
    "game AI",
    "AI NPC"
  ],
  "papers": [
    "narrative generation",
    "interactive storytelling",
    "agent memory",
    "game AI",
    "AI NPC"
  ]
}
```

关键词会影响：

- 是否命中 `matched_keywords`。
- `keyword_match_score`。
- brief 的模板解释。
- DeepSeek prompt 中的聚焦上下文。

## 添加或修改信息源

所有信息源都在 `sources`。

通用字段：

```json
{
  "id": "unique-source-id",
  "name": "Human Readable Name",
  "type": "rss",
  "url": "https://example.com/feed.xml",
  "lane": "market",
  "tier": "T0",
  "enabled": true,
  "weight": 1.0
}
```

字段说明：

- `id`：稳定唯一 ID，改了会影响 dedup 和历史记录。
- `name`：输出到 brief 的来源名。
- `type`：`rss` / `arxiv` / `github_releases` / `static_page`。
- `url`：RSS、GitHub releases、static page 使用。
- `query`：arXiv 使用。
- `lane`：条目归属。
- `tier`：来源质量等级。
- `enabled`：是否启用。
- `weight`：来源乘数，通常 0.5-1.5。

## arXiv 来源

示例：

```json
{
  "id": "arxiv-coding-agents",
  "name": "arXiv Coding Agents Query",
  "type": "arxiv",
  "query": "all:\"coding agents\" OR all:\"software engineering agents\" OR all:\"automated program repair\"",
  "lane": "work",
  "tier": "T1",
  "enabled": true,
  "weight": 1.3
}
```

实现会生成：

```text
https://export.arxiv.org/api/query?...&sortBy=submittedDate&sortOrder=descending
```

## GitHub Releases 来源

示例：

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

GitHub public Atom feed 不需要 token。

## RSS / Atom 来源

示例：

```json
{
  "id": "coding-agent-product-blog",
  "name": "Coding Agent Product Blog",
  "type": "rss",
  "url": "https://example.com/blog/rss.xml",
  "lane": "market",
  "tier": "T0",
  "enabled": true,
  "weight": 1.0
}
```

只启用你信任的来源。

## Static Page 来源

示例：

```json
{
  "id": "lab-pi-page",
  "name": "Example Lab Prospective Students",
  "type": "static_page",
  "url": "https://example.edu/lab/prospective-students",
  "lane": "phd",
  "tier": "T0",
  "enabled": true,
  "weight": 1.0
}
```

static page 只提取：

- page title
- content fingerprint

不会总结整页 HTML，也不会执行脚本。

## 来源 tier

- `T0`：一手来源。官方 docs/blog、论文、GitHub repo、lab page。
- `T1`：高质量聚合。arXiv query、论文索引。
- `T2`：高质量解读或市场报告。
- `T3`：社交媒体、newsletter、公开讨论。

建议：

- 核心工作流尽量使用 `T0` / `T1`。
- `T3` 可以用于发现信号，但不要让它主导 brief。

## 负面关键词

`negative_keywords` 用于惩罚标题党和低质量 hype。

示例：

```json
"negative_keywords": [
  "shocking",
  "爆炸",
  "一夜之间",
  "颠覆",
  "吊打",
  "杀疯了",
  "遥遥领先",
  "震惊"
]
```

命中后会进入 `negative_keyword_penalty`。

## LLM 配置

`.env`：

```bash
DEEPSEEK_API_KEY=你的真实 DeepSeek API key
```

`config.json`：

```json
"language": {
  "output_language": "zh-CN",
  "keep_original_titles": true,
  "keep_original_project_names": true,
  "include_raw_abstract": true,
  "chinese_interpretation_mode": "template",
  "llm_summary_enabled": true
},
"llm": {
  "enabled": true,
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
  "timeout_seconds": 25,
  "search_assist_enabled": false,
  "summary_enabled": true,
  "daily_token_budget": 200000,
  "semantic_scoring_enabled": false,
  "max_semantic_scoring_tokens": 600
}
```

建议初始值：

- `model`: `deepseek-v4-flash`
- `max_items_per_run`: `3` 到 `5`
- `min_score`: `8.0` 或更高
- `max_output_tokens`: `300` 到 `500`
- `thinking`: `disabled`
- `daily_token_budget`: 先用 `200000` 或更低；`0` 表示不限制
- `semantic_scoring_enabled`: 先保持 `false`，需要更强重排时再打开

LLM 字段说明：

- `summary_enabled`：批量生成中文解读、为什么重要、和我工作的关系、建议行动、可信度说明。
- `semantic_scoring_enabled`：批量计算语义相关性，加到 `semantic_relevance` 分数项。
- `max_semantic_scoring_tokens`：语义评分请求的输出 token 上限。
- `daily_token_budget`：按本地日期记录在 SQLite 的每日 token 预算。

## 输出语言

当前目标是简体中文输出：

- headings
- 中文解读
- 为什么重要
- 和我工作的关系
- 建议行动
- 可信度说明
- CLI status message

保持原文：

- paper title
- author name
- venue name
- project name
- source name
- URL

## 配置修改后如何验证

离线验证：

```bash
python3 scripts/morning_intel.py selftest
python3 scripts/morning_intel.py sample --config config.example.json
```

真实扫描：

```bash
python3 scripts/morning_intel.py scan --config config.json
python3 scripts/morning_intel.py brief --config config.json
```

检查：

- `knowledge/morning_intel/scans/YYYY-MM-DD.json`
- `knowledge/morning_intel/daily/YYYY-MM-DD.md`
- stderr 中的 structured warnings

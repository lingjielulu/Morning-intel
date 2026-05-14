# 设计与实现说明

本文档解释 `morning-intel` 的代码结构、数据模型、数据流和安全边界。读完后应能定位“我要改哪里”。

## 设计目标

- 本地优先：输出和状态都在本地文件系统。
- 标准库优先：MVP 不依赖第三方包。
- 可复查：每个条目保留来源、评分组件、原始摘要片段和状态。
- 可扩展：新增来源类型、评分规则、输出模板时尽量局部修改。
- 可控 LLM：LLM 只做已抓取条目的语义评分和解释增强，不负责任意搜索。

## 主文件

主实现：

```text
scripts/morning_intel.py
```

它包含：

- dataclass 数据模型。
- config / `.env` 加载。
- RSS/Atom、arXiv、GitHub releases、static page fetcher。
- SQLite 初始化、去重、状态记录。
- 确定性评分。
- 可选 DeepSeek V4 Flash 批量语义评分和批量摘要。
- daily / weekly markdown 渲染。
- argparse CLI。
- 离线 selftest。

## 数据模型

### Source

配置中的信息源会转成 `Source`：

- `id`
- `name`
- `type`
- `url` 或 `query`
- `lane`
- `tier`
- `enabled`
- `weight`

新增来源字段时，通常需要改：

- `source_from_dict`
- `Source` dataclass
- `config.example.json`
- `documentation/configuration.md`

### Config

`Config` 是运行时配置：

- 路径：`output_dir`、`state_db`
- 限额：`lookback_hours`、`max_items_per_run`、`final_brief_items`
- 分类：`lanes`、`keywords`、`negative_keywords`
- 来源：`sources`
- 输出：`language`
- LLM：`llm`

### Item

每个抓取结果会转成 `Item`：

- `id`
- `source_id`
- `source_name`
- `source_tier`
- `lane`
- `title`
- `url`
- `authors`
- `published_at`
- `fetched_at`
- `summary_raw`
- `tags`
- `matched_keywords`
- `score_components`
- `final_score`
- `status`
- `normalized_url`
- `title_hash`
- `duplicate_reason`
- `llm_summary`

`Item` 会写入 scan JSON，也会写入 SQLite。

## 数据流

```text
load_config
  -> load_dotenv
  -> connect_state/init_db
  -> fetch_source
  -> parse_feed / parse_static_page
  -> make_item
  -> duplicate_reason
  -> score_item
  -> optional batch_semantic_score
  -> optional enrich_items_with_llm
  -> upsert_item
  -> write scan JSON
  -> render_daily_markdown
```

## Fetchers

入口函数：

```text
fetch_source(source, config)
```

按 `source.type` 分派：

- `rss`：调用 `parse_feed`。
- `github_releases`：同样调用 `parse_feed`，因为 GitHub releases.atom 是 Atom feed。
- `arxiv`：先用 `arxiv_url` 生成 `export.arxiv.org/api/query` URL，再调用 `parse_feed`。
- `static_page`：调用 `parse_static_page`，只提取 `<title>` 和内容 fingerprint。

安全边界：

- 所有来源必须来自 `config.json`。
- `ensure_configured_fetch` 会检查域名。
- 使用 GET。
- 禁止自动跳转，避免被白名单 URL 重定向到未配置域名。
- 不执行 HTML、JS、shell 或远程内容。

arXiv 来源会按 `arxiv_request_delay_seconds` 在连续请求之间等待，降低 HTTP 429 限流概率。

## SQLite 状态

数据库：

```text
knowledge/morning_intel/state.sqlite
```

表：

- `items`：条目本体、评分、状态、LLM 摘要。
- `decisions`：用户手动 mark 的状态。
- `scans`：每日 scan JSON 路径和数量。
- `llm_summaries`：LLM 摘要缓存，避免重复花 token。
- `token_usage`：按日期记录 LLM token 使用量，用于每日预算。

去重逻辑：

- `normalized_url`
- `title_hash`
- 同 source 下标题 token overlap fallback

状态：

- `new`
- `seen`
- `saved`
- `discarded`

## 评分

入口：

```text
score_item(item, config, duplicate)
```

评分由确定性组件组成：

- source tier
- lane priority
- keyword match
- optional semantic relevance
- recency
- work relevance bonus
- PhD relevance bonus
- evidence bonus
- negative keyword penalty
- duplicate penalty

规则评分先给出基础分。若 `llm.semantic_scoring_enabled=true`，`batch_semantic_score` 会批量请求 DeepSeek 对候选条目做 1-5 相关性评分，并把结果折算进 `semantic_relevance`，再重算 `final_score`。

LLM 摘要不会改变分数，只改变 markdown 中的解释字段。

## LLM 语义评分

入口：

```text
batch_semantic_score(config, items, conn)
```

使用条件：

- `llm.semantic_scoring_enabled=true`。
- `.env` 或环境变量中存在 `DEEPSEEK_API_KEY`。
- 当天未超过 `llm.daily_token_budget`，或预算为 `0`。

它会把当前 `keywords` 和 `WORK_HINTS` 组成兴趣画像，对本轮候选条目批量打 1-5 分。结果只作为 `semantic_relevance` 加分，不替代规则评分。

## LLM 摘要

入口：

```text
enrich_items_with_llm(config, items, conn, force)
```

使用条件：

- `--with-llm`，或 config 中 `llm.enabled=true` 且 `summary_enabled=true`。
- `.env` 或环境变量中存在 `DEEPSEEK_API_KEY`。
- 条目不是 `discarded`。
- 条目不是 duplicate。
- 条目分数达到 `llm.min_score`。

成本控制：

- `llm.max_items_per_run`
- `llm.min_score`
- `llm.max_input_chars`
- `llm.max_output_tokens`
- `llm.daily_token_budget`
- `llm.thinking = "disabled"`

输出字段：

- `中文解读`
- `为什么重要`
- `和我工作的关系`
- `建议行动`
- `可信度说明`

注意：prompt 只包含条目元数据和摘要片段。除非 full text 被明确提供，否则摘要不能声称读过全文。

## Markdown 渲染

Daily brief：

```text
render_daily_markdown
markdown_item
zh_interpretation
why_matters
relation_to_work
suggested_action
confidence_note
evidence_text
```

如果 `item.llm_summary` 中存在对应字段，优先使用 LLM 输出；否则使用模板函数。

Weekly review：

```text
render_weekly_markdown
weekly
saved_items_for_week
```

Weekly 只读取 `saved` 条目。

## CLI

入口：

```text
main
build_parser
```

命令：

- `init-config`
- `scan`
- `daily`
- `brief`
- `mark`
- `weekly`
- `sample`
- `selftest`
- `selftest`

## 新增功能时改哪里

新增来源类型：

- `Source` dataclass 如需新字段则更新。
- `fetch_source` 增加分支。
- 新增 parser 函数。
- 更新 `config.example.json` 和文档。
- 加 selftest sample。

修改评分：

- 改 `score_item`。
- 更新 `references/scoring.md`。
- 更新 selftest 中评分断言。

修改 daily brief 内容：

- 改 `render_daily_markdown` 或 `markdown_item`。
- 更新 `references/morning_brief_template.md`。
- 跑 `sample` 检查 markdown。

修改 DeepSeek prompt：

- 改 `build_batch_semantic_scoring_payload`、`build_batch_summary_payload` 或保留兼容用的 `llm_payload`。
- 注意 prompt hash 版本，避免旧 cache 误用。
- 跑 `selftest` 确认默认路径不受影响。

## 测试

离线自检：

```bash
python3 scripts/morning_intel.py selftest
```

自检覆盖：

- scoring
- title normalization
- URL normalization
- URL deduplication
- RSS sample parsing
- markdown rendering
- config loading
- SQLite initialization

生成样例：

```bash
python3 scripts/morning_intel.py sample --config config.example.json
```

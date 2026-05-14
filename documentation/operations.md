# 操作手册

本文档覆盖日常运行、标记、周报、LLM 启用、排障和维护。

## 第一次使用

```bash
cd /home/lulingjie/MyMorningWorkflow
cp config.example.json config.json
cp .env.example .env
python3 scripts/morning_intel.py init-config
python3 scripts/morning_intel.py selftest
```

然后编辑：

- `config.json`：阅读方向、来源、LLM 设置。
- `.env`：DeepSeek API key。

## 每日流程

扫描：

```bash
python3 scripts/morning_intel.py scan --config config.json
```

生成 brief：

```bash
python3 scripts/morning_intel.py brief --config config.json
```

日常也可以一步运行：

```bash
python3 scripts/morning_intel.py daily --config config.json
```

打开：

```text
knowledge/morning_intel/daily/YYYY-MM-DD.md
```

## 使用 DeepSeek V4 Flash

`.env`：

```bash
DEEPSEEK_API_KEY=你的真实 DeepSeek API key
```

`config.json`：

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

运行：

```bash
python3 scripts/morning_intel.py scan --config config.json --with-llm
python3 scripts/morning_intel.py brief --config config.json --with-llm
```

如果 config 已经开启 LLM，不加 `--with-llm` 也会启用。

如果只想使用语义评分，不想生成摘要：

```json
"llm": {
  "enabled": true,
  "summary_enabled": false,
  "semantic_scoring_enabled": true
}
```

## 标记条目

保存：

```bash
python3 scripts/morning_intel.py mark --id ITEM_ID --status saved --config config.json
```

已读：

```bash
python3 scripts/morning_intel.py mark --id ITEM_ID --status seen --config config.json
```

丢弃：

```bash
python3 scripts/morning_intel.py mark --id ITEM_ID --status discarded --config config.json
```

状态写入：

- `items.status`
- `decisions`

## 每周 review

```bash
python3 scripts/morning_intel.py weekly --config config.json
```

输出：

```text
knowledge/morning_intel/weekly/YYYY-WW.md
```

Weekly 只聚合 `saved` 条目。

## 生成 mock 样例

不联网：

```bash
python3 scripts/morning_intel.py sample --config config.example.json
```

会生成：

- scan JSON
- daily markdown

适合检查 markdown 模板。

## 自检

```bash
python3 scripts/morning_intel.py selftest
```

覆盖：

- scoring
- title normalization
- URL normalization
- URL deduplication
- RSS sample parsing
- markdown rendering
- config loading
- SQLite initialization

## Cron

工作日 09:30 America/Los_Angeles：

```cron
30 9 * * 1-5 cd /path/to/MyMorningWorkflow && python3 scripts/morning_intel.py scan --config config.json && python3 scripts/morning_intel.py brief --config config.json
```

如果要启用 LLM：

```cron
30 9 * * 1-5 cd /path/to/MyMorningWorkflow && python3 scripts/morning_intel.py scan --config config.json --with-llm && python3 scripts/morning_intel.py brief --config config.json --with-llm
```

确保 cron 能读到 `.env`，因为 CLI 会从项目根目录自动加载。

## 常见问题

### python: command not found

使用：

```bash
python3 scripts/morning_intel.py selftest
```

要求 Python 3.12+。

### scan 没有抓到内容

检查：

- source 是否 `enabled: true`。
- URL 是否是 RSS/Atom 或 GitHub releases.atom。
- arXiv `query` 是否有效。
- 网络是否可用。
- stderr 中是否有 `fetch_failed` warning。
- 如果 arXiv 返回 HTTP 429，说明被临时限流；等待一段时间后重试，或把 `arxiv_request_delay_seconds` 调大，或临时关闭部分 arXiv sources。
- 如果 GitHub 返回 redirect blocked，更新对应 source URL 到重定向后的最终仓库地址，避免自动跟随未配置域名。

### LLM 没有摘要

检查：

- `.env` 是否存在。
- `.env` 是否包含 `DEEPSEEK_API_KEY=...`。
- `config.json` 是否开启 `llm.enabled` 和 `summary_enabled`。
- 是否超过 `llm.daily_token_budget`。
- 条目分数是否达到 `llm.min_score`。
- 条目是否 duplicate 或 discarded。
- stderr 是否有 `llm_disabled` 或 `llm_summary_failed`。

单独测试 DeepSeek key 和 endpoint：

```bash
python3 test_llm.py --config config.json
```

如果 `/models` 返回 401，优先判断为 key/账号认证问题，而不是 scan 或 markdown 代码问题。

### 日期不是今天

检查 `config.json`：

```json
"timezone": "America/Los_Angeles"
```

如果你在 Asia/Shanghai，但配置是 America/Los_Angeles，上午运行时 daily 文件可能仍是美国前一天日期。

### 条目重复

去重依据：

- normalized URL
- title hash
- 同 source 下标题相似度

重复条目会有 `duplicate_reason`，并被扣分。

### 不想再看到某条

标记：

```bash
python3 scripts/morning_intel.py mark --id ITEM_ID --status discarded --config config.json
```

## 维护建议

每周：

- 看 weekly review。
- 删除低价值来源或降权。
- 把 saved 条目转成 paper / competitor / lab / work idea cards。

每月：

- 检查 `keywords` 是否仍匹配当前工作。
- 检查 PhD lab source 是否过期。
- 检查市场来源是否太 noisy。
- 调整 `final_brief_items` 和 `llm.max_items_per_run`。

## 数据备份

建议备份：

```text
config.json
knowledge/morning_intel/daily/
knowledge/morning_intel/weekly/
knowledge/morning_intel/state.sqlite
```

不要提交真实 `.env`、`config.json`、`knowledge/` 或 `state.sqlite` 到公共仓库。

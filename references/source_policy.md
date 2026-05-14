# Source Policy

This project is local-first and whitelist-only.

## Allowed

- Safe HTTP GET requests to URLs configured in `config.json`.
- arXiv Atom API requests generated from configured arXiv source entries.
- GitHub public Atom feeds configured by URL.
- Static pages configured by URL, with title and fingerprint extraction only.
- Optional POST requests to a configured DeepSeek / OpenAI-compatible chat endpoint for bounded summaries of already fetched items.

## Not Allowed

- Executing remote content.
- Following scripts from fetched HTML.
- Fetching unconfigured domains.
- Hardcoding secrets or API keys.
- Writing API keys to config, SQLite, scan JSON, markdown, logs, or prompts.
- Installing dependencies automatically.
- Running remote code or shell snippets from fetched pages.

## Inspectability

Every fetched item should store enough metadata to explain why it appeared:

- source id and source name
- lane
- tier
- matched keywords
- score components
- status
- raw summary or raw description if present

Markdown output should clearly distinguish deterministic template interpretation from raw English abstract or description text.

Optional LLM summary output should be treated as interpretation of supplied metadata and snippets, not as verified full-paper analysis.

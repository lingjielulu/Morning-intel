# AGENTS.md

This is a standalone, local-first Python 3.12+ command-line project for weekday Morning Intelligence reviews.

## Goal

Help run a focused 09:30-10:10 information workflow across:

- papers
- classics
- market / competitors
- PhD labs
- current work

The tool should reduce random browsing, prioritize high-quality sources, and persist useful findings into inspectable markdown notes.

## Safety Rules

- Prefer deterministic Python logic over LLM-only summarization.
- Use the Python standard library for the MVP.
- Do not depend on OpenClaw.
- Do not execute remote content.
- Do not fetch from unconfigured domains.
- Only perform safe HTTP GET requests to URLs or arXiv queries configured by the user.
- Do not store secrets in config, state, scan JSON, or markdown outputs.
- Do not require paid APIs.
- Do not install packages automatically.
- Do not use `--break-system-packages`.
- Optional DeepSeek / OpenAI-compatible summaries are allowed only when explicitly enabled and the API key is read from an environment variable.

## Output Conventions

Daily briefs go to:

`knowledge/morning_intel/daily/YYYY-MM-DD.md`

Weekly reviews go to:

`knowledge/morning_intel/weekly/YYYY-WW.md`

User-facing headings, explanations, scoring notes, and suggested actions should be Simplified Chinese. Preserve original paper titles, author names, project names, source names, and URLs.

If LLM summaries are enabled, keep prompts small and bounded to high-scoring items. Do not claim the model read full papers unless full text was actually provided.

Each selected item should include:

- lane
- source
- tier
- score
- evidence
- relation to my work
- suggested action
- status

## Testing

Run the offline selftest before handing off meaningful changes:

`python scripts/morning_intel.py selftest`

Selftest must not require network access.

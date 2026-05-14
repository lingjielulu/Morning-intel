# Scoring Reference

The default path uses deterministic scoring only. It does not call an LLM and does not claim to deeply summarize papers.

Optional LLM semantic scoring and summaries may be enabled after rule scoring. Semantic scoring adds a bounded `semantic_relevance` score component; summaries replace template explanation fields in markdown for selected high-scoring items.

Formula:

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

Default tier weights:

- T0 = 4.0: primary sources such as official docs, official blogs, papers, GitHub repos, lab pages.
- T1 = 3.0: high-quality aggregators such as arXiv feeds and paper indexes.
- T2 = 2.0: high-quality interpretation or market reports.
- T3 = 0.5: social media, newsletters, public discussion.

Default lane priority:

- work = 4
- papers = 4
- phd = 3
- market = 3
- classics = 2

Evidence bonuses:

- URL contains official docs/blog/release/arxiv/openreview/github: +1
- item has authors or paper id: +1
- item has code/repo/benchmark keywords: +1

Noise penalty:

Items containing hype words such as `shocking`, `爆炸`, `一夜之间`, `颠覆`, `吊打`, `杀疯了`, `遥遥领先`, or `震惊` receive a penalty.

Duplicate penalty:

Items already present in SQLite state by normalized URL or title hash are penalized and normally omitted from the daily brief.

Optional semantic relevance:

If `llm.semantic_scoring_enabled` is true, DeepSeek can batch-score candidates from 1-5 against the configured interest profile. The result is converted into `semantic_relevance` and added to the score. This is optional and bounded by the configured token budget.

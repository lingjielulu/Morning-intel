#!/usr/bin/env python3
"""Local-first Morning Intelligence CLI."""

from __future__ import annotations

import argparse
import copy
import dataclasses
import datetime as dt
import email.utils
import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import sys
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


VERSION = "0.1.0"

TIER_WEIGHTS: dict[str, float] = {"T0": 4.0, "T1": 3.0, "T2": 2.0, "T3": 0.5}
LANE_PRIORITY: dict[str, float] = {
    "work": 4.0,
    "papers": 4.0,
    "phd": 3.0,
    "market": 3.0,
    "classics": 2.0,
}
HYPE_WORDS = ["shocking", "爆炸", "一夜之间", "颠覆", "吊打", "杀疯了", "遥遥领先", "震惊"]
CODE_EVIDENCE_WORDS = ["code", "repo", "repository", "github", "benchmark", "dataset", "eval", "evaluation"]
OFFICIAL_URL_HINTS = ["official", "docs", "doc", "blog", "release", "arxiv", "openreview", "github"]
WORK_HINTS = [
    "coding agent",
    "editing agent",
    "repo-level",
    "validation report",
    "schema editing",
    "structured json",
    "patch verification",
    "agent evaluation",
    "story-engine",
    "ai town",
    "npc memory",
    "narrative generation",
]
PHD_HINTS = ["phd", "application", "admission", "opening", "prospective", "lab", "pi", "assistantship"]


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    type: str
    lane: str
    tier: str
    enabled: bool
    weight: float = 1.0
    url: str | None = None
    query: str | None = None
    max_results: int | None = None


@dataclass
class Config:
    path: Path
    root: Path
    timezone: str
    output_dir: Path
    state_db: Path
    lookback_hours: int
    max_items_per_run: int
    final_brief_items: int
    arxiv_request_delay_seconds: float
    lanes: list[str]
    keywords: dict[str, list[str]]
    negative_keywords: list[str]
    sources: list[Source]
    language: dict[str, Any]
    llm: dict[str, Any]


@dataclass
class Item:
    id: str
    source_id: str
    source_name: str
    source_tier: str
    lane: str
    title: str
    url: str
    authors: list[str] = field(default_factory=list)
    published_at: str | None = None
    fetched_at: str = ""
    summary_raw: str | None = None
    tags: list[str] = field(default_factory=list)
    matched_keywords: list[str] = field(default_factory=list)
    score_components: dict[str, float] = field(default_factory=dict)
    final_score: float = 0.0
    status: str = "new"
    normalized_url: str = ""
    title_hash: str = ""
    duplicate_reason: str | None = None
    llm_summary: dict[str, Any] = field(default_factory=dict)


def warn(code: str, message: str, **fields: Any) -> None:
    payload = {"level": "warning", "code": code, "message": message, **fields}
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True), file=sys.stderr)


def info(message: str, **fields: Any) -> None:
    payload = {"level": "info", "message": message, **fields}
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso_now() -> str:
    return utc_now().isoformat()


def parse_datetime(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    text = value.strip()
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = dt.datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except ValueError:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except (TypeError, ValueError, IndexError, AttributeError):
        return None


def parse_local_date(config: Config, date_text: str | None = None) -> dt.date:
    if date_text:
        return dt.date.fromisoformat(date_text)
    return dt.datetime.now(ZoneInfo(config.timezone)).date()


def week_key(day: dt.date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-{week:02d}"


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    text = re.sub(r"<[^>]+>", " ", value)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalize_title(title: str) -> str:
    cleaned = clean_text(title).lower()
    cleaned = re.sub(r"[^\w\s\u4e00-\u9fff-]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def title_hash(title: str) -> str:
    normalized = normalize_title(title)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def normalize_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url.strip())
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc.endswith(":80") and scheme == "http":
        netloc = netloc[:-3]
    if netloc.endswith(":443") and scheme == "https":
        netloc = netloc[:-4]
    path = urllib.parse.quote(urllib.parse.unquote(parsed.path or "/"), safe="/:@")
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    filtered = [(k, v) for k, v in query_pairs if not k.lower().startswith("utm_") and k.lower() not in {"ref", "fbclid", "gclid"}]
    query = urllib.parse.urlencode(sorted(filtered), doseq=True)
    return urllib.parse.urlunsplit((scheme, netloc, path.rstrip("/") or "/", query, ""))


def item_id(source_id: str, url: str, title: str) -> str:
    base = f"{source_id}|{normalize_url(url)}|{normalize_title(title)}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            warn("dotenv_ignored_line", ".env 行格式无效，已忽略", path=str(path), line=line_number)
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            warn("dotenv_ignored_key", ".env key 格式无效，已忽略", path=str(path), line=line_number)
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ[key] = value


def source_from_dict(raw: dict[str, Any]) -> Source:
    return Source(
        id=str(raw["id"]),
        name=str(raw["name"]),
        type=str(raw["type"]),
        lane=str(raw["lane"]),
        tier=str(raw["tier"]),
        enabled=bool(raw.get("enabled", True)),
        weight=float(raw.get("weight", 1.0)),
        url=raw.get("url"),
        query=raw.get("query"),
        max_results=int(raw["max_results"]) if raw.get("max_results") is not None else None,
    )


def load_config(path: Path) -> Config:
    resolved = path.resolve()
    load_dotenv(resolved.parent / ".env")
    raw = load_json(resolved)
    root = resolved.parent
    output_dir = root / raw.get("output_dir", "knowledge/morning_intel")
    state_db = root / raw.get("state_db", "knowledge/morning_intel/state.sqlite")
    negative = list(raw.get("negative_keywords", [])) + [word for word in HYPE_WORDS if word not in raw.get("negative_keywords", [])]
    sources = [source_from_dict(source) for source in raw.get("sources", [])]
    config = Config(
        path=resolved,
        root=root,
        timezone=str(raw.get("timezone", "America/Los_Angeles")),
        output_dir=output_dir,
        state_db=state_db,
        lookback_hours=int(raw.get("lookback_hours", 72)),
        max_items_per_run=int(raw.get("max_items_per_run", 30)),
        final_brief_items=int(raw.get("final_brief_items", 8)),
        arxiv_request_delay_seconds=float(raw.get("arxiv_request_delay_seconds", 3.0)),
        lanes=list(raw.get("lanes", [])),
        keywords={str(k): list(v) for k, v in raw.get("keywords", {}).items()},
        negative_keywords=negative,
        sources=sources,
        language=dict(raw.get("language", {})),
        llm=dict(raw.get("llm", {})),
    )
    ZoneInfo(config.timezone)
    return config


def ensure_dirs(config: Config) -> None:
    for child in ["daily", "weekly", "scans"]:
        (config.output_dir / child).mkdir(parents=True, exist_ok=True)
    config.state_db.parent.mkdir(parents=True, exist_ok=True)


def connect_state(config: Config) -> sqlite3.Connection:
    ensure_dirs(config)
    conn = sqlite3.connect(config.state_db)
    conn.row_factory = sqlite3.Row
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS items (
          id TEXT PRIMARY KEY,
          source_id TEXT NOT NULL,
          source_name TEXT NOT NULL,
          source_tier TEXT NOT NULL,
          lane TEXT NOT NULL,
          title TEXT NOT NULL,
          url TEXT NOT NULL,
          normalized_url TEXT NOT NULL,
          title_hash TEXT NOT NULL,
          authors_json TEXT NOT NULL,
          published_at TEXT,
          fetched_at TEXT NOT NULL,
          summary_raw TEXT,
          tags_json TEXT NOT NULL,
          matched_keywords_json TEXT NOT NULL,
          score_components_json TEXT NOT NULL,
          final_score REAL NOT NULL,
          status TEXT NOT NULL,
          duplicate_reason TEXT,
          llm_summary_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_items_normalized_url ON items(normalized_url);
        CREATE INDEX IF NOT EXISTS idx_items_title_hash ON items(title_hash);
        CREATE TABLE IF NOT EXISTS decisions (
          item_id TEXT PRIMARY KEY,
          status TEXT NOT NULL,
          decided_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS scans (
          scan_date TEXT PRIMARY KEY,
          path TEXT NOT NULL,
          created_at TEXT NOT NULL,
          item_count INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS llm_summaries (
          item_id TEXT NOT NULL,
          prompt_hash TEXT NOT NULL,
          provider TEXT NOT NULL,
          model TEXT NOT NULL,
          summary_json TEXT NOT NULL,
          created_at TEXT NOT NULL,
          PRIMARY KEY (item_id, prompt_hash)
        );
        CREATE TABLE IF NOT EXISTS token_usage (
          date TEXT NOT NULL,
          tokens INTEGER NOT NULL,
          provider TEXT NOT NULL,
          purpose TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_token_usage_date ON token_usage(date);
        """
    )
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(items)").fetchall()}
    if "llm_summary_json" not in columns:
        conn.execute("ALTER TABLE items ADD COLUMN llm_summary_json TEXT NOT NULL DEFAULT '{}'")
    conn.commit()


def db_status(conn: sqlite3.Connection, item: Item) -> str | None:
    row = conn.execute("SELECT status FROM decisions WHERE item_id = ?", (item.id,)).fetchone()
    return str(row["status"]) if row else None


def duplicate_reason(conn: sqlite3.Connection, item: Item) -> str | None:
    row = conn.execute("SELECT id FROM items WHERE normalized_url = ? AND id != ?", (item.normalized_url, item.id)).fetchone()
    if row:
        return "normalized_url"
    row = conn.execute("SELECT id FROM items WHERE title_hash = ? AND id != ?", (item.title_hash, item.id)).fetchone()
    if row:
        return "title_hash"
    tokens = set(normalize_title(item.title).split())
    if len(tokens) < 4:
        return None
    rows = conn.execute("SELECT title FROM items WHERE source_id = ? LIMIT 100", (item.source_id,)).fetchall()
    for row in rows:
        other_tokens = set(normalize_title(str(row["title"])).split())
        if not other_tokens:
            continue
        overlap = len(tokens & other_tokens) / max(len(tokens), len(other_tokens))
        if overlap >= 0.86:
            return "source_title_similarity"
    return None


def upsert_item(conn: sqlite3.Connection, item: Item) -> None:
    conn.execute(
        """
        INSERT INTO items (
          id, source_id, source_name, source_tier, lane, title, url, normalized_url,
          title_hash, authors_json, published_at, fetched_at, summary_raw, tags_json,
          matched_keywords_json, score_components_json, final_score, status, duplicate_reason,
          llm_summary_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          fetched_at = excluded.fetched_at,
          matched_keywords_json = excluded.matched_keywords_json,
          score_components_json = excluded.score_components_json,
          final_score = excluded.final_score,
          duplicate_reason = excluded.duplicate_reason,
          llm_summary_json = excluded.llm_summary_json
        """,
        (
            item.id,
            item.source_id,
            item.source_name,
            item.source_tier,
            item.lane,
            item.title,
            item.url,
            item.normalized_url,
            item.title_hash,
            json.dumps(item.authors, ensure_ascii=False),
            item.published_at,
            item.fetched_at,
            item.summary_raw,
            json.dumps(item.tags, ensure_ascii=False),
            json.dumps(item.matched_keywords, ensure_ascii=False),
            json.dumps(item.score_components, ensure_ascii=False, sort_keys=True),
            item.final_score,
            item.status,
            item.duplicate_reason,
            json.dumps(item.llm_summary, ensure_ascii=False, sort_keys=True),
        ),
    )
    conn.commit()


def mark_item(conn: sqlite3.Connection, item_id_value: str, status: str) -> None:
    now = iso_now()
    conn.execute(
        "INSERT INTO decisions (item_id, status, decided_at) VALUES (?, ?, ?) ON CONFLICT(item_id) DO UPDATE SET status = excluded.status, decided_at = excluded.decided_at",
        (item_id_value, status, now),
    )
    conn.execute("UPDATE items SET status = ? WHERE id = ?", (status, item_id_value))
    conn.commit()


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(req.full_url, code, f"redirect blocked to {newurl}", headers, fp)


def safe_urlopen(req: urllib.request.Request, timeout: int) -> Any:
    opener = urllib.request.build_opener(NoRedirectHandler)
    return opener.open(req, timeout=timeout)


def request_url(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"morning-intel/{VERSION} (+local-first; safe-get-only)",
            "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml, text/html;q=0.8, */*;q=0.5",
        },
        method="GET",
    )
    with safe_urlopen(req, timeout=timeout) as response:
        return response.read(1_500_000)


def arxiv_url(query: str, max_results: int) -> str:
    params = {
        "search_query": query,
        "start": "0",
        "max_results": str(max_results),
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    }
    return "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)


def ensure_configured_fetch(source: Source, actual_url: str) -> None:
    if source.type == "arxiv":
        parsed = urllib.parse.urlsplit(actual_url)
        if parsed.netloc != "export.arxiv.org":
            raise ValueError(f"arXiv source generated unexpected host: {parsed.netloc}")
        return
    if not source.url:
        raise ValueError(f"source {source.id} has no url")
    configured = urllib.parse.urlsplit(source.url)
    actual = urllib.parse.urlsplit(actual_url)
    if actual.scheme not in {"http", "https"}:
        raise ValueError(f"unsupported scheme for {actual_url}")
    if configured.netloc.lower() != actual.netloc.lower():
        raise ValueError(f"unconfigured domain for {source.id}: {actual.netloc}")


def make_item(
    source: Source,
    title: str,
    url: str,
    fetched_at: str,
    authors: list[str] | None = None,
    published_at: str | None = None,
    summary_raw: str | None = None,
    tags: list[str] | None = None,
) -> Item:
    normalized = normalize_url(url)
    title_digest = title_hash(title)
    return Item(
        id=item_id(source.id, url, title),
        source_id=source.id,
        source_name=source.name,
        source_tier=source.tier,
        lane=source.lane,
        title=clean_text(title) or "(untitled)",
        url=url,
        authors=authors or [],
        published_at=published_at,
        fetched_at=fetched_at,
        summary_raw=clean_text(summary_raw) if summary_raw else None,
        tags=tags or [],
        normalized_url=normalized,
        title_hash=title_digest,
    )


def text_of(element: ET.Element, path: str, namespaces: dict[str, str]) -> str:
    found = element.find(path, namespaces)
    return clean_text(found.text if found is not None else "")


def parse_feed(data: bytes, source: Source, fetched_at: str) -> list[Item]:
    root = ET.fromstring(data)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    items: list[Item] = []
    if root.tag.endswith("rss") or root.find("channel") is not None:
        channel = root.find("channel")
        if channel is None:
            return []
        for entry in channel.findall("item"):
            title = text_of(entry, "title", {})
            link = text_of(entry, "link", {})
            guid = text_of(entry, "guid", {})
            url = link or guid
            if not title or not url:
                continue
            published = text_of(entry, "pubDate", {}) or None
            summary = text_of(entry, "description", {}) or None
            items.append(make_item(source, title, url, fetched_at, published_at=published, summary_raw=summary))
        return items

    entries = root.findall("atom:entry", ns)
    if not entries and root.tag.endswith("entry"):
        entries = [root]
    for entry in entries:
        title = text_of(entry, "atom:title", ns)
        url = ""
        for link in entry.findall("atom:link", ns):
            rel = link.attrib.get("rel", "alternate")
            href = link.attrib.get("href", "")
            if href and rel == "alternate":
                url = href
                break
            if href and not url:
                url = href
        if not title or not url:
            continue
        published = text_of(entry, "atom:published", ns) or text_of(entry, "atom:updated", ns) or None
        summary = text_of(entry, "atom:summary", ns) or text_of(entry, "atom:content", ns) or None
        authors = [text_of(author, "atom:name", ns) for author in entry.findall("atom:author", ns)]
        authors = [author for author in authors if author]
        tags = [category.attrib.get("term", "") for category in entry.findall("atom:category", ns)]
        tags = [tag for tag in tags if tag]
        items.append(make_item(source, title, url, fetched_at, authors=authors, published_at=published, summary_raw=summary, tags=tags))
    return items


def parse_static_page(data: bytes, source: Source, fetched_at: str) -> list[Item]:
    text = data.decode("utf-8", errors="replace")
    title_match = re.search(r"<title[^>]*>(.*?)</title>", text, flags=re.IGNORECASE | re.DOTALL)
    title = clean_text(title_match.group(1)) if title_match else source.name
    fingerprint = hashlib.sha256(clean_text(text[:50_000]).encode("utf-8")).hexdigest()[:16]
    summary = f"static_page_fingerprint:{fingerprint}"
    return [make_item(source, title, source.url or "", fetched_at, summary_raw=summary, tags=["static_page", fingerprint])]


def fetch_source(source: Source, config: Config) -> list[Item]:
    if not source.enabled:
        return []
    fetched_at = iso_now()
    try:
        if source.type == "arxiv":
            if not source.query:
                warn("missing_query", "arXiv source missing query", source_id=source.id)
                return []
            url = arxiv_url(source.query, source.max_results or config.max_items_per_run)
            ensure_configured_fetch(source, url)
            return parse_feed(request_url(url), source, fetched_at)
        if source.type in {"rss", "github_releases"}:
            if not source.url:
                warn("missing_url", "feed source missing URL", source_id=source.id)
                return []
            ensure_configured_fetch(source, source.url)
            return parse_feed(request_url(source.url), source, fetched_at)
        if source.type == "static_page":
            if not source.url:
                warn("missing_url", "static page source missing URL", source_id=source.id)
                return []
            ensure_configured_fetch(source, source.url)
            return parse_static_page(request_url(source.url), source, fetched_at)
        warn("unsupported_source_type", "unsupported source type", source_id=source.id, source_type=source.type)
        return []
    except (urllib.error.URLError, TimeoutError, ET.ParseError, ValueError) as exc:
        warn("fetch_failed", "source fetch failed", source_id=source.id, error=str(exc))
        return []


def source_weight(config: Config, source_id: str) -> float:
    for source in config.sources:
        if source.id == source_id:
            return source.weight
    return 1.0


def contains_any(text: str, words: list[str]) -> list[str]:
    lowered = text.lower()
    return [word for word in words if word.lower() in lowered]


def recency_score(published_at: str | None, now: dt.datetime, lookback_hours: int) -> float:
    parsed = parse_datetime(published_at)
    if parsed is None:
        return 0.25
    age_hours = max((now - parsed).total_seconds() / 3600.0, 0.0)
    if age_hours <= 24:
        return 2.0
    if age_hours <= lookback_hours:
        return 1.0
    if age_hours <= lookback_hours * 2:
        return 0.25
    return -1.0


def score_item(item: Item, config: Config, duplicate: str | None = None) -> Item:
    haystack = " ".join([item.title, item.summary_raw or "", " ".join(item.tags)]).lower()
    lane_keywords = config.keywords.get(item.lane, [])
    matched = contains_any(haystack, lane_keywords)
    negatives = contains_any(haystack, config.negative_keywords)
    evidence = 0.0
    if any(hint in item.url.lower() for hint in OFFICIAL_URL_HINTS):
        evidence += 1.0
    if item.authors or "arxiv.org" in item.url.lower():
        evidence += 1.0
    if contains_any(haystack, CODE_EVIDENCE_WORDS):
        evidence += 1.0
    work_bonus = 1.5 if contains_any(haystack, WORK_HINTS) else 0.0
    phd_bonus = 1.0 if item.lane == "phd" and contains_any(haystack, PHD_HINTS) else 0.0
    duplicate_penalty = 4.0 if duplicate else 0.0
    components = {
        "source_tier_weight": TIER_WEIGHTS.get(item.source_tier, 0.0),
        "source_weight": source_weight(config, item.source_id),
        "lane_priority": LANE_PRIORITY.get(item.lane, 1.0),
        "keyword_match_score": min(len(matched) * 0.8, 4.0),
        "semantic_relevance": 0.0,
        "recency_score": recency_score(item.published_at, utc_now(), config.lookback_hours),
        "work_relevance_bonus": work_bonus,
        "phd_relevance_bonus": phd_bonus,
        "evidence_bonus": evidence,
        "negative_keyword_penalty": float(len(negatives) * 2.0),
        "duplicate_penalty": duplicate_penalty,
    }
    subtotal = (
        components["source_tier_weight"]
        + components["lane_priority"]
        + components["keyword_match_score"]
        + components["semantic_relevance"]
        + components["recency_score"]
        + components["work_relevance_bonus"]
        + components["phd_relevance_bonus"]
        + components["evidence_bonus"]
        - components["negative_keyword_penalty"]
        - components["duplicate_penalty"]
    )
    final = subtotal * max(components["source_weight"], 0.0)
    item.matched_keywords = matched
    item.score_components = {key: round(value, 3) for key, value in components.items()}
    item.final_score = round(final, 3)
    item.duplicate_reason = duplicate
    return item


def record_token_usage(conn: sqlite3.Connection, date_str: str, tokens: int, provider: str, purpose: str) -> None:
    conn.execute(
        "INSERT INTO token_usage (date, tokens, provider, purpose, created_at) VALUES (?, ?, ?, ?, ?)",
        (date_str, tokens, provider, purpose, iso_now()),
    )
    conn.commit()


def daily_tokens_used(conn: sqlite3.Connection, date_str: str) -> int:
    row = conn.execute("SELECT COALESCE(SUM(tokens), 0) FROM token_usage WHERE date = ?", (date_str,)).fetchone()
    return int(row[0])


def check_token_budget(config: Config, conn: sqlite3.Connection, date_str: str) -> bool:
    budget = int(config.llm.get("daily_token_budget", 0))
    if budget <= 0:
        return True
    used = daily_tokens_used(conn, date_str)
    if used >= budget:
        warn("token_budget_exceeded", "今日 LLM token 预算已用完", used=used, budget=budget, date=date_str)
        return False
    return True


def build_interest_profile(config: Config) -> str:
    lines: list[str] = []
    lane_names = {
        "work": "工作方向",
        "papers": "论文关注",
        "market": "市场/竞品关注",
        "phd": "PhD 申请关注",
        "classics": "经典概念",
    }
    for lane, keywords in config.keywords.items():
        name = lane_names.get(lane, lane)
        kw = "、".join(keywords[:12])
        lines.append(f"- {name}：{kw}")
    lines.append(f"- 工作提示词：{'、'.join(WORK_HINTS[:8])}")
    return "\n".join(lines)


def build_batch_semantic_scoring_payload(config: Config, items: list[Item]) -> dict[str, Any]:
    profile = build_interest_profile(config)
    compact_items: list[dict[str, Any]] = []
    for i, item in enumerate(items):
        summary = textwrap.shorten(item.summary_raw or "", width=250, placeholder="...")
        compact_items.append({"i": i, "lane": item.lane, "title": item.title, "summary": summary})
    system = "你是一个研究兴趣相关性评估器。对每个条目根据用户兴趣画像打分。只返回 JSON，不返回额外文字。"
    user = (
        "用户兴趣画像：\n"
        + profile
        + "\n\n候选条目列表：\n"
        + json.dumps(compact_items, ensure_ascii=False, indent=2)
        + "\n\n为每个条目返回 1-5 的相关性分数：1=不相关 2=边缘 3=有关联 4=明显相关 5=高度相关直接影响工作。"
        + "返回严格 JSON：{\"items\": {\"0\": {\"score\": 4, \"reason\": \"1句话中文\"}}}"
    )
    payload: dict[str, Any] = {
        "model": str(config.llm.get("model", "deepseek-v4-flash")),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": False,
        "max_tokens": int(config.llm.get("max_semantic_scoring_tokens", 600)),
        "temperature": float(config.llm.get("temperature", 0.2)),
        "response_format": {"type": "json_object"},
    }
    if str(config.llm.get("provider", "deepseek")) == "deepseek":
        payload["thinking"] = {"type": str(config.llm.get("thinking", "disabled"))}
    return payload


def call_batch_llm_semantic_score(config: Config, items: list[Item]) -> dict[int, float]:
    key = llm_api_key(config)
    if not key:
        raise RuntimeError(f"missing API key env: {config.llm.get('api_key_env', 'DEEPSEEK_API_KEY')}")
    endpoint = llm_endpoint(config)
    ensure_configured_llm_endpoint(config, endpoint)
    body = json.dumps(build_batch_semantic_scoring_payload(config, items), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"morning-intel/{VERSION} (+batch-semantic-score)",
        },
        method="POST",
    )
    timeout = int(config.llm.get("timeout_seconds", 25))
    with safe_urlopen(req, timeout=timeout) as response:
        raw = response.read(1_000_000)
    payload = json.loads(raw.decode("utf-8"))
    content = payload["choices"][0]["message"]["content"]
    result = json.loads(content)
    usage = payload.get("usage", {})
    scores: dict[int, float] = {}
    raw_items = result.get("items", {})
    for key_str, val in raw_items.items():
        idx = int(key_str)
        llm_score = max(1, min(5, int(val.get("score", 0))))
        scores[idx] = float(llm_score)
    scores["_usage"] = usage.get("total_tokens", 0)
    return scores


def apply_semantic_scores(items: list[Item], semantic_scores: dict[int, float]) -> None:
    for i, item in enumerate(items):
        llm_score = semantic_scores.get(i, 0.0)
        if llm_score <= 0:
            continue
        normalized = round((llm_score - 1.0) * 1.0, 3)
        item.score_components["semantic_relevance"] = normalized
        components = item.score_components
        subtotal = (
            components["source_tier_weight"]
            + components["lane_priority"]
            + components["keyword_match_score"]
            + components["semantic_relevance"]
            + components["recency_score"]
            + components["work_relevance_bonus"]
            + components["phd_relevance_bonus"]
            + components["evidence_bonus"]
            - components["negative_keyword_penalty"]
            - components["duplicate_penalty"]
        )
        item.final_score = round(subtotal * max(components["source_weight"], 0.0), 3)


def batch_semantic_score(config: Config, items: list[Item], conn: sqlite3.Connection) -> None:
    if not bool(config.llm.get("semantic_scoring_enabled", False)):
        return
    if not llm_api_key(config):
        warn("llm_disabled", "未找到 API key，跳过语义评分", api_key_env=str(config.llm.get("api_key_env", "DEEPSEEK_API_KEY")))
        return
    if not items:
        return
    day = parse_local_date(config).isoformat()
    if not check_token_budget(config, conn, day):
        return
    try:
        scores = call_batch_llm_semantic_score(config, items)
        total_tokens = scores.pop("_usage", 0)
        apply_semantic_scores(items, scores)
        provider = str(config.llm.get("provider", "deepseek"))
        record_token_usage(conn, day, int(total_tokens), provider, "semantic_scoring")
        items.sort(key=lambda item: (-item.final_score, item.published_at or "", item.title.lower()))
        info("语义评分完成", items_scored=len(scores), tokens=int(total_tokens))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, KeyError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
        warn("semantic_scoring_failed", "语义评分失败，继续使用关键词评分", error=str(exc))


def build_batch_summary_payload(config: Config, items: list[Item]) -> dict[str, Any]:
    compact_items: list[dict[str, Any]] = []
    max_chars = int(config.llm.get("max_input_chars", 1600))
    for i, item in enumerate(items):
        raw = textwrap.shorten(item.summary_raw or "", width=max_chars, placeholder="...")
        compact_items.append({
            "i": i,
            "lane": item.lane,
            "source": item.source_name,
            "tier": item.source_tier,
            "score": item.final_score,
            "title": item.title,
            "url": item.url,
            "authors": item.authors[:5],
            "matched_keywords": item.matched_keywords[:5],
            "summary": raw,
        })
    system = (
        "你是一个本地 Morning Intelligence 工具的批量摘要模块。"
        "只根据用户提供的元数据和摘要片段回答，不要声称读过全文，不要编造事实。"
        "用简体中文输出紧凑 JSON，不要 markdown。"
    )
    user = (
        "请为下面每个条目生成严格 JSON。每个条目需包含字段："
        "中文解读、为什么重要、和我工作的关系、建议行动、可信度说明。"
        "每个字段 1-3 句，具体、保守、可执行。"
        "如果证据不足，要明确说需要人工打开原文验证。\n\n"
        + json.dumps(compact_items, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n\n返回 JSON 格式：{\"items\": {\"0\": {\"中文解读\": \"...\", \"为什么重要\": \"...\", \"和我工作的关系\": \"...\", \"建议行动\": \"...\", \"可信度说明\": \"...\"}}}"
    )
    payload: dict[str, Any] = {
        "model": str(config.llm.get("model", "deepseek-v4-flash")),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": False,
        "max_tokens": int(config.llm.get("max_output_tokens", 420)) * max(1, len(items)),
        "temperature": float(config.llm.get("temperature", 0.2)),
        "response_format": {"type": "json_object"},
    }
    if str(config.llm.get("provider", "deepseek")) == "deepseek":
        payload["thinking"] = {"type": str(config.llm.get("thinking", "disabled"))}
    return payload


def call_batch_llm_summary(config: Config, items: list[Item]) -> dict[int, dict[str, Any]]:
    key = llm_api_key(config)
    if not key:
        raise RuntimeError(f"missing API key env: {config.llm.get('api_key_env', 'DEEPSEEK_API_KEY')}")
    endpoint = llm_endpoint(config)
    ensure_configured_llm_endpoint(config, endpoint)
    body = json.dumps(build_batch_summary_payload(config, items), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"morning-intel/{VERSION} (+batch-summary)",
        },
        method="POST",
    )
    timeout = int(config.llm.get("timeout_seconds", 25))
    with safe_urlopen(req, timeout=timeout) as response:
        raw = response.read(1_000_000)
    payload = json.loads(raw.decode("utf-8"))
    content = payload["choices"][0]["message"]["content"]
    batch_result = json.loads(content)
    usage = payload.get("usage", {})
    summaries: dict[int, dict[str, Any]] = {}
    raw_items = batch_result.get("items", {})
    model_used = payload.get("model", config.llm.get("model", "deepseek-v4-flash"))
    provider = str(config.llm.get("provider", "deepseek"))
    for key_str, val in raw_items.items():
        idx = int(key_str)
        val["_llm"] = {
            "provider": provider,
            "model": model_used,
            "generated_at": iso_now(),
            "usage": usage,
            "mode": "batch_summary",
        }
        summaries[idx] = val
    summaries["_usage"] = usage.get("total_tokens", 0)
    return summaries


def llm_enabled(config: Config, force: bool = False) -> bool:
    if force:
        return True
    if bool(config.llm.get("enabled", False)) and bool(config.llm.get("summary_enabled", True)):
        return True
    return bool(config.language.get("llm_summary_enabled", False))


def llm_api_key(config: Config) -> str | None:
    env_name = str(config.llm.get("api_key_env", "DEEPSEEK_API_KEY"))
    return os.environ.get(env_name)


def llm_endpoint(config: Config) -> str:
    base_url = str(config.llm.get("base_url", "https://api.deepseek.com")).rstrip("/")
    if base_url.endswith("/chat/completions"):
        return base_url
    return base_url + "/chat/completions"


def ensure_configured_llm_endpoint(config: Config, endpoint: str) -> None:
    parsed = urllib.parse.urlsplit(endpoint)
    base = urllib.parse.urlsplit(str(config.llm.get("base_url", "https://api.deepseek.com")))
    if parsed.scheme != "https":
        raise ValueError("LLM endpoint must use https")
    if parsed.netloc.lower() != base.netloc.lower():
        raise ValueError(f"LLM endpoint host is not configured: {parsed.netloc}")


def llm_prompt_hash(config: Config, item: Item) -> str:
    base = {
        "version": 3,
        "model": config.llm.get("model", "deepseek-v4-flash"),
        "title": item.title,
        "url": item.url,
        "lane": item.lane,
        "summary_raw": item.summary_raw,
        "matched_keywords": item.matched_keywords,
        "score": item.final_score,
    }
    return hashlib.sha256(json.dumps(base, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def cached_llm_summary(conn: sqlite3.Connection, item: Item, prompt_hash: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT summary_json FROM llm_summaries WHERE item_id = ? AND prompt_hash = ?",
        (item.id, prompt_hash),
    ).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["summary_json"])
    except json.JSONDecodeError:
        return None


def save_llm_summary(conn: sqlite3.Connection, item: Item, prompt_hash: str, config: Config, summary: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO llm_summaries (item_id, prompt_hash, provider, model, summary_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(item_id, prompt_hash) DO UPDATE SET
          summary_json = excluded.summary_json,
          created_at = excluded.created_at
        """,
        (
            item.id,
            prompt_hash,
            str(config.llm.get("provider", "deepseek")),
            str(config.llm.get("model", "deepseek-v4-flash")),
            json.dumps(summary, ensure_ascii=False, sort_keys=True),
            iso_now(),
        ),
    )
    conn.commit()


def llm_payload(config: Config, item: Item) -> dict[str, Any]:
    max_input_chars = int(config.llm.get("max_input_chars", 1600))
    raw = textwrap.shorten(item.summary_raw or "", width=max_input_chars, placeholder="...")
    user_payload = {
        "id": item.id,
        "lane": item.lane,
        "source": item.source_name,
        "tier": item.source_tier,
        "score": item.final_score,
        "title": item.title,
        "url": item.url,
        "authors": item.authors[:8],
        "published_at": item.published_at,
        "matched_keywords": item.matched_keywords,
        "raw_summary_or_description": raw,
    }
    system = (
        "你是一个本地 Morning Intelligence 工具的低成本摘要模块。"
        "只根据用户提供的元数据和摘要片段回答，不要声称读过全文，不要编造事实。"
        "用简体中文输出紧凑 JSON，不要 markdown。"
    )
    user = (
        "请为下面条目生成严格 JSON，字段必须包含："
        "中文解读、为什么重要、和我工作的关系、建议行动、可信度说明。"
        "每个字段 1-3 句，具体、保守、可执行。"
        "如果证据不足，要明确说需要人工打开原文验证。\n\n"
        + json.dumps(user_payload, ensure_ascii=False, sort_keys=True)
    )
    payload: dict[str, Any] = {
        "model": str(config.llm.get("model", "deepseek-v4-flash")),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "max_tokens": int(config.llm.get("max_output_tokens", 420)),
        "temperature": float(config.llm.get("temperature", 0.2)),
        "response_format": {"type": "json_object"},
    }
    if str(config.llm.get("provider", "deepseek")) == "deepseek":
        payload["thinking"] = {"type": str(config.llm.get("thinking", "disabled"))}
    return payload


def call_llm_summary(config: Config, item: Item) -> dict[str, Any]:
    key = llm_api_key(config)
    if not key:
        raise RuntimeError(f"missing API key env: {config.llm.get('api_key_env', 'DEEPSEEK_API_KEY')}")
    endpoint = llm_endpoint(config)
    ensure_configured_llm_endpoint(config, endpoint)
    body = json.dumps(llm_payload(config, item), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"morning-intel/{VERSION} (+optional-llm-summary)",
        },
        method="POST",
    )
    timeout = int(config.llm.get("timeout_seconds", 25))
    with safe_urlopen(req, timeout=timeout) as response:
        raw = response.read(1_000_000)
    payload = json.loads(raw.decode("utf-8"))
    content = payload["choices"][0]["message"]["content"]
    parsed = json.loads(content)
    usage = payload.get("usage", {})
    parsed["_llm"] = {
        "provider": str(config.llm.get("provider", "deepseek")),
        "model": payload.get("model", config.llm.get("model", "deepseek-v4-flash")),
        "generated_at": iso_now(),
        "usage": usage,
        "mode": "optional_summary",
    }
    return parsed


def should_llm_summarize(item: Item, config: Config) -> bool:
    if item.status == "discarded" or item.duplicate_reason:
        return False
    min_score = float(config.llm.get("min_score", 8.0))
    return item.final_score >= min_score


def enrich_items_with_llm(config: Config, items: list[Item], conn: sqlite3.Connection, force: bool = False) -> None:
    if not llm_enabled(config, force):
        return
    if not llm_api_key(config):
        warn("llm_disabled", "未找到 API key，跳过 LLM 摘要", api_key_env=str(config.llm.get("api_key_env", "DEEPSEEK_API_KEY")))
        return
    day = parse_local_date(config).isoformat()
    if not check_token_budget(config, conn, day):
        return
    limit = int(config.llm.get("max_items_per_run", config.final_brief_items))
    candidates = [item for item in sorted(items, key=lambda value: (-value.final_score, value.title.lower())) if should_llm_summarize(item, config)][:limit]
    if not candidates:
        return
    uncached: list[Item] = []
    for item in candidates:
        prompt_hash = llm_prompt_hash(config, item)
        cached = cached_llm_summary(conn, item, prompt_hash)
        if cached:
            item.llm_summary = cached
            upsert_item(conn, item)
        else:
            uncached.append(item)
    if not uncached:
        info("LLM 摘要（全部命中缓存）", cached=len(candidates))
        return
    try:
        batch_summaries = call_batch_llm_summary(config, uncached)
        total_tokens = int(batch_summaries.pop("_usage", 0))
        provider = str(config.llm.get("provider", "deepseek"))
        record_token_usage(conn, day, total_tokens, provider, "batch_summary")
        for i, item in enumerate(uncached):
            summary = batch_summaries.get(i)
            if summary:
                item.llm_summary = summary
                prompt_hash = llm_prompt_hash(config, item)
                save_llm_summary(conn, item, prompt_hash, config, summary)
                upsert_item(conn, item)
        info("LLM 批量摘要完成", items=len(uncached), tokens=total_tokens)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, KeyError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
        warn("llm_summary_failed", "LLM 批量摘要失败，已保留模板摘要", items=len(uncached), error=str(exc))


def item_to_dict(item: Item) -> dict[str, Any]:
    return dataclasses.asdict(item)


def item_from_dict(raw: dict[str, Any]) -> Item:
    return Item(**raw)


def scan(config: Config, with_llm: bool = False) -> Path:
    ensure_dirs(config)
    conn = connect_state(config)
    fetched: list[Item] = []
    last_arxiv_fetch_at: float | None = None
    for source in config.sources:
        if len(fetched) >= config.max_items_per_run:
            break
        if source.type == "arxiv" and last_arxiv_fetch_at is not None:
            delay = config.arxiv_request_delay_seconds
            elapsed = time.monotonic() - last_arxiv_fetch_at
            if delay > elapsed:
                time.sleep(delay - elapsed)
        for item in fetch_source(source, config):
            if len(fetched) >= config.max_items_per_run:
                break
            duplicate = duplicate_reason(conn, item)
            status = db_status(conn, item)
            item.status = status or "new"
            score_item(item, config, duplicate)
            fetched.append(item)
            upsert_item(conn, item)
        if source.type == "arxiv":
            last_arxiv_fetch_at = time.monotonic()
    fetched.sort(key=lambda item: (-item.final_score, item.published_at or "", item.title.lower()))
    batch_semantic_score(config, fetched, conn)
    for item in fetched:
        upsert_item(conn, item)
    enrich_items_with_llm(config, fetched, conn, force=with_llm)
    day = parse_local_date(config).isoformat()
    scan_path = config.output_dir / "scans" / f"{day}.json"
    payload = {
        "created_at": iso_now(),
        "scan_date": day,
        "config_path": str(config.path),
        "items": [item_to_dict(item) for item in fetched],
    }
    scan_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    conn.execute(
        "INSERT INTO scans (scan_date, path, created_at, item_count) VALUES (?, ?, ?, ?) ON CONFLICT(scan_date) DO UPDATE SET path = excluded.path, created_at = excluded.created_at, item_count = excluded.item_count",
        (day, str(scan_path), payload["created_at"], len(fetched)),
    )
    conn.commit()
    info("扫描完成", scan=str(scan_path), items=len(fetched))
    return scan_path


def latest_scan_path(config: Config) -> Path:
    scan_dir = config.output_dir / "scans"
    candidates = sorted(scan_dir.glob("*.json"))
    if not candidates:
        raise FileNotFoundError("没有找到 scan JSON，请先运行 scan 或 sample")
    return candidates[-1]


def load_scan_items(path: Path) -> tuple[str, list[Item]]:
    raw = load_json(path)
    return str(raw.get("scan_date", path.stem)), [item_from_dict(item) for item in raw.get("items", [])]


def zh_interpretation(item: Item) -> str:
    if item.llm_summary.get("中文解读"):
        return str(item.llm_summary["中文解读"])
    matched = "、".join(item.matched_keywords[:4]) if item.matched_keywords else "当前 lane 的核心关键词"
    if item.lane == "papers":
        return f"这是一个与 {matched} 相关的论文或论文聚合条目。MVP 没有调用 LLM，因此这里只根据标题、摘要片段和关键词给出模板化解读；需要保留原始摘要用于人工判断。"
    if item.lane == "work":
        return f"这个条目和当前 coding/editing agent 工作相关，命中了 {matched}。它可能影响 repo-level code editing、validation-report-driven patching、工具权限或补丁验证的设计判断。"
    if item.lane == "market":
        return f"这是一个市场或竞品信号，关联 {matched}。它适合进入竞品矩阵，观察定位、功能、定价、分发或开发者 adoption。"
    if item.lane == "phd":
        return f"这是一个 PhD / lab watch 条目，关联 {matched}。它可能帮助判断 PI 方向、近期论文、招生信息或申请匹配度。"
    if item.lane == "classics":
        return f"这是一个经典概念或技术史条目，关联 {matched}。它适合沉淀成长期概念卡，辅助理解 agents、控制论、符号 AI 或强化学习的历史脉络。"
    return "这是一个由规则引擎选出的条目，需要人工复核。"


def why_matters(item: Item) -> str:
    if item.llm_summary.get("为什么重要"):
        return str(item.llm_summary["为什么重要"])
    if item.lane in {"papers", "work"}:
        return "它可能直接影响 AI agents、coding agents、agent evaluation 或 long-context tool use 的技术路线。"
    if item.lane == "market":
        return "它可能反映用户需求、竞品动向或 developer agent 产品的市场叙事变化。"
    if item.lane == "phd":
        return "它可能帮助更新 PhD lab watchlist，并发现更匹配的 PI、项目和申请窗口。"
    return "它有助于把当前问题放回经典理论和历史上下文中，避免只追逐短期信息。"


def relation_to_work(item: Item) -> str:
    if item.llm_summary.get("和我工作的关系"):
        return str(item.llm_summary["和我工作的关系"])
    haystack = " ".join([item.title, item.summary_raw or "", " ".join(item.matched_keywords)]).lower()
    if "npc" in haystack or "narrative" in haystack or "game" in haystack:
        return "可关联到 story-engine、AI Town、NPC memory 和 narrative generation 的机制设计。"
    if "validation" in haystack or "patch" in haystack or "repo" in haystack or "coding" in haystack:
        return "可关联到 coding/editing agent、validation-report-driven patching、patch verification 和 agent evaluation。"
    if item.lane == "phd":
        return "可加入 PhD application watchlist，后续检查 PI 研究方向、近期论文和申请要求。"
    if item.lane == "market":
        return "可加入竞品矩阵，对比功能边界、用户承诺、定价和 GTM 叙事。"
    return "可作为长期概念卡，辅助当前 agent 系统设计和研究选题判断。"


def suggested_action(item: Item) -> str:
    if item.llm_summary.get("建议行动"):
        return str(item.llm_summary["建议行动"])
    if item.lane == "papers":
        return "打开论文链接，先读 abstract、method 和 evaluation，若相关则写一张 paper card。"
    if item.lane == "work":
        return "把相关机制写入当前设计文档，并设计一个最小实验验证是否能改进 patch 质量。"
    if item.lane == "market":
        return "加入竞品矩阵，记录目标用户、核心功能、证据链接和一个可复现观察。"
    if item.lane == "phd":
        return "加入 PhD lab watchlist，检查 PI 近期论文、招生页面和潜在邮件切入点。"
    if item.lane == "classics":
        return "写一张 classic concept card，记录核心概念、历史背景和对当前 agent 设计的启发。"
    return "人工复核后决定保存、丢弃或延后。"


def confidence_note(item: Item) -> str:
    if item.llm_summary.get("可信度说明"):
        return str(item.llm_summary["可信度说明"])
    tier_text = {
        "T0": "一手来源，可信度较高，但仍需阅读原文确认细节。",
        "T1": "高质量聚合来源，适合发现线索；结论需要回到原文验证。",
        "T2": "解释或市场分析来源，适合观察叙事和需求，但不要直接当作事实。",
        "T3": "社交媒体或公开讨论来源，低基准置信度，需要额外证据。",
    }
    base = tier_text.get(item.source_tier, "未知来源等级，需要人工复核。")
    if item.duplicate_reason:
        return base + f" 该条目存在重复信号：{item.duplicate_reason}。"
    return base


def evidence_text(item: Item) -> str:
    parts = []
    if item.authors:
        parts.append("作者：" + ", ".join(item.authors[:5]))
    if item.published_at:
        parts.append("发布时间：" + item.published_at)
    if item.matched_keywords:
        parts.append("命中关键词：" + "、".join(item.matched_keywords[:8]))
    if item.score_components:
        positive = {k: v for k, v in item.score_components.items() if v > 0}
        parts.append("评分组件：" + ", ".join(f"{k}={v:g}" for k, v in positive.items()))
    return "；".join(parts) if parts else "缺少结构化证据，需要人工复核。"


def markdown_item(item: Item, include_raw: bool) -> str:
    raw = ""
    if include_raw and item.summary_raw:
        snippet = textwrap.shorten(item.summary_raw, width=900, placeholder="...")
        raw = f"\n- 原始摘要/原始描述：{snippet}"
    llm_note = ""
    if item.llm_summary.get("_llm"):
        meta = item.llm_summary["_llm"]
        usage = meta.get("usage", {}) if isinstance(meta, dict) else {}
        total_tokens = usage.get("total_tokens", "unknown") if isinstance(usage, dict) else "unknown"
        llm_note = f"\n- LLM摘要：{meta.get('provider', 'llm')} / {meta.get('model', 'unknown')}，tokens={total_tokens}"
    return f"""### [{item.final_score:.1f}] {item.title}

- Lane: {item.lane}
- Source: {item.source_name}
- Tier: {item.source_tier}
- Link: {item.url}
- 中文解读：{zh_interpretation(item)}
- 为什么重要：{why_matters(item)}
- Evidence: {evidence_text(item)}
- 和我工作的关系：{relation_to_work(item)}
- 建议行动：{suggested_action(item)}
- 可信度说明：{confidence_note(item)}
- Status: {item.status}{llm_note}{raw}
"""


def render_daily_markdown(config: Config, scan_date: str, items: list[Item]) -> str:
    include_raw = bool(config.language.get("include_raw_abstract", True))
    visible = [item for item in items if item.status != "discarded" and not item.duplicate_reason]
    top_items = sorted(visible, key=lambda item: (-item.final_score, item.title.lower()))[: config.final_brief_items]
    save_candidates = [item for item in top_items if item.final_score >= 9.0 or item.source_tier in {"T0", "T1"}]
    low_confidence = [item for item in items if item.duplicate_reason or item.final_score < 6.0 or item.source_tier == "T3"]
    lines = [
        f"# Morning Intelligence - {scan_date}",
        "",
        "## 今日问题",
        "",
        "- 工作：今天是否有能改进 coding/editing agent、patch verification 或 agent evaluation 的具体线索？",
        "- Research / PhD：是否出现值得加入 paper card 或 PhD lab watchlist 的高质量来源？",
        "- Market：是否有 AI writing、game AI、AI NPC 或 developer agent 产品的新信号？",
        "",
        "## Top Items",
        "",
    ]
    if top_items:
        for item in top_items:
            lines.append(markdown_item(item, include_raw).rstrip())
            lines.append("")
    else:
        lines.append("今天没有足够高质量的新条目。")
        lines.append("")
    lines.extend(["## Save Candidates", ""])
    if save_candidates:
        for item in save_candidates:
            card_type = {
                "papers": "paper card",
                "market": "competitor card",
                "phd": "lab card",
                "work": "work idea card",
                "classics": "classic concept card",
            }.get(item.lane, "note card")
            lines.append(f"- {card_type}: {item.title} ({item.id})")
    else:
        lines.append("- 暂无明确保存候选。")
    lines.extend(["", "## Discarded / Low Confidence", ""])
    if low_confidence:
        for item in low_confidence[:10]:
            reasons = []
            if item.duplicate_reason:
                reasons.append(f"dup={item.duplicate_reason}")
            if item.final_score < 6.0:
                reasons.append("weak relevance")
            if item.source_tier == "T3":
                reasons.append("low source tier")
            lines.append(f"- {item.title} ({'; '.join(reasons)})")
    else:
        lines.append("- 暂无明显低置信度条目。")
    lines.append("")
    return "\n".join(lines)


def brief(config: Config, scan_path: Path | None = None, with_llm: bool = False) -> Path:
    ensure_dirs(config)
    selected_scan = scan_path or latest_scan_path(config)
    scan_date, items = load_scan_items(selected_scan)
    if llm_enabled(config, with_llm):
        conn = connect_state(config)
        enrich_items_with_llm(config, items, conn, force=with_llm)
        payload = {
            "created_at": iso_now(),
            "scan_date": scan_date,
            "config_path": str(config.path),
            "items": [item_to_dict(item) for item in items],
        }
        selected_scan.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    markdown = render_daily_markdown(config, scan_date, items)
    out_path = config.output_dir / "daily" / f"{scan_date}.md"
    out_path.write_text(markdown, encoding="utf-8")
    info("日报已生成", path=str(out_path), items=len(items))
    return out_path


def saved_items_for_week(conn: sqlite3.Connection, year_week: str) -> list[Item]:
    rows = conn.execute(
        """
        SELECT * FROM items
        WHERE status = 'saved'
        ORDER BY final_score DESC, title ASC
        """
    ).fetchall()
    items: list[Item] = []
    for row in rows:
        published = parse_datetime(row["published_at"]) or parse_datetime(row["fetched_at"])
        if published is None:
            continue
        if week_key(published.date()) != year_week:
            continue
        items.append(
            Item(
                id=row["id"],
                source_id=row["source_id"],
                source_name=row["source_name"],
                source_tier=row["source_tier"],
                lane=row["lane"],
                title=row["title"],
                url=row["url"],
                authors=json.loads(row["authors_json"]),
                published_at=row["published_at"],
                fetched_at=row["fetched_at"],
                summary_raw=row["summary_raw"],
                tags=json.loads(row["tags_json"]),
                matched_keywords=json.loads(row["matched_keywords_json"]),
                score_components=json.loads(row["score_components_json"]),
                final_score=float(row["final_score"]),
                status=row["status"],
                normalized_url=row["normalized_url"],
                title_hash=row["title_hash"],
                duplicate_reason=row["duplicate_reason"],
                llm_summary=json.loads(row["llm_summary_json"] or "{}"),
            )
        )
    return items


def render_weekly_markdown(year_week: str, items: list[Item]) -> str:
    top = sorted(items, key=lambda item: (-item.final_score, item.title.lower()))[:5]
    by_lane: dict[str, list[Item]] = {}
    for item in items:
        by_lane.setdefault(item.lane, []).append(item)
    lines = [
        "# Weekly Intelligence Review",
        "",
        f"周次：{year_week}",
        "",
        "## Top 5 Saved Items",
        "",
    ]
    if top:
        for item in top:
            lines.append(f"- [{item.final_score:.1f}] {item.title} - {item.source_name} - {item.url}")
    else:
        lines.append("- 本周还没有 saved 条目。")
    lines.extend(["", "## Impact on Current Work", ""])
    work_items = by_lane.get("work", []) + by_lane.get("papers", [])
    if work_items:
        for item in work_items[:5]:
            lines.append(f"- {item.title}：{relation_to_work(item)}")
    else:
        lines.append("- 暂无直接影响当前工作的 saved 条目。")
    lines.extend(["", "## Impact on PhD Applications", ""])
    if by_lane.get("phd"):
        for item in by_lane["phd"][:5]:
            lines.append(f"- {item.title}：加入 lab watchlist，后续检查 PI、近期论文和申请信息。")
    else:
        lines.append("- 暂无 PhD application 相关 saved 条目。")
    lines.extend(["", "## Market / Competitor Signals", ""])
    if by_lane.get("market"):
        for item in by_lane["market"][:5]:
            lines.append(f"- {item.title}：加入竞品矩阵，记录定位、功能和证据链接。")
    else:
        lines.append("- 暂无市场 / 竞品 saved 条目。")
    lines.extend(["", "## Classics / Long-term Concepts", ""])
    if by_lane.get("classics"):
        for item in by_lane["classics"][:5]:
            lines.append(f"- {item.title}：沉淀为 classic concept card。")
    else:
        lines.append("- 暂无 classics saved 条目。")
    lines.extend(
        [
            "",
            "## Next Week Questions",
            "",
            "- 哪个 saved 条目最值得转成最小实验？",
            "- 哪个 PhD lab 或 PI 需要进一步阅读近期论文？",
            "- 哪个竞品信号改变了当前产品判断？",
            "",
        ]
    )
    return "\n".join(lines)


def weekly(config: Config, week: str | None = None) -> Path:
    ensure_dirs(config)
    day = parse_local_date(config)
    selected_week = week or week_key(day)
    conn = connect_state(config)
    items = saved_items_for_week(conn, selected_week)
    out_path = config.output_dir / "weekly" / f"{selected_week}.md"
    out_path.write_text(render_weekly_markdown(selected_week, items), encoding="utf-8")
    info("周报已生成", path=str(out_path), saved_items=len(items))
    return out_path


def init_config(project_root: Path) -> Path:
    src = project_root / "config.example.json"
    dst = project_root / "config.json"
    if dst.exists():
        info("config.json 已存在，未覆盖", path=str(dst))
        return dst
    shutil.copyfile(src, dst)
    info("config.json 已创建", path=str(dst))
    return dst


def mock_items(config: Config) -> list[Item]:
    fetched = iso_now()
    source_work = Source("mock-work", "Mock Coding Agent Release", "rss", "work", "T0", True, 1.0, url="https://github.com/example/repo/releases")
    source_paper = Source("mock-paper", "Mock arXiv", "arxiv", "papers", "T1", True, 1.0, query="all:coding agents")
    source_phd = Source("mock-phd", "Mock Lab Page", "static_page", "phd", "T0", True, 1.0, url="https://example.edu/lab")
    items = [
        make_item(
            source_work,
            "Repo-level coding agent adds validation report driven patch verification",
            "https://github.com/example/repo/releases/tag/v0.2.0",
            fetched,
            published_at=fetched,
            summary_raw="A coding agent release focused on repo-level code editing, structured JSON patches, validation report feedback, and benchmark evaluation.",
            tags=["release", "coding agent", "benchmark"],
        ),
        make_item(
            source_paper,
            "Language Agents with Tool Use and Long-Context Memory for Software Engineering",
            "https://arxiv.org/abs/2605.00001",
            fetched,
            authors=["Ada Example", "Grace Example"],
            published_at=fetched,
            summary_raw="We study language agents for software engineering tasks with tool use, long-context memory, and repository-level evaluation.",
            tags=["cs.SE", "cs.AI"],
        ),
        make_item(
            source_phd,
            "AI Agents Lab prospective PhD students and recent papers",
            "https://example.edu/lab/prospective-students",
            fetched,
            published_at=fetched,
            summary_raw="The lab lists PhD openings, recent papers on agent memory, and application information for prospective students.",
            tags=["phd", "lab"],
        ),
    ]
    return [score_item(item, config) for item in items]


def sample(config: Config) -> Path:
    ensure_dirs(config)
    day = parse_local_date(config).isoformat()
    items = sorted(mock_items(config), key=lambda item: (-item.final_score, item.title.lower()))
    scan_path = config.output_dir / "scans" / f"{day}.json"
    payload = {
        "created_at": iso_now(),
        "scan_date": day,
        "config_path": str(config.path),
        "items": [item_to_dict(item) for item in items],
    }
    scan_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    out_path = brief(config, scan_path)
    info("mock sample 已生成", scan=str(scan_path), daily=str(out_path))
    return out_path


def selftest() -> None:
    temp_root = Path("/tmp/morning-intel-selftest")
    if temp_root.exists():
        shutil.rmtree(temp_root)
    temp_root.mkdir(parents=True)
    project_root = Path(__file__).resolve().parents[1]
    shutil.copyfile(project_root / "config.example.json", temp_root / "config.json")
    config = load_config(temp_root / "config.json")
    assert normalize_title("  Hello,   Repo-Level Agents! ") == "hello repo-level agents"
    assert normalize_url("HTTPS://Example.COM/a/?utm_source=x&b=2&a=1#frag") == "https://example.com/a?a=1&b=2"
    conn = connect_state(config)
    init_db(conn)
    rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><item><title>Test Coding Agent</title><link>https://example.com/post?utm_source=x</link><pubDate>Wed, 13 May 2026 10:00:00 GMT</pubDate><description>repo-level code editing benchmark</description></item></channel></rss>"""
    source = Source("rss-test", "RSS Test", "rss", "work", "T0", True, 1.0, url="https://example.com/feed.xml")
    parsed = parse_feed(rss, source, iso_now())
    assert len(parsed) == 1
    scored = score_item(parsed[0], config)
    assert scored.final_score > 8
    assert scored.matched_keywords
    assert duplicate_reason(conn, scored) is None
    upsert_item(conn, scored)
    same = copy.deepcopy(scored)
    same.id = "different-id"
    assert duplicate_reason(conn, same) in {"normalized_url", "title_hash"}
    markdown = render_daily_markdown(config, "2026-05-14", [scored])
    assert "## 今日问题" in markdown
    assert "中文解读" in markdown
    assert "Test Coding Agent" in markdown
    sample_path = sample(config)
    assert sample_path.exists()
    state_row = conn.execute("SELECT COUNT(*) AS n FROM items").fetchone()
    assert state_row["n"] >= 1
    info("selftest 通过", checks=8)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="local-first Morning Intelligence CLI")
    parser.add_argument("--version", action="version", version=f"morning-intel {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser("init-config", help="copy config.example.json to config.json if missing")
    init_parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]), help="project root")

    scan_parser = sub.add_parser("scan", help="fetch and score new items")
    scan_parser.add_argument("--config", default="config.json")
    scan_parser.add_argument("--with-llm", action="store_true", help="use optional configured DeepSeek/OpenAI-compatible summary for top scored items")

    daily_parser = sub.add_parser("daily", help="scan + brief in one command (平日一步到位)")
    daily_parser.add_argument("--config", default="config.json")

    brief_parser = sub.add_parser("brief", help="generate daily markdown from latest scan")
    brief_parser.add_argument("--config", default="config.json")
    brief_parser.add_argument("--scan", default=None, help="optional scan JSON path")
    brief_parser.add_argument("--with-llm", action="store_true", help="use optional configured DeepSeek/OpenAI-compatible summary for top scored items")

    mark_parser = sub.add_parser("mark", help="mark item status")
    mark_parser.add_argument("--config", default="config.json")
    mark_parser.add_argument("--id", required=True)
    mark_parser.add_argument("--status", required=True, choices=["new", "seen", "saved", "discarded"])

    weekly_parser = sub.add_parser("weekly", help="generate weekly markdown from saved items")
    weekly_parser.add_argument("--config", default="config.json")
    weekly_parser.add_argument("--week", default=None, help="ISO week key YYYY-WW")

    sample_parser = sub.add_parser("sample", help="generate offline mock scan and daily markdown")
    sample_parser.add_argument("--config", default="config.example.json")

    sub.add_parser("selftest", help="run offline selftest")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init-config":
            init_config(Path(args.root).resolve())
            return 0
        if args.command == "selftest":
            selftest()
            return 0
        config = load_config(Path(args.config))
        if args.command == "scan":
            scan(config, with_llm=args.with_llm)
            return 0
        if args.command == "daily":
            scan(config)
            brief(config)
            return 0
        if args.command == "brief":
            scan_path = Path(args.scan).resolve() if args.scan else None
            brief(config, scan_path, with_llm=args.with_llm)
            return 0
        if args.command == "mark":
            conn = connect_state(config)
            mark_item(conn, args.id, args.status)
            info("状态已更新", id=args.id, status=args.status)
            return 0
        if args.command == "weekly":
            weekly(config, args.week)
            return 0
        if args.command == "sample":
            sample(config)
            return 0
        parser.error("unknown command")
        return 2
    except Exception as exc:
        warn("command_failed", "命令执行失败", error=str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

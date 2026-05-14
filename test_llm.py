#!/usr/bin/env python3
"""Minimal DeepSeek/OpenAI-compatible LLM connectivity test."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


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
            print(f"[WARN] 忽略 .env 第 {line_number} 行：缺少 =", file=sys.stderr)
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            print(f"[WARN] 忽略 .env 第 {line_number} 行：变量名无效", file=sys.stderr)
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ[key] = value


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def endpoint(base_url: str, suffix: str) -> str:
    return f"{base_url.rstrip('/')}/{suffix.lstrip('/')}"


def key_fingerprint(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:10]


def read_http_error(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read(4000).decode("utf-8", errors="replace").strip()
    except Exception:
        return ""


def request_json(method: str, url: str, api_key: str, payload: dict[str, Any] | None = None, timeout: int = 30) -> tuple[int, dict[str, Any]]:
    data = None
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "User-Agent": "morning-intel-test-llm/0.1",
    }
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        parsed = json.loads(response.read(2_000_000).decode("utf-8"))
        return response.status, parsed


def print_section(title: str) -> None:
    print(f"\n== {title} ==")


def main() -> int:
    parser = argparse.ArgumentParser(description="测试 DeepSeek V4 Flash API key、模型和 chat endpoint")
    parser.add_argument("--config", default="config.json", help="配置文件路径")
    parser.add_argument("--env", default=".env", help=".env 路径")
    parser.add_argument("--skip-chat", action="store_true", help="只测试 /models，不测试 chat")
    parser.add_argument("--message", default="请用一句中文回复：LLM 连接测试成功。", help="最小 chat 测试消息")
    args = parser.parse_args()

    config_path = Path(args.config).resolve()
    env_path = Path(args.env).resolve()
    load_dotenv(env_path)
    config = load_json(config_path)
    llm = config.get("llm", {})
    base_url = str(llm.get("base_url", "https://api.deepseek.com"))
    model = str(llm.get("model", "deepseek-v4-flash"))
    api_key_env = str(llm.get("api_key_env", "DEEPSEEK_API_KEY"))
    api_key = os.environ.get(api_key_env, "")

    print_section("本地配置")
    print(f"config: {config_path}")
    print(f"env: {env_path} exists={env_path.exists()}")
    print(f"api_key_env: {api_key_env}")
    print(f"api_key_loaded: {bool(api_key)}")
    print(f"api_key_starts_with_sk: {api_key.startswith('sk-') if api_key else False}")
    print(f"api_key_length: {len(api_key) if api_key else 0}")
    print(f"api_key_fingerprint_sha256_10: {key_fingerprint(api_key) if api_key else 'N/A'}")
    print(f"base_url: {base_url}")
    print(f"model: {model}")

    if not api_key:
        print("\n[FAIL] 没有读取到 API key。请检查 .env 中是否有 DEEPSEEK_API_KEY=...", file=sys.stderr)
        return 2
    if "Bearer " in api_key:
        print("\n[FAIL] .env 里只应填写 sk-...，不要包含 Bearer。", file=sys.stderr)
        return 2

    models_url = endpoint(base_url, "/models")
    print_section("测试 /models 鉴权")
    try:
        status, models_payload = request_json("GET", models_url, api_key)
    except urllib.error.HTTPError as exc:
        body = read_http_error(exc)
        print(f"[FAIL] GET {models_url} -> HTTP {exc.code} {exc.reason}", file=sys.stderr)
        if body:
            print(f"response_body: {body}", file=sys.stderr)
        if exc.code == 401:
            print("判断：认证失败。优先检查 key 是否复制完整、是否属于 DeepSeek API、是否已失效或账号是否可用。", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"[FAIL] GET {models_url} -> 网络错误：{exc}", file=sys.stderr)
        return 1

    print(f"[OK] GET {models_url} -> HTTP {status}")
    model_ids = [item.get("id") for item in models_payload.get("data", []) if isinstance(item, dict)]
    if model_ids:
        print("models:", ", ".join(str(value) for value in model_ids[:20]))
    if model not in model_ids:
        print(f"[WARN] /models 返回中没有看到配置模型：{model}", file=sys.stderr)

    if args.skip_chat:
        return 0

    chat_url = endpoint(base_url, "/chat/completions")
    chat_payload = {
        "model": model,
        "messages": [{"role": "user", "content": args.message}],
        "stream": False,
        "max_tokens": 80,
        "temperature": 0.2,
        "thinking": {"type": "disabled"},
    }
    print_section("测试 /chat/completions")
    try:
        status, chat_result = request_json("POST", chat_url, api_key, chat_payload)
    except urllib.error.HTTPError as exc:
        body = read_http_error(exc)
        print(f"[FAIL] POST {chat_url} -> HTTP {exc.code} {exc.reason}", file=sys.stderr)
        if body:
            print(f"response_body: {body}", file=sys.stderr)
        if exc.code == 401:
            print("判断：chat 请求认证失败。若 /models 也 401，基本可以确定是 key/账号问题。", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"[FAIL] POST {chat_url} -> 网络错误：{exc}", file=sys.stderr)
        return 1

    print(f"[OK] POST {chat_url} -> HTTP {status}")
    print("model_used:", chat_result.get("model"))
    usage = chat_result.get("usage", {})
    if usage:
        print("usage:", json.dumps(usage, ensure_ascii=False, sort_keys=True))
    try:
        content = chat_result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        content = json.dumps(chat_result, ensure_ascii=False)[:1000]
    print("reply:", content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

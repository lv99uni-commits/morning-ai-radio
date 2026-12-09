"""Claude API 呼び出し(JSON 構造化出力)。"""
from __future__ import annotations

import json
import logging

import anthropic

log = logging.getLogger(__name__)
_client: anthropic.Anthropic | None = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(max_retries=4)  # ANTHROPIC_API_KEY を環境変数から読む
    return _client


def ask_json(cfg: dict, system: str, user: str, schema: dict, max_tokens: int | None = None) -> dict:
    """スキーマ通りの JSON を返させる。安全判定で断られた場合はサーバー側フォールバックで別モデルが続行。"""
    sc = cfg["script"]
    with client().beta.messages.stream(
        model=sc["model"],
        max_tokens=max_tokens or int(sc.get("max_output_tokens", 16000)),
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"format": {"type": "json_schema", "schema": schema}},
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError(f"モデルが応答を拒否しました: {msg.stop_details}")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("出力が max_output_tokens で途中終了しました。設定値を増やしてください")
    text = "".join(b.text for b in msg.content if b.type == "text")
    log.info("LLM usage: in=%s out=%s", msg.usage.input_tokens, msg.usage.output_tokens)
    return json.loads(text)

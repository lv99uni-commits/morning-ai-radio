"""LLM 呼び出し(JSON 構造化出力)。script.provider で google(無料枠あり) / anthropic を切り替える。"""
from __future__ import annotations

import json
import logging
import os
import re
import time

log = logging.getLogger(__name__)
_clients: dict = {}


def ask_json(cfg: dict, system: str, user: str, schema: dict, max_tokens: int | None = None) -> dict:
    sc = cfg["script"]
    provider = sc.get("provider", "google")
    max_tokens = max_tokens or int(sc.get("max_output_tokens", 16000))
    if provider == "google":
        return _ask_google(sc["model"], system, user, schema, max_tokens)
    if provider == "anthropic":
        return _ask_anthropic(sc["model"], system, user, schema, max_tokens)
    raise NotImplementedError(f"script.provider={provider} は未対応です(google / anthropic)")


def _parse_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    return json.loads(text)


# ---------------- Google Gemini(無料枠) ----------------
def _ask_google(model: str, system: str, user: str, schema: dict, max_tokens: int) -> dict:
    from google import genai
    from google.genai import errors, types

    if "google" not in _clients:
        if not os.environ.get("GEMINI_API_KEY") and not os.environ.get("GOOGLE_API_KEY"):
            raise RuntimeError("GEMINI_API_KEY が設定されていません")
        _clients["google"] = genai.Client()
    client = _clients["google"]

    def call(use_schema: bool):
        cfg = types.GenerateContentConfig(
            system_instruction=system,
            max_output_tokens=max_tokens,
            response_mime_type="application/json",
            response_json_schema=schema if use_schema else None,
        )
        prompt = user if use_schema else user + "\n\n次の JSON スキーマに従った JSON だけを出力してください:\n" + json.dumps(schema, ensure_ascii=False)
        return client.models.generate_content(model=model, contents=prompt, config=cfg)

    use_schema = True
    last_err: Exception | None = None
    for attempt in range(6):
        try:
            resp = call(use_schema)
            if not resp.text:
                raise RuntimeError(f"空の応答でした(finish_reason={resp.candidates[0].finish_reason if resp.candidates else '?'})")
            u = resp.usage_metadata
            if u:
                log.info("LLM usage: in=%s out=%s", u.prompt_token_count, u.candidates_token_count)
            return _parse_json(resp.text)
        except errors.ClientError as ex:
            last_err = ex
            if ex.code == 429:  # 無料枠の毎分上限。少し待って再試行
                wait = 20 * (attempt + 1)
                log.warning("Gemini の利用上限(429)。%d秒待って再試行します", wait)
                time.sleep(wait)
            elif ex.code == 400 and use_schema:
                log.warning("スキーマ指定が受け付けられなかったため、プロンプトでの指定に切り替えます: %s", ex)
                use_schema = False
            else:
                raise
        except errors.ServerError as ex:  # 503 混雑など
            last_err = ex
            time.sleep(15 * (attempt + 1))
        except json.JSONDecodeError as ex:
            last_err = ex
            log.warning("JSON の解析に失敗。再試行します")
    raise RuntimeError(f"Gemini の呼び出しに失敗しました: {last_err}")


# ---------------- Anthropic Claude(有料API) ----------------
def _ask_anthropic(model: str, system: str, user: str, schema: dict, max_tokens: int) -> dict:
    import anthropic

    if "anthropic" not in _clients:
        _clients["anthropic"] = anthropic.Anthropic(max_retries=4)
    with _clients["anthropic"].beta.messages.stream(
        model=model,
        max_tokens=max_tokens,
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
    log.info("LLM usage: in=%s out=%s", msg.usage.input_tokens, msg.usage.output_tokens)
    return json.loads("".join(b.text for b in msg.content if b.type == "text"))

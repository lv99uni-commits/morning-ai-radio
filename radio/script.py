"""台本生成(掛け合い)とファクトチェック。"""
from __future__ import annotations

import json
import logging
import re

from . import llm
from .config import program_segments

log = logging.getLogger(__name__)
WEEKDAYS_JA = "月火水木金土日"

SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "lines": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "speaker": {"type": "string"},
                                "text": {"type": "string"},
                                "news_break_before": {"type": "boolean"},
                            },
                            "required": ["speaker", "text", "news_break_before"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["id", "title", "lines"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["segments"],
    "additionalProperties": False,
}


def _articles_block(items: list[dict]) -> str:
    out = []
    for i, a in enumerate(items, 1):
        rel = "".join(f"\n   関連: {r['source_name']} {r['title']}" for r in a.get("related", []))
        out.append(f"[{i}] {a['title']}\n   出典: {a['source_name']}({a['language']}) 公開: {a['published']}\n   概要: {a['summary']}{rel}")
    return "\n".join(out)


def build_prompt(cfg: dict, items: list[dict], recent_titles: list[str]) -> tuple[str, str]:
    p = cfg["program"]
    sc = cfg["script"]
    rt = cfg["_runtime"]
    d = rt["date"]
    segs = program_segments(cfg)
    total_min = sum(float(s.get("minutes", 0)) for s in segs)
    target = float(p["target_duration_min"])
    cpm = int(p["speaking_rate_cpm"])
    hosts = p["hosts"] if sc.get("format") == "dialogue" else p["hosts"][:1]
    host_lines = "\n".join(f"- speaker=\"{h['id']}\" {h['name']}: {h['role']}" for h in hosts)
    seg_lines = []
    for s in segs:
        chars = round(float(s.get("minutes", 0)) / total_min * target * cpm)
        extra = f" 最大{s['max_items']}本。" if s.get("max_items") else ""
        seg_lines.append(f"- id=\"{s['id']}\" 約{chars}文字。{s['description']}。{extra}")
    gloss = "、".join(f"{k}→{v}" for k, v in sc.get("glossary", {}).items())
    rules = "\n".join(f"- {r}" for r in p["style"]["rules"])
    ctx = "\n".join(f"- {c}" for c in cfg["interests"]["personal_context"])

    system = f"""あなたはラジオ番組「{p['title']}」の放送作家です。日本語で、そのまま音声合成で読み上げる台本を書きます。
トーン: {p['style']['tone']}
聞き方: 車の運転中に耳だけで聞く。画面は見ない。

出演者:
{host_lines}

話し方のルール:
{rules}
- 英語の固有名詞は必ずカタカナで書く(例: {gloss})。アルファベットは極力使わない
- 1つのセリフは長くても80文字程度。読み上げやすい短文で
- 記号(括弧、矢印、スラッシュ、絵文字)は使わない
- 元記事に書かれていないことを事実として言わない。推測は「〜かもしれません」とはっきり分ける
{('- 英語の記事は日本語で要約して紹介する' if sc.get('summarize_foreign_articles') else '')}
{sc.get('extra_instructions', '').strip()}

リスナーについて(work_hint などで「あなたにとって」を語るときに使う):
{ctx}
"""
    user = f"""今日は{d.year}年{d.month}月{d.day}日 {WEEKDAYS_JA[d.weekday()]}曜日です。
番組全体で約{target:.0f}分(約{round(target * cpm)}文字)にしてください。

番組構成(この順・このidで segments を作る):
{chr(10).join(seg_lines)}

headlines と deep_dive では、各ニュースの最初のセリフで news_break_before を true にし、「次の話題です」などの合図を入れてください。それ以外は false。
deep_dive は下の記事リストのスコア上位(番号の小さい順)から選んでください。

今日の記事(スコア順):
{_articles_block(items)}

今週これまでに扱った話題(weekly_recap がある場合だけ使う):
{chr(10).join('- ' + t for t in recent_titles) or '(なし)'}
"""
    return system, user


def generate(cfg: dict, items: list[dict], recent_titles: list[str]) -> dict:
    system, user = build_prompt(cfg, items, recent_titles)
    script = llm.ask_json(cfg, system, user, SCRIPT_SCHEMA)
    p = cfg["program"]
    target_chars = float(p["target_duration_min"]) * int(p["speaking_rate_cpm"])
    low = (float(p["target_duration_min"]) - float(p.get("tolerance_min", 2))) * int(p["speaking_rate_cpm"])
    for _ in range(2):  # 短すぎたら肉付けを頼む(最大2回)
        n = spoken_chars(script)
        if n >= low:
            break
        log.info("台本が短いため加筆します: %d 文字 → 目標 %d 文字", n, target_chars)
        script = expand(cfg, script, items, n, int(target_chars))
    if cfg["script"].get("fact_check", {}).get("enabled"):
        script = fact_check(cfg, script, items)
    return script


def spoken_chars(script: dict) -> int:
    return sum(len(ln["text"]) for s in script["segments"] for ln in s["lines"])


def expand(cfg: dict, script: dict, items: list[dict], now: int, target: int) -> dict:
    user = f"""次のラジオ台本は {now} 文字で、目標の約 {target} 文字に足りません。
同じ構成・同じ話者・同じルールのまま、約 {target} 文字になるよう加筆してください。
- 特に deep_dive と work_hint を厚くする(背景、なぜ重要か、リスナーの仕事でどう使えるか、聞き役の素朴な疑問)
- 元記事に無い事実は足さない。推測は推測とわかる言い方で
- 既存の良いセリフは残す
台本全体を同じ形式で返してください。

元記事:
{_articles_block(items)}

台本:
{json.dumps(script, ensure_ascii=False)}
"""
    return llm.ask_json(cfg, "あなたはラジオ番組の放送作家です。", user, SCRIPT_SCHEMA)


def fact_check(cfg: dict, script: dict, items: list[dict]) -> dict:
    user = f"""次のラジオ台本を、元記事の情報と突き合わせてチェックしてください。
- 元記事と食い違う事実、記事に無い断定、数字の誤りを直す
- 推測が事実のように語られていたら「〜かもしれません」等に直す
- 問題のない箇所は一字一句そのまま残す。構成・長さ・話者は変えない
修正後の台本全体を同じ形式で返してください。

元記事:
{_articles_block(items)}

台本:
{json.dumps(script, ensure_ascii=False)}
"""
    return llm.ask_json(cfg, "あなたはニュース番組の校閲担当です。", user, SCRIPT_SCHEMA)


def apply_glossary(cfg: dict, text: str) -> str:
    gl = cfg["script"].get("glossary", {})
    for k in sorted(gl, key=len, reverse=True):
        text = re.sub(rf"(?<![A-Za-z]){re.escape(k)}(?![A-Za-z])", gl[k], text)
    text = re.sub(r"https?://\S+", "", text)  # URL は読まない
    return text


def to_text(cfg: dict, script: dict) -> str:
    names = {h["id"]: h["name"] for h in cfg["program"]["hosts"]}
    out = []
    for s in script["segments"]:
        out.append(f"\n■ {s['title']}")
        for ln in s["lines"]:
            if ln.get("news_break_before"):
                out.append("")
            out.append(f"{names.get(ln['speaker'], ln['speaker'])}: {ln['text']}")
    return "\n".join(out).strip() + "\n"

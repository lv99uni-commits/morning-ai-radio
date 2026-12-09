"""記事のスコアリング・重複除去・多様性を考慮した選定。"""
from __future__ import annotations

import datetime as dt
import difflib
import json
import logging
from pathlib import Path

from . import llm

log = logging.getLogger(__name__)
HISTORY = Path("data/history.json")
OTHER_TOPIC_WEIGHT = 3  # どのキーワードにも当たらない記事の分野重み


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def match_topics(cfg: dict, a: dict) -> tuple[str, float]:
    text = (a["title"] + " " + a["summary"]).lower()
    best_id, best_w = "other", OTHER_TOPIC_WEIGHT
    for t in cfg["interests"]["topics"]:
        if t.get("weight", 0) <= 0:
            continue
        if any(k.lower() in text for k in t["keywords"]) and t["weight"] > best_w:
            best_id, best_w = t["id"], t["weight"]
    for b in cfg["_runtime"]["boosts"]:
        if any(k.lower() in text for k in b["keywords"]):
            best_w += b.get("add_weight", 0)
    return best_id, min(best_w, 10) / 10


def load_history(days: int, today: dt.date) -> list[dict]:
    if not HISTORY.exists():
        return []
    hist = json.loads(HISTORY.read_text(encoding="utf-8"))
    cutoff = (today - dt.timedelta(days=days)).isoformat()
    return [h for h in hist if h["date"] >= cutoff and h["date"] < today.isoformat()]


def save_history(items: list[dict], today: dt.date, keep_days: int = 30) -> None:
    hist = json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else []
    hist = [h for h in hist if h["date"] != today.isoformat()]
    hist += [{"date": today.isoformat(), "title": a["title"], "url": a["url"]} for a in items]
    cutoff = (today - dt.timedelta(days=keep_days)).isoformat()
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps([h for h in hist if h["date"] >= cutoff], ensure_ascii=False, indent=1), encoding="utf-8")


def dedupe(articles: list[dict], threshold: float) -> list[dict]:
    kept: list[dict] = []
    for a in sorted(articles, key=lambda x: -x["pre_score"]):
        dup = next((k for k in kept if _similar(k["title"], a["title"]) >= threshold), None)
        if dup:
            dup.setdefault("related", []).append({"title": a["title"], "url": a["url"], "source_name": a["source_name"]})
        else:
            kept.append(a)
    return kept


SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "idx": {"type": "integer"},
                    "importance": {"type": "number"},
                    "personal_relevance": {"type": "number"},
                    "is_new_development": {"type": "boolean"},
                },
                "required": ["idx", "importance", "personal_relevance", "is_new_development"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


def llm_score(cfg: dict, cands: list[dict], history: list[dict]) -> None:
    ctx = "\n".join(f"- {c}" for c in cfg["interests"]["personal_context"])
    past = "\n".join(f"- {h['date']} {h['title']}" for h in history) or "(なし)"
    lines = [f"[{i}] ({c['source_name']}) {c['title']} — {c['summary'][:200]}" for i, c in enumerate(cands)]
    user = (
        "以下のAI関連ニュース候補を評価してください。\n"
        "importance: AI業界全体にとっての重要度(0〜1)\n"
        f"personal_relevance: 次のリスナーにとっての関連度(0〜1)\n{ctx}\n"
        "is_new_development: 直近の放送で扱った話題と同じなら、新しい続報がある場合だけ true。初出の話題は true。\n\n"
        f"直近の放送で扱った話題:\n{past}\n\n候補:\n" + "\n".join(lines)
    )
    res = llm.ask_json(cfg, "あなたはAIニュース番組のデスクです。全候補を漏れなく評価します。", user, SCORE_SCHEMA, 8000)
    for r in res["items"]:
        if 0 <= r["idx"] < len(cands):
            c = cands[r["idx"]]
            c["importance"] = max(0.0, min(1.0, r["importance"]))
            c["personal_relevance"] = max(0.0, min(1.0, r["personal_relevance"]))
            c["is_new_development"] = r["is_new_development"]


def select(cfg: dict, articles: list[dict], n_items: int, use_llm: bool = True) -> list[dict]:
    sel = cfg["selection"]
    rt = cfg["_runtime"]
    now = dt.datetime.now(dt.timezone.utc)
    hours = sel["monday_lookback_hours"] if rt["date"].weekday() == 0 else sel["lookback_hours"]
    w = sel["scoring"]

    for a in articles:
        a["topic_id"], a["topic_weight"] = match_topics(cfg, a)
        age_h = (now - dt.datetime.fromisoformat(a["published"])).total_seconds() / 3600
        a["freshness"] = max(0.0, 1 - age_h / hours)
        a["pre_score"] = a["topic_weight"] * a["source_weight"] * (0.5 + 0.5 * a["freshness"])

    if sel["dedupe"]["enabled"]:
        articles = dedupe(articles, sel["dedupe"]["similarity_threshold"])
    cands = sorted(articles, key=lambda x: -x["pre_score"])[: sel["max_candidates"]]

    history = load_history(sel["avoid_repeat_days"], rt["date"])
    if use_llm and cands:
        llm_score(cfg, cands, history)
    for c in cands:
        imp = c.get("importance", 0.5)
        rel = c.get("personal_relevance", 0.5)
        c["score"] = c["topic_weight"] * c["source_weight"] * (
            w["freshness"] * c["freshness"] + w["importance_by_llm"] * imp + w["personal_relevance"] * rel
        )
        if c.get("is_new_development") is False:
            c["score"] = 0.0

    picked: list[dict] = []
    per_topic: dict[str, int] = {}
    per_src: dict[str, int] = {}
    div = sel["diversity"]
    for c in sorted(cands, key=lambda x: -x["score"]):
        if c["score"] < sel["min_score"] or len(picked) >= n_items:
            continue
        if per_topic.get(c["topic_id"], 0) >= div["max_items_per_topic"]:
            continue
        if per_src.get(c["source_id"], 0) >= div["max_items_per_source"]:
            continue
        picked.append(c)
        per_topic[c["topic_id"]] = per_topic.get(c["topic_id"], 0) + 1
        per_src[c["source_id"]] = per_src.get(c["source_id"], 0) + 1
    if len(picked) < n_items:
        # 条件が厳しすぎて本数が足りない日は、最低スコアと媒体ごとの上限をゆるめて補充する
        for c in sorted(cands, key=lambda x: -x["score"]):
            if len(picked) >= n_items:
                break
            if c in picked or c["score"] <= 0 or per_topic.get(c["topic_id"], 0) >= div["max_items_per_topic"] + 1:
                continue
            picked.append(c)
            per_topic[c["topic_id"]] = per_topic.get(c["topic_id"], 0) + 1
        log.info("本数不足のため条件をゆるめて補充しました")
    log.info("候補 %d 件 → 選定 %d 件", len(cands), len(picked))
    return picked

"""RSS からニュースを集める。"""
from __future__ import annotations

import calendar
import datetime as dt
import html
import logging
import re

import feedparser
import requests

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (compatible; morning-ai-radio/1.0)"


def _clean(text: str, limit: int = 600) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(re.sub(r"\s+", " ", text)).strip()
    return text[:limit]


def fetch_source(src: dict, since: dt.datetime) -> list[dict]:
    resp = requests.get(src["url"], headers={"User-Agent": UA}, timeout=30)
    resp.raise_for_status()
    feed = feedparser.parse(resp.content)
    items = []
    for e in feed.entries:
        t = e.get("published_parsed") or e.get("updated_parsed")
        if not t:
            continue
        published = dt.datetime.fromtimestamp(calendar.timegm(t), dt.timezone.utc)
        if published < since:
            continue
        items.append({
            "source_id": src["id"],
            "source_name": src["name"],
            "source_weight": float(src.get("weight", 1.0)),
            "language": src.get("language", "ja"),
            "title": _clean(e.get("title", ""), 200),
            "summary": _clean(e.get("summary", "") or e.get("description", "")),
            "url": e.get("link", ""),
            "published": published.isoformat(),
        })
    return items


def collect(cfg: dict) -> list[dict]:
    rt = cfg["_runtime"]
    sel = cfg["selection"]
    hours = sel["monday_lookback_hours"] if rt["date"].weekday() == 0 else sel["lookback_hours"]
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    mute = [k.lower() for k in cfg["interests"].get("mute_keywords") or []]

    articles: list[dict] = []
    for src in cfg["sources"]:
        if not src.get("enabled", True):
            continue
        if src.get("type") != "rss":
            log.warning("source %s: type=%s は未対応のためスキップ", src["id"], src.get("type"))
            continue
        try:
            got = fetch_source(src, since)
            log.info("source %s: %d 件", src["id"], len(got))
            articles += got
        except Exception as ex:  # 1ソースの失敗で全体を止めない
            log.warning("source %s の取得に失敗: %s", src["id"], ex)

    def muted(a):
        text = (a["title"] + " " + a["summary"]).lower()
        return any(m in text for m in mute)

    return [a for a in articles if not muted(a)]

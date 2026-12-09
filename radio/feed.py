"""自分専用ポッドキャストの RSS(feed.xml)を作る。"""
from __future__ import annotations

import datetime as dt
import email.utils
import html
import json
import os
from pathlib import Path
from xml.sax.saxutils import escape


def base_url(cfg: dict) -> str:
    url = cfg["delivery"]["private_podcast"].get("base_url") or os.environ.get("FEED_BASE_URL", "")
    if not url:
        raise RuntimeError("配信URLが未設定です。delivery.private_podcast.base_url か環境変数 FEED_BASE_URL を設定してください")
    return url.rstrip("/")


def write_episode_meta(site: Path, meta: dict) -> None:
    (site / "episodes").mkdir(parents=True, exist_ok=True)
    (site / "episodes" / f"{meta['date']}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def prune(site: Path, keep_days: int, today: dt.date) -> None:
    cutoff = (today - dt.timedelta(days=keep_days)).isoformat()
    for f in (site / "episodes").glob("*"):
        if f.name[:10] < cutoff:
            f.unlink()


def build_feed(cfg: dict, site: Path) -> Path:
    pp = cfg["delivery"]["private_podcast"]
    url = base_url(cfg)
    metas = sorted((json.loads(p.read_text(encoding="utf-8")) for p in (site / "episodes").glob("*.json")),
                   key=lambda m: m["date"], reverse=True)
    items = []
    for m in metas:
        notes = ""
        if cfg["output"].get("show_notes"):
            notes = "<p>今日紹介したニュース</p><ul>" + "".join(
                f'<li><a href="{html.escape(a["url"])}">{html.escape(a["title"])}</a>({html.escape(a["source_name"])})</li>'
                for a in m["articles"]) + "</ul>"
        d = dt.datetime.fromisoformat(m["published"])
        items.append(f"""  <item>
    <title>{escape(m['title'])}</title>
    <guid isPermaLink="false">{escape(m['date'])}</guid>
    <pubDate>{email.utils.format_datetime(d)}</pubDate>
    <enclosure url="{url}/episodes/{escape(m['file'])}" length="{m['bytes']}" type="audio/mpeg"/>
    <itunes:duration>{m['duration_sec']}</itunes:duration>
    <description><![CDATA[{notes}]]></description>
  </item>""")
    block = "\n  <itunes:block>Yes</itunes:block>" if pp.get("unlisted") else ""
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
<channel>
  <title>{escape(pp['feed_title'])}</title>
  <link>{url}/</link>
  <language>ja</language>
  <description>毎朝のAIニュースを通勤時間に。個人用の自動生成番組です。</description>
  <itunes:author>AIラジオ</itunes:author>
  <itunes:explicit>false</itunes:explicit>
  <itunes:category text="Technology"/>{block}
{chr(10).join(items)}
</channel>
</rss>
"""
    out = site / pp.get("feed_url_path", "feed.xml")
    out.write_text(xml, encoding="utf-8")
    if pp.get("unlisted"):
        (site / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
        (site / "index.html").write_text('<!doctype html><meta name="robots" content="noindex"><title>.</title>', encoding="utf-8")
    (site / ".nojekyll").write_text("", encoding="utf-8")
    return out

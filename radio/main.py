"""毎朝の実行エントリポイント: 収集 → 選定 → 台本 → 音声 → フィード。

例:
  python -m radio.main                       # 今日の番組を作る
  python -m radio.main --profile short       # 短縮版
  python -m radio.main --script-json x.json  # 既存の台本から音声だけ作る
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import shutil
import sys
from pathlib import Path

from . import audio, collect, feed, script, select
from .config import load_config, program_segments

log = logging.getLogger("radio")


def is_off_day(d: dt.date) -> bool:
    if d.weekday() >= 5:
        return True
    try:
        import jpholiday
        return jpholiday.is_holiday(d)
    except ImportError:
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/morning-ai-radio.yaml")
    ap.add_argument("--date", help="YYYY-MM-DD(既定: 今日)")
    ap.add_argument("--profile", help="profiles の名前で固定(例: short)")
    ap.add_argument("--site-dir", default="site", help="配信用ファイルの出力先(GitHub Pages の中身)")
    ap.add_argument("--script-json", help="台本JSONを指定すると収集・台本生成をスキップ")
    ap.add_argument("--articles-json", help="記事一覧JSON(--script-json と併用してショーノートに使う)")
    ap.add_argument("--skip-audio", action="store_true", help="台本だけ作る")
    ap.add_argument("--no-feed", action="store_true", help="feed.xml を更新しない")
    ap.add_argument("--force", action="store_true", help="土日祝でも実行")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    date = dt.date.fromisoformat(args.date) if args.date else None
    cfg = load_config(args.config, date, args.profile)
    rt = cfg["_runtime"]
    today = rt["date"]
    log.info("日付 %s / プロファイル %s", today, rt["profile"])
    if cfg["schedule"].get("skip_jp_holidays") and is_off_day(today) and not args.force:
        log.info("土日祝のためスキップ")
        return 0

    outdir = Path(cfg["output"]["dir"])
    outdir.mkdir(parents=True, exist_ok=True)
    stem = cfg["output"]["filename"].format(date=today.isoformat()).removesuffix(".mp3")

    if args.script_json:
        scr = json.loads(Path(args.script_json).read_text(encoding="utf-8"))
        items = json.loads(Path(args.articles_json).read_text(encoding="utf-8")) if args.articles_json else []
    else:
        articles = collect.collect(cfg)
        log.info("収集 %d 件", len(articles))
        segs = {s["id"]: s for s in program_segments(cfg)}
        n = max(segs.get("headlines", {}).get("max_items", 5), segs.get("deep_dive", {}).get("max_items", 2))
        items = select.select(cfg, articles, n)
        if not items:
            log.error("紹介できるニュースがありませんでした")
            return 1
        recent = [h["title"] for h in select.load_history(6, today)]
        scr = script.generate(cfg, items, recent)
        (outdir / f"{stem}.json").write_text(json.dumps(scr, ensure_ascii=False, indent=1), encoding="utf-8")
        (outdir / f"{stem}_articles.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")

    text = script.to_text(cfg, scr)
    if cfg["script"].get("save_script_text"):
        (outdir / f"{stem}.txt").write_text(text, encoding="utf-8")
    log.info("台本 %d 文字(目安 %d 文字)", len(text), cfg["program"]["target_duration_min"] * cfg["program"]["speaking_rate_cpm"])
    if args.skip_audio:
        return 0

    title = f"{today.month}月{today.day}日({'月火水木金土日'[today.weekday()]})の{cfg['program']['title']}"
    mp3 = outdir / f"{stem}.mp3"
    info = audio.render(cfg, scr, mp3, title)
    dur_min = info["duration_sec"] / 60
    target = cfg["program"]["target_duration_min"]
    if abs(dur_min - target) > cfg["program"]["tolerance_min"]:
        log.warning("尺が目標から外れています: %.1f分(目標 %d±%d分)", dur_min, target, cfg["program"]["tolerance_min"])

    if not args.no_feed:
        site = Path(args.site_dir)
        (site / "episodes").mkdir(parents=True, exist_ok=True)
        shutil.copy(mp3, site / "episodes" / mp3.name)
        tz = rt["tz"]
        feed.write_episode_meta(site, {
            "date": today.isoformat(), "title": title, "file": mp3.name, "bytes": mp3.stat().st_size,
            "duration_sec": info["duration_sec"],
            "published": dt.datetime.combine(today, dt.time(5, 30), tz).isoformat(),
            "articles": [{"title": a["title"], "url": a["url"], "source_name": a["source_name"]} for a in items],
        })
        feed.prune(site, cfg["output"]["keep_days"], today)
        log.info("フィード更新: %s", feed.build_feed(cfg, site))
    if items:
        select.save_history(items, today)
    return 0


if __name__ == "__main__":
    sys.exit(main())

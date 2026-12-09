"""設定ファイルの読み込みとプロファイル(曜日別上書き)の適用。"""
from __future__ import annotations

import copy
import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _set_dotted(cfg: dict, dotted: str, value) -> None:
    """"program.segments.headlines.max_items" のようなキーで値を上書きする。
    リストの途中は要素の id で辿る。"""
    parts = dotted.split(".")
    node = cfg
    for i, key in enumerate(parts):
        last = i == len(parts) - 1
        if isinstance(node, list):
            match = next((x for x in node if isinstance(x, dict) and x.get("id") == key), None)
            if match is None:
                raise KeyError(f"override {dotted}: id '{key}' が見つかりません")
            if last:
                match.clear()
                match.update(value)
            node = match
            continue
        if last:
            node[key] = copy.deepcopy(value)
        else:
            node = node.setdefault(key, {})


def pick_profile(cfg: dict, today: dt.date) -> str | None:
    active = cfg["project"].get("active_profile", "auto")
    if active and active != "auto":
        return active
    day = DAY_KEYS[today.weekday()]
    for name, prof in (cfg.get("profiles") or {}).items():
        if day in (prof.get("days") or []):
            return name
    return None


def load_config(path: str | Path, today: dt.date | None = None, profile: str | None = None) -> dict:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    tz = ZoneInfo(raw["project"].get("timezone", "Asia/Tokyo"))
    today = today or dt.datetime.now(tz).date()
    if profile:
        raw["project"]["active_profile"] = profile
    cfg = copy.deepcopy(raw)
    name = pick_profile(cfg, today)
    if name:
        if name not in cfg.get("profiles", {}):
            raise KeyError(f"profile '{name}' が profiles にありません")
        for k, v in (cfg["profiles"][name].get("overrides") or {}).items():
            _set_dotted(cfg, k, v)
    cfg["_runtime"] = {"date": today, "profile": name, "tz": tz}

    # 期間限定ブースト: 期限内なら、キーワードに当たる記事へ加点するルールとして保持
    boosts = []
    for b in cfg["interests"].get("temporary_boosts") or []:
        until = b.get("until")
        if isinstance(until, str):
            until = dt.date.fromisoformat(until)
        if until is None or today <= until:
            boosts.append(b)
    cfg["_runtime"]["boosts"] = boosts
    return cfg


def program_segments(cfg: dict) -> list[dict]:
    """放送順のセグメント一覧(extra_segments はクロージング直前に差し込む)。"""
    segs = [s for s in cfg["program"]["segments"] if s.get("enabled", True)]
    extra = [dict(s, enabled=True) for s in cfg["program"].get("extra_segments") or []]
    if extra:
        idx = next((i for i, s in enumerate(segs) if s["id"] == "closing"), len(segs))
        segs = segs[:idx] + extra + segs[idx:]
    return segs

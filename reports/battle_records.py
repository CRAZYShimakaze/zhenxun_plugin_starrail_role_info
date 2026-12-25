"""星铁周期挑战的命令解析与战绩整理。"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any, NamedTuple


BATTLE_COMMAND_PATTERN = (
    r"^\s*(?:查询|查)?(?:星铁|崩铁)?\s*(本期|上期)?\s*"
    r"(混沌回忆|混沌|虚构叙事|虚构|末日幻影|末日|异相仲裁|异相)"
    r"\s*(本期|上期)?\s*$"
)
TITLES = {
    "memory": ("混沌回忆", "MEMORY OF CHAOS"),
    "fiction": ("虚构叙事", "PURE FICTION"),
    "shadow": ("末日幻影", "APOCALYPTIC SHADOW"),
    "peak": ("异相仲裁", "ANOMALY ARBITRATION"),
}
CHARACTERS_PATH = Path(__file__).parents[1] / "res" / "json_data" / "characters.json"


class BattleQuery(NamedTuple):
    kind: str
    schedule_type: int


def parse_battle_command(text: str) -> BattleQuery | None:
    match = re.fullmatch(BATTLE_COMMAND_PATTERN, text)
    if not match:
        return None
    before, name, after = match.groups()
    if before and after and before != after:
        return None
    kinds = {
        "混沌回忆": "memory", "混沌": "memory",
        "虚构叙事": "fiction", "虚构": "fiction",
        "末日幻影": "shadow", "末日": "shadow",
        "异相仲裁": "peak", "异相": "peak",
    }
    return BattleQuery(kinds[name], 2 if (before or after) == "上期" else 1)


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _items(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _integer(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _time(value: Any) -> datetime | None:
    value = _dict(value)
    try:
        return datetime(*(_integer(value[key]) for key in ("year", "month", "day", "hour", "minute")))
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def _date_range(group: dict) -> str:
    start, end = _time(group.get("begin_time")), _time(group.get("end_time"))
    return f"{start:%Y.%m.%d} — {end:%Y.%m.%d}" if start and end else ""


def _ordered_groups(items: list[dict], *, nested: bool = False) -> list[dict]:
    """只按接口的开始时间排序，status 字段不代表实际本期或上期。"""
    def start(item: dict) -> datetime:
        group = _dict(item.get("group")) if nested else item
        return _time(group.get("begin_time")) or datetime.min

    return sorted(items, key=start, reverse=True)


@lru_cache(maxsize=1)
def _characters() -> dict:
    try:
        data = json.loads(CHARACTERS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _avatar(raw: dict) -> dict:
    identity = str(raw.get("id") or "")
    metadata = _dict(_characters().get(identity))
    level = _integer(raw.get("level"))
    rank = _integer(raw.get("rank"), default=-1)
    return {
        "id": identity,
        "name": str(raw.get("name") or metadata.get("name") or (f"角色 {identity}" if identity else "未知角色")),
        "icon": str(raw.get("icon") or ""),
        "level": str(level) if level > 0 else "",
        "rank": str(rank) if 0 <= rank <= 6 else "",
    }


def _team(raw: dict, label: str, *, show_score: bool) -> dict:
    buff = _dict(raw.get("buff"))
    score = raw.get("score")
    return {
        "label": label,
        "score": str(_integer(score)) if show_score and score is not None else "",
        "buff": str(buff.get("name_mi18n") or buff.get("name") or ""),
        "avatars": [_avatar(item) for item in _items(raw.get("avatars"))],
    }


def _regular_levels(kind: str, data: dict) -> list[dict]:
    levels = []
    for floor in _items(data.get("all_floor_detail")):
        teams = []
        for index, label in ((1, "上半"), (2, "下半"), (3, "逐光")):
            node = _dict(floor.get(f"node_{index}"))
            if node:
                teams.append(_team(node, label, show_score=kind in {"fiction", "shadow"}))
        star = _integer(floor.get("star_num")) + _integer(floor.get("extra_star_num"))
        rounds = floor.get("round_num")
        notes = []
        if rounds is not None and kind in {"memory", "fiction"}:
            notes.append(f"{_integer(rounds)} 轮")
        if floor.get("is_fast") is True:
            notes.append("快速通关")
        scores = [_integer(_dict(floor.get(f"node_{i}")).get("score")) for i in (1, 2, 3)]
        if kind in {"fiction", "shadow"} and teams:
            notes.append(f"合计 {sum(scores)} 分")
        levels.append({
            "name": str(floor.get("name") or "挑战关卡"),
            "stars": str(star),
            "note": " · ".join(notes),
            "teams": teams,
        })
    return levels


def _peak_levels(entry: dict) -> list[dict]:
    info = {str(item.get("maze_id")): item for item in _items(entry.get("mob_infos"))}
    records = [(record, info.get(str(record.get("maze_id")), {})) for record in _items(entry.get("mob_records"))]
    boss = _dict(entry.get("boss_record"))
    if boss:
        records.append((boss, _dict(entry.get("boss_info"))))
    levels = []
    for record, detail in records:
        if record.get("has_challenge_record") is False and not record.get("avatars"):
            continue
        name = detail.get("name_mi18n") or detail.get("monster_name") or detail.get("name") or "挑战关卡"
        if record.get("hard_mode") is True and detail.get("hard_mode_name_mi18n"):
            name = detail["hard_mode_name_mi18n"]
        notes = []
        if record.get("round_num") is not None:
            notes.append(f"{_integer(record['round_num'])} 轮")
        if record.get("is_fast") is True:
            notes.append("快速通关")
        if record.get("finish_color_medal") is True:
            notes.append("彩章")
        levels.append({
            "name": str(name),
            "stars": str(_integer(record.get("star_num"))),
            "note": " · ".join(notes),
            "teams": [_team(record, "队伍", show_score=False)],
        })
    return levels


def build_battle_report(
    kind: str, data: dict, *, uid: str, nickname: str, schedule_type: int = 1
) -> dict:
    if kind not in TITLES or schedule_type not in (1, 2):
        raise ValueError("不支持的星铁战绩类型或期数")
    data = _dict(data)
    title, eyebrow = TITLES[kind]
    period = "上期" if schedule_type == 2 else "本期"
    report = {
        "kind": kind, "title": title, "eyebrow": eyebrow,
        "period_label": period, "uid": uid, "nickname": nickname,
        "season_name": "", "date_range": "", "stars": "0", "metrics": [],
        "levels": [], "empty_message": "",
    }
    if kind == "peak":
        records = _items(data.get("challenge_peak_records"))
        if schedule_type == 2 and len(records) >= 2:
            dates = [_time(_dict(item.get("group")).get("begin_time")) for item in records]
            if any(date is None for date in dates) or len(set(dates)) != len(dates):
                report["empty_message"] = "上期异相仲裁的期数无法确认，请稍后重试"
                return report
        records = _ordered_groups(records, nested=True)
        if len(records) < schedule_type:
            report["empty_message"] = f"{period}暂无{title}记录"
            return report
        entry = records[schedule_type - 1]
        group = _dict(entry.get("group"))
        stars = _integer(entry.get("mob_stars")) + _integer(entry.get("boss_stars"))
        report["metrics"] = [
            {"label": "挑战次数", "value": str(_integer(entry.get("battle_num")))},
            {"label": "小怪星数", "value": str(_integer(entry.get("mob_stars")))},
            {"label": "首领星数", "value": str(_integer(entry.get("boss_stars")))},
        ]
        report["levels"] = _peak_levels(entry)
        has_data = entry.get("has_challenge_record") is True or bool(report["levels"])
    else:
        groups = _ordered_groups(_items(data.get("groups")))
        matching = [item for item in groups if data.get("schedule_id") and item.get("schedule_id") == data.get("schedule_id")]
        group = matching[0] if matching else groups[schedule_type - 1] if len(groups) >= schedule_type else {}
        stars = _integer(data.get("star_num")) + _integer(data.get("extra_star_num"))
        report["metrics"] = [
            {"label": "最高关卡", "value": str(data.get("max_floor") or "—")},
            {"label": "挑战次数", "value": str(_integer(data.get("battle_num")))},
        ]
        report["levels"] = _regular_levels(kind, data)
        has_data = data.get("has_data") is True or bool(report["levels"])
    report["season_name"] = str(group.get("name_mi18n") or "")
    report["date_range"] = _date_range(group)
    report["stars"] = str(stars)
    if not has_data:
        report["empty_message"] = f"{period}暂无{title}挑战记录"
    return report

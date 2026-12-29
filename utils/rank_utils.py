from __future__ import annotations

from collections.abc import Callable, Mapping
import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any


RankEntry = dict[str, Any]
DamageCalculator = Callable[[Mapping[str, object]], Mapping[str, tuple[str, ...]] | None]

_PROPERTY_KEYS = (
    "基础生命值",
    "额外生命值",
    "基础攻击力",
    "额外攻击力",
    "基础速度",
    "额外速度",
    "基础暴击率",
    "暴击率",
    "基础暴击伤害",
    "暴击伤害",
)


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(str(value).replace(",", "").rstrip("%"))
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _valid_properties(properties: object) -> tuple[dict[str, float], bool]:
    if not isinstance(properties, Mapping):
        return {}, False
    values: dict[str, float] = {}
    for key in _PROPERTY_KEYS:
        value = _number(properties.get(key))
        if value is None:
            return {}, False
        values[key] = value
    return values, True


def _flat_text(value: float) -> str:
    return f"{int(value):,}"


def _percent_text(value: float) -> str:
    value = math.floor(value * 1000) / 10
    return f"{value:.1f}%"


def select_damage_metric(
    damage: Mapping[str, tuple[str, ...]] | None,
    damage_index: int,
) -> tuple[str, float, float | None] | None:
    """Select a one-based damage row, excluding renderer-only notes."""
    rows = [item for item in (damage or {}).items() if item[0] != "额外说明"]
    if damage_index < 1 or damage_index > len(rows):
        return None
    title, values = rows[damage_index - 1]
    # Miao ``type: text`` rows are explanatory output, not damage metrics.
    if getattr(values, "is_text", False):
        return None
    if not values or (expected := _number(values[0])) is None:
        return None
    critical = _number(values[1]) if len(values) > 1 else None
    return title, expected, critical


def _rank_level(role_data: Mapping[str, object]) -> int | None:
    ranks = role_data.get("星魂")
    return len(ranks) if isinstance(ranks, list) else None


def build_rank_entry(
    uid: str,
    nickname: str,
    role_data: Mapping[str, object],
) -> RankEntry | None:
    """Convert one cached Star Rail role into the renderer's rank shape."""
    properties, valid = _valid_properties(role_data.get("属性"))
    if not valid:
        return None
    value = _number(role_data.get("评分"))
    if value is None:
        return None

    rows = [
        (
            "生命值",
            _flat_text(properties["基础生命值"] + properties["额外生命值"]),
        ),
        (
            "攻击力",
            _flat_text(properties["基础攻击力"] + properties["额外攻击力"]),
        ),
        (
            "速度",
            _flat_text(properties["基础速度"] + properties["额外速度"]),
        ),
        (
            "暴击率",
            _percent_text(properties["基础暴击率"] + properties["暴击率"]),
        ),
        (
            "暴击伤害",
            _percent_text(
                properties["基础暴击伤害"] + properties["暴击伤害"]
            ),
        ),
    ]

    light_cone = role_data.get("光锥")
    weapon: dict[str, object] = {}
    if isinstance(light_cone, Mapping):
        weapon = {
            "星级": light_cone.get("星级", 1),
            "图标": (
                light_cone.get("图标", "")
                if isinstance(light_cone.get("图标", ""), str)
                else ""
            ),
        }
        if "精炼等级" in light_cone:
            weapon["精炼等级"] = light_cone["精炼等级"]

    return {
        "uid": uid,
        "nickname": nickname,
        "rank": _rank_level(role_data),
        "exCons": bool(role_data.get("exCons")),
        "value": value,
        "rows": rows,
        "weapon": weapon,
    }


def _read_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=4096)
def _score_entries(path, version, eligible):
    # Cache only compact leaderboard fields; a changed player file gets a new key.
    payload = _read_object(path)
    roles = payload.get("角色")
    if not isinstance(roles, dict):
        return {}
    player = payload.get("玩家信息")
    nickname = player.get("昵称") if isinstance(player, dict) else None
    if not isinstance(nickname, str) or not nickname.strip() or nickname == "unknown":
        nickname = "无昵称"
    entries = {}
    for name, role in roles.items():
        try:
            if not isinstance(role, dict) or not eligible(role):
                continue
            entry = build_rank_entry(path.stem, nickname, role)
            if entry and entry["value"] >= 0:
                entry["value"] = round(entry["value"], 2)
                entries[name] = entry
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return entries


def _candidates(directory, role_name, eligible):
    for path in Path(directory).glob("*.json"):
        if not path.stem.isascii() or not path.stem.isdecimal():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        version = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        entry = _score_entries(path, version, eligible).get(role_name)
        if entry:
            yield path, version, entry


@lru_cache(maxsize=4096)
def _damage_table(path, version, role_name, calculator):
    roles = _read_object(path).get("角色")
    role = roles.get(role_name) if isinstance(roles, dict) else None
    if not isinstance(role, dict):
        return None
    return calculator(role)


def _damage_candidates(directory, role_name, eligible, calculator, rank_filter):
    for path, version, entry in _candidates(directory, role_name, eligible):
        if rank_filter is not None and entry["rank"] != rank_filter:
            continue
        try:
            result = _damage_table(path, version, role_name, calculator)
        except Exception:
            # A failed calculation for one player must not discard the whole board.
            continue
        if isinstance(result, Mapping):
            yield entry, result


def collect_damage_titles(directory, role_name, calculator, *, eligible, rank_filter=None):
    for _, damage in _damage_candidates(directory, role_name, eligible, calculator, rank_filter):
        titles = [str(title) for title in damage if title != "额外说明"]
        if titles:
            return titles
    return []


def collect_role_rank_entries(
    directory: str | Path,
    role_name: str,
    *,
    eligible: Callable[[dict], bool],
    damage_calculator: DamageCalculator | None = None,
    damage_index: int | None = None,
    rank_filter: int | None = None,
) -> list[RankEntry]:
    if damage_index is None:
        entries = [row.copy() for _, _, row in _candidates(directory, role_name, eligible)]
    elif damage_calculator is None:
        return []
    else:
        entries = []
        for row, damage in _damage_candidates(
            directory, role_name, eligible, damage_calculator, rank_filter
        ):
            metric = select_damage_metric(damage, damage_index)
            if metric is None:
                continue
            title, value, _ = metric
            entries.append(dict(row, value=value, damage_title=title))
    entries.sort(key=lambda row: (-row["value"], row["uid"]))
    for index, row in enumerate(entries, 1):
        if index == 1 or row["value"] != entries[index - 2]["value"]:
            position = index
        row["position"] = position
    return entries


def find_own_entry(entries, directory, user_id):
    uid = _read_object(Path(directory) / "qq2uid.json").get(str(user_id))
    if uid:
        uid = str(uid).strip()
        return next((row for row in entries if row["uid"] == uid), None)
    return None

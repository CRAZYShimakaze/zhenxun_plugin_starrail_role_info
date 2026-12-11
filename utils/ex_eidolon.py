"""Normalize the extra eidolon returned by Star Rail panel APIs."""

from collections.abc import Mapping


_EX_POINT_IDS = {"1204": "120401", "1213": "121301", "1308": "130801"}


def extra_eidolon(data: Mapping, role_id: str) -> int:
    """Read explicit API fields, falling back to the character's special node."""
    for key in ("exCons", "ex_rank", "extra_rank", "ex_cons"):
        try:
            if int(data.get(key) or 0) > 0:
                return int(data[key])
        except (TypeError, ValueError):
            continue
    for key in ("exRankList", "exRankIdList", "ex_rank_list", "ex_ranks"):
        value = data.get(key)
        if isinstance(value, (list, dict)) and value:
            return len(value)

    point_id = _EX_POINT_IDS.get(str(role_id))
    if not point_id:
        return 0
    for key in ("skillTreeList", "skills"):
        skills = data.get(key)
        if not isinstance(skills, list):
            continue
        for skill in skills:
            if not isinstance(skill, Mapping):
                continue
            if str(skill.get("pointId", skill.get("point_id", ""))) != point_id:
                continue
            if skill.get("is_activated") is False:
                continue
            try:
                if "level" in skill and int(skill["level"] or 0) <= 0:
                    continue
            except (TypeError, ValueError):
                continue
            return 1
    return 0


def is_extra_eidolon_point(role_id: str, point_id: object) -> bool:
    return _EX_POINT_IDS.get(str(role_id)) == str(point_id)

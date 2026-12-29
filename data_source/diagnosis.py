"""星铁角色诊断：只读取角色与玩家缓存，不修改面板或发起网络请求。"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy

from ..utils.artifact_utils import (
    check_effective,
    get_artifact_score,
    get_relic_upgrade_count,
    get_upgrade_count_mark,
)
from ..utils.card_utils import relic_sets, role_score
from .sr_damage import get_role_dmg_status

_SLOTS = ("HEAD", "HAND", "BODY", "FOOT", "NECK", "OBJECT")
_SLOT_NAMES = ("头部", "手部", "躯干", "脚部", "位面球", "连结绳")
_FLAT = {"生命值", "攻击力", "防御力", "速度"}
_ELEMENTS = {
    "Physical": "物理伤害加成",
    "Fire": "火元素伤害加成",
    "Ice": "冰元素伤害加成",
    "Thunder": "雷元素伤害加成",
    "Lightning": "雷元素伤害加成",
    "Wind": "风元素伤害加成",
    "Quantum": "量子伤害加成",
    "Imaginary": "虚数伤害加成",
}
# 五星遗器副词条的最低一档，数值取自本插件 relic_sub_affixes.json。
_ROLLS = {
    "暴击率": 0.02592,
    "暴击伤害": 0.05184,
    "击破特攻": 0.05184,
    "百分比攻击力": 0.03456,
    "百分比生命值": 0.03456,
    "百分比防御力": 0.0432,
    "速度": 2.0,
    "效果命中": 0.03456,
    "效果抵抗": 0.03456,
}
_ALIASES = {
    "百分比攻击力": "atk",
    "百分比生命值": "hp",
    "百分比防御力": "def",
    "速度": "speed",
    "暴击率": "cpct",
    "暴击伤害": "cdmg",
    "击破特攻": "stance",
    "效果命中": "effPct",
    "效果抵抗": "effDef",
}
_SKILL_CAPS = {"普攻": 6, "战技": 10, "终结技": 10, "天赋": 10, "欢愉技": 10}
_RANK_COMMENTS = {
    "MAX": "保留",
    "ACE": "保留",
    "SSS": "保留",
    "SS": "可优化",
    "S": "可优化",
    "A": "可替换",
    "B": "可替换",
    "C": "优先换",
    "D": "优先换",
}


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _fmt(value, percent=False):
    if percent:
        return f"{value * 100:.2f}%".replace(".00%", "%")
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _main_text(item, *, level_text=True):
    main = item.get("主属性")
    main = main if isinstance(main, Mapping) else {}
    name = str(main.get("属性名") or "主词条未知")
    value = _number(main.get("属性值"))
    level = _number(item.get("等级"))
    text = name if value is None else f"{name} {_fmt(value, name not in _FLAT)}"
    return f"{text} +{int(level)}" if level_text and level is not None else text


def _wrong_element(item, role):
    main = item.get("主属性")
    name = main.get("属性名", "") if isinstance(main, Mapping) else ""
    expected = _ELEMENTS.get(role.get("元素"))
    return bool(
        expected and isinstance(name, str) and "伤害加成" in name and name != expected
    )


def _affix_name(name):
    if not isinstance(name, str):
        return ""
    name = name.strip()
    if name.endswith("百分比"):
        name = "百分比" + name.removesuffix("百分比")
    return name


def _substats(piece, weights):
    entries = piece.get("词条") if piece else None
    if not isinstance(entries, list):
        return []
    rows = []
    for entry in entries[:4]:
        if not isinstance(entry, Mapping):
            continue
        name = _affix_name(entry.get("属性名"))
        value = _number(entry.get("属性值"))
        if not name or value is None:
            continue
        amount = (
            str(math.floor(value))
            if name in _FLAT
            else f"{math.floor(value * 1000) / 10:g}%"
        )
        sub = {**entry, "属性名": name, "属性值": value}
        mark = get_upgrade_count_mark(get_relic_upgrade_count(piece, sub))
        rows.append((name, amount, not weights or check_effective(name, weights), mark))
    return rows


def _affix_conflict(item):
    main, subs = item.get("主属性"), item.get("词条")
    if not isinstance(main, Mapping) or not isinstance(subs, list):
        return False
    main_name = _affix_name(main.get("属性名"))
    return bool(
        main_name
        and any(
            isinstance(sub, Mapping) and _affix_name(sub.get("属性名")) == main_name
            for sub in subs
        )
    )


def _relic_score(item, role, weights, index):
    """不可解析的遗器返回 None；不把未知评分当成零分。"""
    if not isinstance(item, dict) or not isinstance(item.get("主属性"), dict):
        return None
    if (
        _number(item.get("等级")) is None
        or not isinstance(item.get("词条"), list)
        or not _affix_name(item["主属性"].get("属性名"))
        or _number(item["主属性"].get("属性值")) is None
        or _affix_conflict(item)
    ):
        return None
    if any(
        not isinstance(s, dict) or _number(s.get("属性值")) is None
        for s in item["词条"]
    ):
        return None
    try:
        rank, value, _ = get_artifact_score(weights, item, role, index)
        value = _number(value)
        return (str(rank), value) if value is not None and value >= 0 else None
    except (
        KeyError,
        TypeError,
        ValueError,
        IndexError,
        ArithmeticError,
        AttributeError,
    ):
        return None


def _suit_rows(items):
    counts = Counter(
        str(item.get("所属套装")) for item in items if item.get("所属套装") is not None
    )
    parts = []
    for key, count in sorted(counts.items(), key=lambda entry: (-entry[1], entry[0])):
        if count < 2:
            continue
        metadata = relic_sets.get(key, {})
        name = metadata.get("name", key) if isinstance(metadata, Mapping) else key
        parts.append((key, f"{name}{count}件"))
    return parts or [(None, "未成套或数据不足")]


def _stats(role, weights):
    props = role.get("属性")
    if not isinstance(props, Mapping):
        return []
    priorities = {}
    for key, weight in weights.items():
        weight = _number(weight)
        name = key.removeprefix("百分比")
        if weight is not None and weight > 0:
            priorities[name] = max(priorities.get(name, 0), weight)
    for name in ("速度", "暴击率", "暴击伤害", "生命值", "攻击力", "防御力"):
        priorities.setdefault(name, 1)
    result = []
    for name in sorted(priorities, key=lambda key: -priorities[key]):
        if name in _FLAT:
            base, extra = (
                _number(props.get(f"基础{name}")),
                _number(props.get(f"额外{name}")),
            )
            if base is None or extra is None:
                continue
            value = base + extra
        elif name in {"暴击率", "暴击伤害"}:
            base, extra = _number(props.get(f"基础{name}")), _number(props.get(name))
            if base is None or extra is None:
                continue
            value = base + extra
        else:
            value = _number(props.get(name))
            if value is None:
                continue
            if name == "能量恢复效率":
                value += 1
        result.append((name, _fmt(value, name not in _FLAT)))
        if len(result) == 6:
            break
    return result


def _metric(result):
    if result.get("status") != "success":
        return None
    damage = result.get("damage")
    if not isinstance(damage, Mapping):
        return None
    for title, values in damage.items():
        if title == "额外说明" or not values or getattr(values, "is_text", False):
            continue
        raw = str(values[0]).replace(",", "").strip()
        if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", raw):
            continue
        value = _number(raw)
        if value is not None:
            return str(title), value, len(values) > 1
    return None


def _simulate(role, name, amount):
    """在副本中增加一条副词条；不猜测混合格式或缺失的面板属性。"""
    props = role.get("属性")
    if not isinstance(props, dict) or _ALIASES[name] in props:
        return None
    clone = deepcopy(role)
    target = clone["属性"]
    if name.startswith("百分比"):
        kind = name.removeprefix("百分比")
        base = _number(target.get(f"基础{kind}"))
        extra = _number(target.get(f"额外{kind}"))
        if base is None or extra is None or base <= 0:
            return None
        target[f"额外{kind}"] = extra + base * amount
    else:
        key = "额外速度" if name == "速度" else name
        current = _number(target.get(key))
        if current is None:
            return None
        target[key] = current + amount
    return clone


def _damage_and_skills(role, weights, skills):
    """至多 8 次引擎调用：基准、3 个副词条和 4 个技能等级。"""
    if not isinstance(role.get("光锥"), dict) or not role["光锥"].get("名称"):
        return [], None, None
    try:
        base = _metric(get_role_dmg_status(role, default_only=True))
    except Exception:
        return [], None, None
    if not base:
        return [], None, None
    title, value, _ = base
    result = [base]
    if value <= 0:
        return result, None, None

    choices = sorted(
        (name for name in _ROLLS if (_number(weights.get(name)) or 0) > 0),
        key=lambda name: -(_number(weights.get(name)) or 0),
    )
    best_roll = None
    for name in choices[:3]:
        clone = _simulate(role, name, _ROLLS[name])
        if clone is None:
            continue
        try:
            changed = _metric(get_role_dmg_status(clone, default_only=True))
        except Exception:
            continue
        if changed and changed[0] == title:
            gain = (changed[1] / value - 1) * 100
            amount = _fmt(_ROLLS[name], name != "速度")
            result.append((name, amount, gain))
            if gain > 0 and (best_roll is None or gain > best_roll[2]):
                best_roll = (name, amount, gain)

    best_skill = None
    if "talent" not in role and isinstance(role.get("行迹"), list):
        candidates = [
            s for s in skills if s[0] in _SKILL_CAPS and s[1] < _SKILL_CAPS[s[0]]
        ]
        for name, level in candidates[:4]:
            clone = deepcopy(role)
            for row in clone["行迹"]:
                if isinstance(row, dict) and row.get("名称") == name:
                    row["等级"] = level + 1
                    break
            try:
                changed = _metric(get_role_dmg_status(clone, default_only=True))
            except Exception:
                continue
            if changed and changed[0] == title and changed[1] > value:
                gain = (changed[1] / value - 1) * 100
                if best_skill is None or gain > best_skill[2]:
                    best_skill = (name, level, gain)
    return result[:4], best_skill, best_roll


def diagnose(role: dict, player) -> dict:
    """同步生成诊断；评分和模拟均只读取快照，适合在工作线程调用。"""
    role = deepcopy(role) if isinstance(role, dict) else {}
    name = str(role.get("名称") or "未知角色")
    known_weights = role_score.get("权重", {}).get(name)
    weights = known_weights if isinstance(known_weights, dict) and known_weights else {}
    level = _number(role.get("等级"))
    cone = role.get("光锥") if isinstance(role.get("光锥"), dict) else None
    cone_level = _number(cone.get("等级")) if cone else None
    cone_name = str(cone.get("名称") or "") if cone is not None else ""
    skills = []
    for item in role.get("行迹", []) if isinstance(role.get("行迹"), list) else []:
        if not isinstance(item, dict):
            continue
        skill_name, skill_level = item.get("名称"), _number(item.get("等级"))
        if skill_name in _SKILL_CAPS and skill_level is not None and skill_level >= 1:
            skills.append((skill_name, int(skill_level)))
    skill_map = dict(skills)
    core_skills = ("普攻", "战技", "终结技", "天赋")
    skills_complete = all(key in skill_map for key in core_skills)

    raw_items = role.get("遗器")
    equipped = {}
    valid_slots = isinstance(raw_items, list)
    for item in raw_items if isinstance(raw_items, list) else []:
        slot = item.get("部位") if isinstance(item, dict) else None
        if slot not in _SLOTS or slot in equipped:
            valid_slots = False
            continue
        equipped[slot] = item
    pieces, scores = [], {}
    priorities, underleveled = [], []
    for index, slot in enumerate(_SLOTS):
        item = equipped.get(slot)
        if not item:
            pieces.append((_SLOT_NAMES[index], "未装备", "--", "待补齐"))
            continue
        scored = _relic_score(item, role, weights, index) if weights else None
        if scored:
            scores[slot] = scored[1]
        main = item.get("主属性", {})
        main_name = main.get("属性名", "") if isinstance(main, dict) else ""
        key = (
            "伤害加成"
            if isinstance(main_name, str) and "伤害加成" in main_name
            else main_name
        )
        if _affix_conflict(item):
            comment = "词条冲突"
        elif _wrong_element(item, role):
            comment = "元素不符"
            priorities.append(
                (
                    95,
                    f"{_SLOT_NAMES[index]}主词条与角色元素不符，优先更换匹配元素或角色需求的主词条。",
                )
            )
        elif index >= 2 and weights and not (_number(weights.get(key)) or 0):
            comment = "查主词条"
            priorities.append(
                (
                    75,
                    f"检查{_SLOT_NAMES[index]}的{main_name}主词条，优先比较角色权重较高的主词条。",
                )
            )
        elif (
            _number(item.get("等级")) is not None
            and _number(item.get("星级")) is not None
            and _number(item.get("等级")) < min(15, _number(item.get("星级")) * 3)
        ):
            item_level = int(_number(item.get("等级")))
            max_level = int(min(15, _number(item.get("星级")) * 3))
            comment = "未满级"
            underleveled.append((item_level / max_level, index, item_level, max_level))
        else:
            comment = (
                _RANK_COMMENTS.get(scored[0], "按评级比较") if scored else "待核对"
            )
        pieces.append(
            (
                _SLOT_NAMES[index],
                _main_text(item, level_text=False),
                f"{scored[0]}-{scored[1]:.1f}" if scored else "无法评分",
                comment,
            )
        )

    missing = len(_SLOTS) - len(equipped)
    if missing:
        names = "、".join(
            _SLOT_NAMES[i] for i, slot in enumerate(_SLOTS) if slot not in equipped
        )
        priorities.append((100, f"先补齐{name}的遗器：{names}；再检查套装效果。"))
    if not valid_slots:
        priorities.append((80, "遗器部位数据缺失或重复，需重新获取该角色的装备数据。"))
    if weights and valid_slots and len(scores) < len(equipped):
        invalid_names = "、".join(
            _SLOT_NAMES[i]
            for i, slot in enumerate(_SLOTS)
            if slot in equipped and slot not in scores
        )
        priorities.append(
            (65, f"{invalid_names}的主副词条无法评分，请核对该部位缓存数据。")
        )
    if underleveled:
        _, index, item_level, max_level = min(underleveled)
        priorities.append(
            (
                55,
                f"确认主副词条适合后，可将{_SLOT_NAMES[index]}从+{item_level}提升至+{max_level}。",
            )
        )
    if level is not None and 0 < level < 80:
        priorities.append(
            (70, f"角色等级为{int(level)}，按突破材料情况逐步提升至80级。")
        )
    if cone is not None and not cone_name:
        priorities.append((98, "先装备与命途匹配的光锥，再考虑强化。"))
    elif cone_name and cone_level is not None and 0 < cone_level < 80:
        priorities.append(
            (
                65,
                f"将光锥「{cone_name}」从{int(cone_level)}级逐步提升，优先补足基础属性。",
            )
        )

    # 单件比较固定套装，防止以单件分数冒充换装后的完整收益。
    highlight = None
    if weights and player is not None:
        best = None
        for index, slot in enumerate(_SLOTS):
            current = equipped.get(slot)
            if current is not None and slot not in scores:
                continue
            try:
                cached = player.get_artifact_list(index)
            except (AttributeError, KeyError, IndexError, TypeError):
                continue
            if not isinstance(cached, list):
                continue
            for candidate in cached[:300]:
                if not isinstance(candidate, dict) or candidate.get("部位") != slot:
                    continue
                if current and str(candidate.get("所属套装")) != str(
                    current.get("所属套装")
                ):
                    continue
                if candidate == current or _wrong_element(candidate, role):
                    continue
                scored = _relic_score(candidate, role, weights, index)
                if not scored:
                    continue
                old = scores.get(slot, 0)
                gain = scored[1] - old
                if gain < 1 and not (current and _wrong_element(current, role)):
                    continue
                comparison = (
                    gain
                    if not (current and _wrong_element(current, role))
                    else max(gain, 1)
                )
                if best is None or comparison > best[0]:
                    best = (
                        comparison,
                        index,
                        candidate,
                        scored[1],
                        gain,
                        bool(current),
                    )
        if best:
            _, index, candidate, new_score, gain, had_current = best
            metadata = relic_sets.get(str(candidate.get("所属套装")), {})
            set_name = (
                metadata.get("name", "未知套装")
                if isinstance(metadata, dict)
                else "未知套装"
            )
            subs = []
            for sub in candidate.get("词条", []):
                sub_name, sub_value = sub.get("属性名"), _number(sub.get("属性值"))
                if sub_value is not None and (_number(weights.get(sub_name)) or 0) > 0:
                    subs.append(f"{sub_name}{_fmt(sub_value, sub_name not in _FLAT)}")
            detail = "、".join(subs[:2]) or "查看副词条"
            delta = f"，单件评分{gain:+.1f}" if had_current else ""
            priorities.append(
                (
                    90,
                    f"缓存可考虑{_SLOT_NAMES[index]}「{set_name}」{_main_text(candidate)}，{detail}，{new_score:.1f}分{delta}；先确认装备归属及套装。",
                )
            )
            if had_current:
                highlight = (
                    index,
                    candidate,
                    scores[_SLOTS[index]],
                    new_score,
                    gain,
                    detail,
                )

    damage, best_skill, best_roll = ([], None, None)
    if (
        not missing
        and valid_slots
        and skills_complete
        and not any(_affix_conflict(item) for item in equipped.values())
    ):
        damage, best_skill, best_roll = _damage_and_skills(role, weights, skills)
    if best_skill:
        skill_name, skill_level, gain = best_skill
        priorities.append(
            (
                60,
                f"优先考虑升级{skill_name}（当前{skill_level}级）；模拟升1级后默认项变化+{gain:.2f}%，以实际突破条件为准。",
            )
        )
    elif skills_complete:
        candidates = [
            (skill_map[key] / _SKILL_CAPS[key], key)
            for key in core_skills
            if skill_map[key] < _SKILL_CAPS[key]
        ]
        if candidates:
            _, skill_name = min(candidates)
            priorities.append(
                (
                    45,
                    f"检查{skill_name}（当前{skill_map[skill_name]}级），结合角色机制和材料安排升级。",
                )
            )
    else:
        priorities.append((70, "补全角色行迹缓存后，再判断技能升级顺序。"))

    if best_roll:
        roll_name, amount, gain = best_roll
        priorities.append(
            (
                35,
                f"比较遗器时可关注{roll_name}；模拟增加{amount}时，默认项变化+{gain:.2f}%（仅限当前模拟条件）。",
            )
        )
    if not weights:
        priorities.append(
            (80, "当前角色缺少专属遗器权重，先补齐本地角色评分数据再比较装备。")
        )
    priorities.sort(key=lambda entry: -entry[0])
    if not priorities or priorities[0][0] != 90:
        highlight = None
    # 单词条收益已在换装建议下方单独展示。
    advice = [
        text for priority, text in priorities[:4] if not (highlight and priority == 35)
    ]
    # 已无明显缺口时，按实际评分指出相对最弱的部位，不填充固定套话。
    if not highlight and len(advice) < 2 and scores:
        ordered = sorted(
            (key for key in _ROLLS if (_number(weights.get(key)) or 0) > 0),
            key=lambda key: -(_number(weights.get(key)) or 0),
        )
        for slot, value in sorted(scores.items(), key=lambda item: item[1]):
            index = _SLOTS.index(slot)
            main = equipped[slot].get("主属性", {})
            main_name = (
                _affix_name(main.get("属性名")) if isinstance(main, Mapping) else ""
            )
            focus = (
                "、".join(key for key in ordered if _affix_name(key) != main_name)
                or "有效副词条"
            )
            focus = "、".join(focus.split("、")[:3])
            advice.append(
                f"若继续优化，可比较{_SLOT_NAMES[index]}（{value:.1f}分）的同套装遗器，关注{focus}。"
            )
            if len(advice) >= 2:
                break
    groups = _suit_rows(equipped.values()) if valid_slots else [(None, "数据不足")]
    suits = " / ".join(label for _, label in groups)
    if not highlight and len(advice) < 2 and equipped:
        if suits == "未成套或数据不足":
            advice.append(
                "当前未识别到成套遗器，可结合角色机制比较外圈与内圈套装组合。"
            )
        else:
            advice.append(f"当前为{suits}；比较替换遗器时，先保留需要的套装效果。")

    all_scored = valid_slots and len(scores) == len(equipped)
    total_relic = sum(scores.values())
    if not weights or not all_scored:
        relic_fact = f"{len(scores)}/{len(equipped)}件可评分，数据不足"
    else:
        relic_fact = f"{total_relic:.1f}分 / {len(equipped)}件" + (
            f"（缺{missing}件）" if missing else ""
        )
    facts = [
        ("等级", f"{int(level)}级" if level is not None and level > 0 else "未知"),
        (
            "光锥",
            f"{cone_name} {int(cone_level)}级"
            if cone_name and cone_level is not None
            else cone_name or ("未装备" if cone is not None else "未知"),
        ),
        (
            "行迹",
            " / ".join(f"{key}{value}" for key, value in skills) if skills else "未知",
        ),
        ("套装", suits),
        ("遗器评分", relic_fact),
    ]
    score = None
    if (
        level is not None
        and 1 <= level <= 80
        and cone is not None
        and skills_complete
        and weights
        and all_scored
        and (not cone_name or cone_level is not None and 1 <= cone_level <= 80)
    ):
        level_part = level / 80 * 10
        cone_part = (cone_level or 0) / 80 * 10
        skill_part = (
            sum(min(skill_map[key] / _SKILL_CAPS[key], 1) for key in core_skills)
            / 4
            * 15
        )
        relic_part = sum(min(value / 44, 1) for value in scores.values()) / 6 * 65
        score = max(
            0, min(100, round(level_part + cone_part + skill_part + relic_part))
        )
    slots = [equipped.get(slot) for slot in _SLOTS]
    return {
        "name": name,
        "score": score,
        "facts": facts,
        "stats": _stats(role, weights),
        "pieces": pieces,
        "slots": slots,
        "substats": [_substats(piece, weights) for piece in slots],
        "candidate_substats": _substats(highlight[1], weights) if highlight else [],
        "groups": groups,
        "total": total_relic if all_scored and not missing else None,
        "highlight": highlight,
        "advice": advice,
        "baseline": damage[0] if damage else None,
        "damage": damage[1:],
    }

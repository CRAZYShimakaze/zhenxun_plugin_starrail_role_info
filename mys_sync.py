"""米游社星铁详情转换；保留实际面板属性和解锁的行迹节点。"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path

from .utils.ex_eidolon import extra_eidolon
from .utils.mys_panel_sync import (
    PanelSyncResult,
    get_binding,
    save_cache,
    select_role,
    sync_panel,
)

PLAYER_INFO_DIR = Path(__file__).parent / "user_data" / "player_info"
RESOURCE_DIR = Path(__file__).parent / "res" / "json_data"


def _load(name):
    return json.loads((RESOURCE_DIR / f"{name}.json").read_text(encoding="utf-8"))


CHARACTERS = _load("characters")
PROMOTIONS = _load("character_promotions")
WEAPONS = _load("light_cones")
WEAPON_PROMOTIONS = _load("light_cone_promotions")
RELICS = _load("relics")
PROP_NAMES = {
    1: "生命值",
    2: "攻击力",
    3: "防御力",
    4: "速度",
    5: "暴击率",
    6: "暴击伤害",
    7: "治疗加成",
    9: "能量恢复效率",
    10: "效果命中",
    11: "效果抵抗",
    12: "物理伤害加成",
    14: "火元素伤害加成",
    16: "冰元素伤害加成",
    18: "雷元素伤害加成",
    20: "风元素伤害加成",
    22: "量子伤害加成",
    24: "虚数伤害加成",
    32: "百分比生命值",
    33: "百分比攻击力",
    34: "百分比防御力",
    51: "速度",
    52: "暴击率",
    53: "暴击伤害",
    27: "生命值",
    29: "攻击力",
    31: "防御力",
    54: "能量恢复效率",
    55: "治疗加成",
    56: "效果命中",
    57: "效果抵抗",
    58: "击破特攻",
    59: "击破特攻",
}
ELEMENT_PROP = {
    "Physical": 12,
    "Fire": 14,
    "Ice": 16,
    "Thunder": 18,
    "Wind": 20,
    "Quantum": 22,
    "Imaginary": 24,
}


def _number(value):
    text = str(value or "0").replace(",", "").strip()
    value = float(text.rstrip("%"))
    return value / 100 if text.endswith("%") else value


def _value(table, identity, promote, level, prop):
    data = table[str(identity)]["values"][promote][prop]
    return data["base"] + data["step"] * (level - 1)


def _promotes(level):
    # 边界等级既可能未晋升也可能已晋升，以接口基础属性反推。
    low = min(6, max(0, (level - 11) // 10))
    if level <= 20:
        low = 0
    return [low, low + 1] if level in (20, 30, 40, 50, 60, 70) else [low]


def _promotion(data, props):
    level = int(data["level"])
    equip = data.get("equip") or {}
    role_candidates = _promotes(level)
    weapon_candidates = _promotes(int(equip.get("level", 1)))
    targets = {
        key: _number(props[k].get("base"))
        for key, k in (("hp", 1), ("atk", 2), ("def", 3))
        if k in props and props[k].get("base") not in (None, "")
    }

    def error(pair):
        rp, wp = pair
        total = 0
        for key, target in targets.items():
            val = _value(PROMOTIONS, data["id"], rp, level, key)
            if equip and str(equip["id"]) in WEAPON_PROMOTIONS:
                val += _value(
                    WEAPON_PROMOTIONS, equip["id"], wp, int(equip["level"]), key
                )
            total += abs(val - target)
        return total

    return min(
        ((rp, wp) for rp in role_candidates for wp in weapon_candidates), key=error
    )


def _property(data):
    prop_type = int(data["property_type"])
    name = PROP_NAMES.get(prop_type)
    if not name:
        name = data.get("info", {}).get("property_name_relic") or data.get(
            "info", {}
        ).get("name")
        if not name:
            raise ValueError("不支持的遗器属性")
    return {"属性名": name, "属性值": _number(data["value"])}


def _talents(data):
    role_id = str(data["id"])
    skills = {str(s["point_id"]): s for s in data.get("skills", [])}
    rows = []
    direct = {}
    labels = (
        ("001", "普攻", "basic_atk", "a"),
        ("002", "战技", "skill", "e"),
        ("003", "终结技", "ultimate", "q"),
        ("004", "天赋", "talent", "t"),
    )
    for suffix, name, icon, key in labels:
        skill = skills.get(role_id + suffix) or skills.get("1" + role_id + suffix)
        if not skill:
            raise ValueError("角色主动技能详情不完整")
        # 米游社 level 为界面等级，is_rank_work 标记不能再触发星魂加级。
        level = max(1, int(skill["level"]))
        rows.append({"名称": name, "等级": level, "图标": f"{role_id}_{icon}"})
        direct[key] = level
    for skill in skills.values():
        point = str(skill["point_id"])
        if point == role_id + "420" or "欢愉技" in str(skill.get("remake", "")):
            rows.append(
                {
                    "名称": "欢愉技",
                    "等级": int(skill["level"]),
                    "图标": f"{role_id}_skill",
                }
            )
            direct["xe"] = int(skill["level"])
    servant = data.get("servant_detail") or {}
    for skill in servant.get("servant_skills", []):
        title = str(skill.get("remake", ""))
        key = "mt" if "天赋" in title else "me" if "技" in title else None
        if key:
            direct[key] = max(1, int(skill["level"]))
    nodes = [str(s["point_id"]) for s in skills.values() if s.get("is_activated")]
    return rows, direct, nodes


def convert_character(data):
    role_id = str(data["id"])
    meta = CHARACTERS.get(role_id)
    if not meta:
        return None
    props = {int(p["property_type"]): p for p in data["properties"]}
    if not all(k in props for k in (1, 2, 3, 4, 5, 6)):
        raise ValueError("角色属性详情不完整")
    promotion, wp = _promotion(data, props)
    attributes = {}
    for key, name in ((1, "生命值"), (2, "攻击力"), (3, "防御力"), (4, "速度")):
        source = props[key].get("base")
        stat_key = {1: "hp", 2: "atk", 3: "def", 4: "spd"}[key]
        base = (
            _number(source)
            if source not in (None, "")
            else _value(PROMOTIONS, role_id, promotion, int(data["level"]), stat_key)
        )
        equip = data.get("equip") or {}
        if (
            source in (None, "")
            and key != 4
            and str(equip.get("id", "")) in WEAPON_PROMOTIONS
        ):
            base += _value(
                WEAPON_PROMOTIONS, equip["id"], wp, int(equip["level"]), stat_key
            )
        attributes[f"基础{name}"] = base
        attributes[f"额外{name}"] = _number(props[key]["final"]) - base
    for key, name in ((5, "暴击率"), (6, "暴击伤害")):
        source = props[key].get("base")
        attributes[f"基础{name}"] = (
            _number(source)
            if source not in (None, "")
            else _value(
                PROMOTIONS,
                role_id,
                promotion,
                int(data["level"]),
                "crit_rate" if key == 5 else "crit_dmg",
            )
        )
        attributes[name] = _number(props[key]["final"]) - attributes[f"基础{name}"]
    for key, name in (
        (7, "治疗加成"),
        (10, "效果命中"),
        (11, "效果抵抗"),
        (58, "击破特攻"),
    ):
        attributes[name] = _number(props.get(key, {}).get("final"))
    # 旧缓存保留充能增量；伤害运行时另读 recharge 的百分数总值。
    attributes["能量恢复效率"] = _number(props.get(9, {}).get("final", "100%")) - 1
    attributes["recharge"] = _number(props.get(9, {}).get("final", "100%")) * 100
    attributes["伤害加成"] = _number(
        props.get(ELEMENT_PROP.get(meta["element"]), {}).get("final")
    )
    attributes["欢愉度"] = next(
        (
            _number(p["final"])
            for p in props.values()
            if "欢愉" in str(p.get("info", {}).get("name", ""))
        ),
        0,
    )
    for key, name in (("hp", "生命值"), ("atk", "攻击力"), ("def", "防御力")):
        attributes[f"最大{name}"] = _value(PROMOTIONS, role_id, 6, 80, key)
    rows, talents, nodes = _talents(data)
    rank = int(data.get("rank", 0))
    role = {
        "角色ID": role_id,
        "名称": meta["name"],
        "等级": int(data["level"]),
        "晋升": promotion,
        "元素": meta["element"],
        "命途": meta["path"],
        "exCons": extra_eidolon(data, role_id),
        "星魂": [
            {
                "图标": f"{role_id}_skill"
                if i == 2
                else f"{role_id}_ultimate"
                if i == 4
                else f"{role_id}_rank{i + 1}"
            }
            for i in range(rank)
        ],
        "行迹": rows,
        "talent": talents,
        "行迹节点": nodes,
        "属性": attributes,
        "光锥": {},
        "遗器": [],
        "更新时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if any(str(skill.get("point_id", "")).startswith("1" + role_id) for skill in data.get("skills", [])):
        role["米游社强化形态"] = True
    equip = data.get("equip")
    if equip:
        wid = str(equip["id"])
        metadata = WEAPONS.get(wid)
        if not metadata:
            raise ValueError("光锥资源暂未收录")
        role["光锥"] = {
            "ID": wid,
            "名称": metadata["name"],
            "图标": Path(metadata["icon"]).stem,
            "类型": metadata["path"],
            "等级": int(equip["level"]),
            "星级": metadata["rarity"],
            "突破等级": wp,
            "精炼等级": int(equip["rank"]),
        }
        for key, name in (("hp", "生命值"), ("atk", "攻击力"), ("def", "防御力")):
            role["光锥"][name] = _value(
                WEAPON_PROMOTIONS, wid, wp, int(equip["level"]), key
            )
    for relic in [*data.get("relics", []), *data.get("ornaments", [])]:
        rid = str(relic["id"])
        metadata = RELICS.get(rid)
        if not metadata:
            raise ValueError("遗器资源暂未收录")
        subs = []
        for sub in relic.get("properties", []):
            if sub.get("is_preview"):
                continue
            converted = _property(sub)
            if sub.get("times") is not None:
                # 米游社 times 与本地 cnt 均包含初始词条。
                converted["强化次数"] = int(sub["times"])
            subs.append(converted)
        role["遗器"].append(
            {
                "ID": rid,
                "名称": metadata["name"],
                "图标": Path(metadata["icon"]).stem,
                "部位": metadata["type"],
                "所属套装": metadata["set_id"],
                "等级": int(relic["level"]),
                "星级": metadata["rarity"],
                "主属性": _property(relic["main_property"]),
                "词条": subs,
            }
        )
    return role


def select_starrail_role(user, existing_uid=None):
    return select_role(user, "starrail", existing_uid)


def get_uid_binding(qq_id):
    return get_binding(PLAYER_INFO_DIR, qq_id)


def _save(uid, account, details):
    return save_cache(PLAYER_INFO_DIR, uid, account, details, convert_character, "遗器")


def save_character_cache(uid, account, details):
    return len(_save(uid, account, details))


async def sync_single_starrail_uid(
    qq_id, user, api, captcha_notifier=None
) -> PanelSyncResult:
    return await sync_panel(
        qq_id, user, api, PLAYER_INFO_DIR, "starrail", _save, captcha_notifier
    )

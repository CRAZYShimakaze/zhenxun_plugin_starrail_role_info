"""Regression checks for the f575 Star Rail rule and API sync."""
from __future__ import annotations

import copy
import importlib
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
for name, path in (
    ("starrail_role_info", ROOT),
    ("starrail_role_info.data_source", ROOT / "data_source"),
    ("starrail_role_info.utils", ROOT / "utils"),
):
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(path)]
        sys.modules[name] = package

extra = importlib.import_module("starrail_role_info.utils.ex_eidolon")
card = importlib.import_module("starrail_role_info.utils.card_utils")
mys = importlib.import_module("starrail_role_info.mys_sync")
damage = importlib.import_module("starrail_role_info.data_source.sr_damage")
runtime = importlib.import_module("starrail_role_info.data_source.sr_miao_runtime")

ROLES = {"1204": "景元", "1213": "丹恒•饮月", "1308": "黄泉"}


def profile(role_id, rank=0, ex=0, relics=None):
    return {
        "名称": ROLES[role_id], "角色ID": role_id, "等级": 80, "晋升": 6,
        "星魂": [{} for _ in range(rank)], "exCons": ex,
        "talent": {"a": 7 if rank >= 3 else 6, "e": 12 if rank >= 5 or (rank >= 3 and role_id == "1204") else 10,
                   "q": 12 if rank >= 5 or (rank >= 3 and role_id != "1204") else 10, "t": 12 if rank >= 5 else 10},
        "属性": {"基础攻击力": 1000, "额外攻击力": 1600, "基础生命值": 1300, "额外生命值": 700,
                 "基础防御力": 600, "额外防御力": 300, "基础速度": 100, "额外速度": 25,
                 "基础暴击率": 0.05, "暴击率": 0.60, "基础暴击伤害": 0.5, "暴击伤害": 1.1,
                 "伤害加成": 0.35},
        "光锥": {}, "遗器": relics or [],
    }


class ExtraEidolonTests(unittest.TestCase):
    def test_api_field_and_node_detection(self):
        for key, value in (("exCons", 1), ("ex_rank", "1"), ("extra_rank", 1), ("ex_cons", 1),
                           ("exRankList", [1]), ("exRankIdList", [1]), ("ex_rank_list", [1]), ("ex_ranks", {"1": 1})):
            with self.subTest(key=key):
                self.assertEqual(extra.extra_eidolon({key: value}, "1204"), 1)
        for role_id in ROLES:
            point = str(int(role_id) * 100 + 1)
            for skill_key, point_key in (("skillTreeList", "pointId"), ("skills", "point_id")):
                with self.subTest(role_id=role_id, source=skill_key):
                    self.assertEqual(extra.extra_eidolon({skill_key: [{point_key: point, "level": 1}]}, role_id), 1)
                    self.assertEqual(extra.extra_eidolon({skill_key: [{point_key: point, "level": 0}]}, role_id), 0)
                    self.assertEqual(extra.extra_eidolon({skill_key: [{point_key: point, "is_activated": False}]}, role_id), 0)
        self.assertEqual(extra.extra_eidolon({"skillTreeList": [{"pointId": 121301, "level": 1}]}, "1204"), 0)
        self.assertEqual(extra.extra_eidolon({"exRankList": []}, "1204"), 0)

    def test_enka_conversion_handles_extra_node_and_reordered_skills(self):
        for role_id, name in ROLES.items():
            for rank in (0, 3, 6):
                with self.subTest(role=name, rank=rank):
                    skills = [{"pointId": int(role_id + suffix), "level": level} for suffix, level in
                              (("003", 10), ("001", 6), ("004", 10), ("002", 10))]
                    skills.insert(0, {"pointId": int(role_id) * 100 + 1, "level": 1})
                    api = {"avatarId": int(role_id), "level": 80, "promotion": 6, "rank": rank, "skillTreeList": skills}
                    player = card.PlayerInfo.__new__(card.PlayerInfo)
                    player.roles = {}
                    self.assertTrue(player.set_role(copy.deepcopy(api)))
                    result = player.roles[name]
                    self.assertEqual(result["exCons"], 1)
                    levels = [x["等级"] for x in result["行迹"]]
                    expected = [6, 10, 10, 10]
                    if rank >= 3:
                        expected[0] += 1
                        expected[1 if role_id == "1204" else 2] += 2
                    if rank >= 5:
                        expected[2 if role_id == "1204" else 1] += 2
                        expected[3] += 2
                    self.assertEqual(levels, expected)

    def test_mys_conversion_retains_extra_node(self):
        for role_id, name in ROLES.items():
            with self.subTest(role=name):
                skills = [{"point_id": int(role_id + suffix), "level": level, "is_activated": True}
                          for suffix, level in (("001", 6), ("002", 10), ("003", 10), ("004", 10))]
                skills.append({"point_id": int(role_id) * 100 + 1, "level": 1, "is_activated": True})
                props = [{"property_type": p, "base": base, "final": value} for p, base, value in (
                    (1, "1000", "1700"), (2, "1000", "2600"), (3, "600", "900"),
                    (4, "100", "125"), (5, "5%", "65%"), (6, "50%", "160%"))]
                role = mys.convert_character({"id": int(role_id), "level": 80, "rank": 0,
                                              "skills": skills, "properties": props})
                self.assertEqual(role["exCons"], 1)
                self.assertEqual(role["名称"], name)

    def test_rule_branches_at_zero_and_six_eidolons(self):
        for role_id, name in ROLES.items():
            for rank in (0, 6):
                with self.subTest(role=name, rank=rank):
                    normal = damage.get_role_dmg_status(profile(role_id, rank))
                    enhanced = damage.get_role_dmg_status(profile(role_id, rank, 1))
                    self.assertEqual(normal["status"], "success", normal)
                    self.assertEqual(enhanced["status"], "success", enhanced)
                    nd, ed = normal["damage"], enhanced["damage"]
                    if role_id == "1204":
                        self.assertIn("10层神君单体伤害", nd)
                        self.assertIn("30层神君单体伤害", ed)
                        self.assertNotIn("10层神君单体伤害", ed)
                        self.assertTrue(any("奇缘星魂" in b for b in enhanced["buffs"]))
                        default = damage.get_role_dmg_status(profile(role_id, rank, 1), default_only=True)
                        self.assertEqual(list(default["damage"]), ["30层神君单体伤害"])
                    else:
                        title = "奇缘追击伤害(全体)" if role_id == "1213" else "奇缘追击伤害·对单"
                        self.assertNotIn(title, nd)
                        self.assertIn(title, ed)
                    self.assertGreater(len(ed), 0)

    def test_heretic_four_piece_uses_twenty_percent_attack(self):
        item = runtime.load_rule_snapshot()["artifacts"]["贪噬禁果的异端"]["4"][0]
        self.assertEqual(item["data"]["atkPct"], 20)
        equipped = [{"所属套装": "134"} for _ in range(4)]
        status = damage.get_role_dmg_status(profile("1213", 0, 1, equipped))
        self.assertEqual(status["status"], "success", status)
        self.assertTrue(any("20" in text and "贪噬禁果" in text for text in status["buffs"]))


if __name__ == "__main__":
    unittest.main()

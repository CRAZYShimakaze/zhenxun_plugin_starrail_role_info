from __future__ import annotations

import ast
import asyncio
import builtins
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

PLUGIN = Path(__file__).resolve().parents[1]


def load_file(name: str):
    spec = importlib.util.spec_from_file_location(f"starrail_test_{name}", PLUGIN / "reports" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


records = load_file("battle_records")
render = load_file("battle_render")


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("混沌", ("memory", 1)),
        ("上期混沌回忆", ("memory", 2)),
        ("查询星铁上期虚构", ("fiction", 2)),
        ("崩铁末日幻影上期", ("shadow", 2)),
        ("异相仲裁本期", ("peak", 1)),
        ("末日配队", None),
        ("本期混沌上期", None),
        ("混沌123456789", None),
    ],
)
def test_commands(command, expected):
    assert records.parse_battle_command(command) == expected


def time(month):
    return {"year": 2026, "month": month, "day": 1, "hour": 4, "minute": 0}


def test_regular_floors_include_three_teams_extra_stars_scores_and_metadata():
    data = {
        "has_data": True, "star_num": 12, "extra_star_num": 2,
        "max_floor": "虚构叙事·其四", "battle_num": 5,
        "groups": [
            {"begin_time": time(10), "end_time": time(11), "name_mi18n": "上期主题"},
            {"begin_time": time(11), "end_time": time(12), "name_mi18n": "本期主题"},
        ],
        "all_floor_detail": [{
            "name": "虚构叙事·其四", "star_num": 3, "extra_star_num": 1,
            "round_num": 4,
            "node_1": {"score": 40000, "buff": {"name_mi18n": "增益"},
                       "avatars": [{"id": 1002, "level": 80, "rank": 0}]},
            "node_2": {"score": 35000, "avatars": [{"id": 1001, "level": 80, "rank": 2}]},
            "node_3": {"score": 5000, "avatars": []},
        }],
    }
    report = records.build_battle_report("fiction", data, uid="123", nickname="开拓者", schedule_type=2)
    assert report["stars"] == "14"
    assert report["season_name"] == "上期主题"
    floor = report["levels"][0]
    assert floor["stars"] == "4" and "合计 80000 分" in floor["note"]
    assert [team["label"] for team in floor["teams"]] == ["上半", "下半", "逐光"]
    assert floor["teams"][0]["avatars"][0]["name"] == "丹恒"
    assert floor["teams"][0]["avatars"][0]["rank"] == "0"
    assert floor["teams"][0]["buff"] == "增益"


def peak_record(month, name, stars):
    return {
        "group": {"begin_time": time(month), "end_time": time(month + 1), "name_mi18n": name, "status": "End"},
        "has_challenge_record": True, "mob_stars": stars, "boss_stars": 2, "battle_num": 8,
        "mob_infos": [{"maze_id": 1, "monster_name": "精英敌人"}],
        "mob_records": [{"maze_id": 1, "has_challenge_record": True, "star_num": stars,
                         "round_num": 2, "avatars": [{"id": 1002, "rank": 1, "level": 80}]}],
        "boss_info": {"name_mi18n": "最终首领", "hard_mode_name_mi18n": "高难首领"},
        "boss_record": {"has_challenge_record": True, "star_num": 2, "hard_mode": True,
                        "avatars": [{"id": 1001, "rank": 0, "level": 80}]},
    }


def test_peak_selects_previous_by_time_and_includes_boss_and_miniboss():
    data = {"challenge_peak_records": [peak_record(9, "更早", 1), peak_record(11, "本期", 3), peak_record(10, "上期", 2)]}
    report = records.build_battle_report("peak", data, uid="123", nickname="开拓者", schedule_type=2)
    assert report["season_name"] == "上期"
    assert report["stars"] == "4"
    assert [level["name"] for level in report["levels"]] == ["精英敌人", "高难首领"]


def test_peak_never_substitutes_current_or_ambiguous_period():
    current = peak_record(11, "本期", 3)
    report = records.build_battle_report("peak", {"challenge_peak_records": [current]}, uid="1", nickname="人", schedule_type=2)
    assert report["levels"] == [] and "上期暂无" in report["empty_message"]
    old = peak_record(10, "上期", 2)
    old["group"]["begin_time"] = {}
    report = records.build_battle_report("peak", {"challenge_peak_records": [current, old]}, uid="1", nickname="人", schedule_type=2)
    assert report["levels"] == [] and "无法确认" in report["empty_message"]


@pytest.mark.parametrize("kind", ["memory", "fiction", "shadow", "peak"])
def test_empty_responses_are_explicit(kind):
    data = {"challenge_peak_records": [peak_record(11, "本期", 0)]} if kind == "peak" else {}
    if kind == "peak":
        data["challenge_peak_records"][0].update(has_challenge_record=False, mob_records=[], boss_record=None)
    report = records.build_battle_report(kind, data, uid="1", nickname="开拓者")
    assert report["levels"] == [] and "暂无" in report["empty_message"]


def test_html_escapes_text_and_rejects_untrusted_images():
    data = {"has_data": True, "all_floor_detail": [{"name": "<script>坏</script>", "star_num": 3,
             "node_1": {"avatars": [{"name": "<危险>", "icon": "https://evil.example/image.png"}]}}]}
    report = records.build_battle_report("memory", data, uid="1", nickname="玩家")
    html = render.render_battle_html(report)
    assert "&lt;script&gt;" in html and "&lt;危险&gt;" in html
    assert "evil.example" not in html
    assert render._trusted_image_url("https://act-webstatic.mihoyo.com/avatar.png")
    assert not render._trusted_image_url("https://mihoyo.com.evil.example/avatar.png")


def test_handler_passes_period_and_always_closes_api():
    source = ast.parse((PLUGIN / "commands" / "mys_commands.py").read_text(encoding="utf-8"))
    handler = next(n for n in source.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "_query_battle_record")
    state = SimpleNamespace(calls=[], closed=False, sent=[], report=None)

    class API:
        async def get_starrail_battle_records(self, user, **kwargs):
            state.calls.append(kwargs)
            return {"has_data": False}

        async def close(self):
            state.closed = True

    class Segment:
        @staticmethod
        def reply(value): return "回复 "
        @staticmethod
        def image(value): return "图片"

    class Matcher:
        async def send(self, value): state.sent.append(value)

    async def render_image(report):
        state.report = report
        return b"PNG"

    def import_stub(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 3 and name == "mys_sign.data_store":
            return SimpleNamespace(load_user=lambda _: {"account": "private"})
        if level == 3 and name == "mys_sign.mys_api":
            return SimpleNamespace(MysAPI=API)
        if level == 2 and name == "mys_sync":
            return SimpleNamespace(get_uid_binding=lambda _: None,
                                   select_starrail_role=lambda *_: {"game_uid": "123", "region": "test"})
        if level == 2 and name == "reports.battle_render":
            return SimpleNamespace(render_battle_report=render_image)
        return builtins.__import__(name, globals, locals, fromlist, level)

    builtins_map = dict(vars(builtins), __import__=import_stub)
    namespace = {"__builtins__": builtins_map, "__package__": "zhenxun.plugins.starrail_role_info.commands",
                 "MessageEvent": object, "MessageSegment": Segment,
                 "parse_battle_command": records.parse_battle_command,
                 "build_battle_report": records.build_battle_report, "battle_record": Matcher(),
                 "_battle_record_inflight": set(), "logger": SimpleNamespace(warning=lambda *_: None)}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[handler], type_ignores=[])), "handler", "exec"), namespace)
    event = SimpleNamespace(user_id=1, message_id=1, get_plaintext=lambda: "上期末日")
    assert asyncio.run(namespace["_query_battle_record"](event)) == "图片"
    assert state.calls[0]["kind"] == "shadow" and state.calls[0]["schedule_type"] == 2
    assert state.closed and not namespace["_battle_record_inflight"]

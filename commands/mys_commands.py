from datetime import datetime
from pathlib import Path

from nonebot import on_command, on_regex
from nonebot.adapters.onebot.v11 import Message, MessageEvent, MessageSegment

from zhenxun.services.log import logger

from ..reports.battle_records import BATTLE_COMMAND_PATTERN, build_battle_report, parse_battle_command
from ..data_source.draw_update_card import draw_role_pic
from ..utils.card_utils import PlayerInfo, load_json, player_info_path

mys_update_panel = on_command(
    "米游社更新星铁面板",
    aliases={"米游社更新崩铁面板", "*米游社更新面板"},
    priority=3,
    block=True,
)
battle_record = on_regex(BATTLE_COMMAND_PATTERN, priority=3, block=True)
_battle_record_inflight: set[int] = set()
_mys_panel_users: set[int] = set()
_mys_panel_uids: set[str] = set()


async def _query_battle_record(event: MessageEvent) -> str | MessageSegment:
    query = parse_battle_command(event.get_plaintext())
    if query is None:
        return "请使用「混沌」「虚构」「末日」或「异相」，可加「上期」"
    if event.user_id in _battle_record_inflight:
        return "你的星铁战绩正在查询中，请稍候"
    try:
        from ...mys_sign.data_store import load_user
        from ...mys_sign.mys_api import MysAPI
        from ..mys_sync import get_uid_binding, select_starrail_role

        user = load_user(event.user_id)
        if not user:
            return "请先发送「扫码登录」绑定米游社账号"
        role = select_starrail_role(user, get_uid_binding(event.user_id))
    except ValueError as error:
        return str(error)
    except Exception:
        return "读取米游社登录状态或星铁绑定信息失败，请稍后重试"

    async def notify_captcha(link: str) -> None:
        await battle_record.send(
            MessageSegment.reply(event.message_id)
            + "查询星铁战绩需要完成验证码，请在 3 分钟内打开链接：\n"
            + link
            + "\n验证完成后将自动继续查询"
        )

    _battle_record_inflight.add(event.user_id)
    try:
        await battle_record.send(MessageSegment.reply(event.message_id) + "正在查询米游社战绩，请稍候…")
        api = MysAPI()
        try:
            data = await api.get_starrail_battle_records(
                user,
                uid=str(role["game_uid"]),
                region=str(role["region"]),
                kind=query.kind,
                schedule_type=query.schedule_type,
                captcha_notifier=notify_captcha,
            )
        finally:
            await api.close()
        report = build_battle_report(
            query.kind, data,
            uid=str(role["game_uid"]),
            nickname=str(role.get("nickname") or "开拓者"),
            schedule_type=query.schedule_type,
        )
        try:
            from ..reports.battle_render import render_battle_report

            image = await render_battle_report(report)
        except Exception as error:
            logger.warning(f"星铁战绩图片生成失败: kind={query.kind}, error={type(error).__name__}")
            if report["empty_message"]:
                return report["empty_message"]
            metrics = "\n".join(f"{item['label']}：{item['value']}" for item in report["metrics"])
            return (
                f"{report['title']}（{report['period_label']}）\n"
                f"获得星数：{report['stars']}\n{metrics}\n"
                "战绩数据已获取，图片生成失败，请稍后重试"
            )
        return MessageSegment.image(image)
    except RuntimeError as error:
        return f"星铁战绩查询失败：{error}"
    except Exception as error:
        logger.warning(f"星铁战绩查询失败: kind={query.kind}, error={type(error).__name__}")
        return "星铁战绩查询失败，请稍后重试"
    finally:
        _battle_record_inflight.discard(event.user_id)


async def _update_panel_from_mys(event: MessageEvent, check_artifact) -> str | Message:
    from ...mys_sign.data_store import load_user
    from ...mys_sign.mys_api import MysAPI
    from ..mys_sync import (
        sync_single_starrail_uid,
        select_starrail_role,
        get_uid_binding,
    )

    if event.user_id in _mys_panel_users:
        return "你的星铁面板正在更新中，请稍候"
    try:
        user = load_user(event.user_id)
    except Exception:
        return "读取米游社账号失败，请重新扫码登录"
    if not user:
        return "请先发送「扫码登录」绑定米游社账号"
    try:
        role = select_starrail_role(user, get_uid_binding(event.user_id))
    except ValueError as error:
        return str(error)
    except Exception:
        return "读取星铁绑定信息失败，请稍后重试"
    uid = str(role["game_uid"])
    if uid in _mys_panel_uids:
        return "该 UID 的星铁面板正在更新中，请稍候"
    try:
        cache_path = Path(player_info_path) / f"{uid}.json"
        if cache_path.exists():
            cached = load_json(cache_path)
            updated_at = cached.get("玩家信息", {}).get("更新时间")
            if updated_at:
                elapsed = (
                    datetime.now() - datetime.strptime(updated_at, "%Y-%m-%d %H:%M:%S")
                ).total_seconds()
                if 0 <= elapsed < 60:
                    return f"{int(60 - elapsed) + 1}秒后可再次更新!"
    except (ValueError, TypeError, OSError, AttributeError):
        return "读取星铁面板缓存失败，已保留原文件"

    async def notify_captcha(link: str) -> None:
        await mys_update_panel.send(
            MessageSegment.reply(event.message_id)
            + "更新星铁面板需要完成验证码，请在 3 分钟内打开链接：\n"
            + link
            + "\n验证完成后将自动继续更新"
        )

    _mys_panel_users.add(event.user_id)
    _mys_panel_uids.add(uid)
    api = None
    try:
        api = MysAPI()
        result = await sync_single_starrail_uid(
            event.user_id, user, api, notify_captcha
        )
        if result.status != "synced":
            return f"星铁面板更新失败：{result.error}"
        player_info = PlayerInfo(uid)
        roles = list(result.role_names)
        try:
            await check_artifact(event, player_info, roles, uid, True)
            if any("评分" not in player_info.get_roles_info(name) for name in roles):
                return f"星铁角色信息已更新，共 {result.role_count} 个角色；部分遗器评分未能生成，请更新角色资源后重试"
        except Exception:
            return f"星铁角色信息已更新，共 {result.role_count} 个角色；遗器评分和榜单重建失败，请稍后重试"
        suffix = (
            f"\n星铁面板更新完成，共更新 {result.role_count} 个角色，已同步遗器及榜单"
        )
        if result.skipped_count:
            suffix += f"；另有 {result.skipped_count} 个角色暂未收录，已保留其旧缓存"
        try:
            image = await draw_role_pic(uid, roles, player_info)
        except Exception:
            return suffix.strip() + "，更新图生成失败，可直接查询角色面板"
        return image + suffix
    except Exception:
        return "星铁面板更新失败，请稍后重试"
    finally:
        try:
            if api is not None:
                await api.close()
        finally:
            _mys_panel_users.discard(event.user_id)
            _mys_panel_uids.discard(uid)

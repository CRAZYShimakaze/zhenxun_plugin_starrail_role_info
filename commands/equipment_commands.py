from ..data_source.draw_recommend_card import gen_artifact_recommend


async def recommend_equipment(event, args, artifact_recommend):
    from .. import (
        __plugin_version__,
        check_role_avaliable,
        get_msg_uid,
        get_role_name,
        get_starrail_info,
    )

    msg = args[0].strip(), args[1].strip()
    uid = await get_msg_uid(event)
    if len(msg) != 2:
        return await artifact_recommend.finish("请输入正确角色名和遗器位置序号(头手身脚球绳)...", at_sender=True)
    role = msg[0]
    pos = ["头", "手", "身", "脚", "球", "绳"].index(msg[1])
    role_name = get_role_name(role)
    if not role_name:
        return
    player_info, _ = await get_starrail_info(uid, update_info=False, event=event)
    artifact_list = player_info.get_artifact_list(pos)

    if not artifact_list:
        return await artifact_recommend.finish(  # MessageSegment.reply(event.message_id) +
            f"{pos}号位没有遗器缓存！", at_sender=False
        )
    roles_list = player_info.get_roles_list()
    await check_role_avaliable(role_name, roles_list, event)
    role_data = player_info.get_roles_info(role_name)
    img, _ = await gen_artifact_recommend(  # MessageSegment.reply(event.message_id) +
        f"{role}{msg[1]}遗器推荐",
        role_data,
        artifact_list,
        uid,
        role,
        pos,
        __plugin_version__,
    )
    await artifact_recommend.send(img)

#!/usr/bin/env python3
"""
诊断并修复：用户已在 SCIM 中存在，但没有关联到 Dept- 组的问题
使用 mock 飞书数据，直接操作真实 SCIM endpoint
"""
import sys
import os
import json
import logging

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

SCIM_ENDPOINT = os.environ.get("SCIM_ENDPOINT", "")
SCIM_TOKEN = os.environ.get("SCIM_TOKEN", "")


def main():
    assert SCIM_ENDPOINT and SCIM_TOKEN, "SCIM_ENDPOINT and SCIM_TOKEN must be set"

    from scim_client import ScimClient
    from tests.mock_data import get_mock_departments, get_mock_users
    from feishu_client import FeishuClient

    # 读取本地配置（只用 auto_assign_departments 等字段）
    config_path = os.path.join(os.path.dirname(__file__), "feishu-idc-sync-config.json")
    with open(config_path) as f:
        biz_config = json.load(f)

    # === Mock 飞书数据 ===
    raw_depts = get_mock_departments()
    feishu_depts = [{
        "id": d["department_id"],
        "name": d["name"],
        "parent_id": d["parent_department_id"],
        "open_department_id": d["open_department_id"],
    } for d in raw_depts]
    fc = FeishuClient.__new__(FeishuClient)
    dept_name_map = fc.get_department_name_map(feishu_depts)
    feishu_users = get_mock_users()

    domain = biz_config.get("email_domain_filter", "")
    if domain:
        feishu_users = [u for u in feishu_users if u.get("email", "").endswith(domain)]
    feishu_users = [u for u in feishu_users if u.get("email")]
    logger.info(f"Mock data: {len(feishu_depts)} depts, {len(feishu_users)} valid users")

    scim = ScimClient(SCIM_ENDPOINT, SCIM_TOKEN)

    # === 拉取 SCIM 数据 ===
    logger.info("Fetching SCIM users...")
    scim_users = scim.list_users()
    scim_user_by_ext_id = {u.get("externalId"): u for u in scim_users if u.get("externalId")}
    logger.info(f"  {len(scim_users)} SCIM users, {len(scim_user_by_ext_id)} with externalId")

    logger.info("Fetching SCIM groups...")
    scim_groups = scim.list_groups()
    scim_group_by_name = {g["displayName"]: g for g in scim_groups}
    dept_groups = {n for n in scim_group_by_name if n.startswith("Dept-")}
    logger.info(f"  {len(scim_groups)} groups ({len(dept_groups)} Dept- groups)")

    # === 诊断 ===
    print("\n=== 诊断报告 ===")

    matched = [u for u in feishu_users if u["user_id"] in scim_user_by_ext_id]
    unmatched = [u for u in feishu_users if u["user_id"] not in scim_user_by_ext_id]
    print(f"用户匹配: {len(matched)}/{len(feishu_users)} 在SCIM中存在, {len(unmatched)} 缺失")

    print("\n前3个用户的部门ID映射:")
    for u in feishu_users[:3]:
        print(f"  {u['email']}: {u['department_ids']}")
        for did in u['department_ids']:
            name = dept_name_map.get(did)
            print(f"    {did} -> {'✓ ' + name if name else '✗ 未匹配'}")

    print(f"\nDept- 组样例: {list(dept_groups)[:5]}")

    print("\n前3个用户当前所属组:")
    group_members_cache = scim.get_all_group_members(scim_groups)
    for u in feishu_users[:3]:
        scim_u = scim_user_by_ext_id.get(u["user_id"])
        if not scim_u:
            print(f"  {u['email']}: ✗ SCIM中不存在")
            continue
        user_groups = [n for n, g in scim_group_by_name.items()
                       if scim_u["id"] in group_members_cache.get(g["id"], set())]
        print(f"  {u['email']}: {user_groups or '无组'}")

    # === 修复 ===
    print()
    fix = input("是否执行修复？(yes/no): ").strip().lower()
    if fix != "yes":
        print("已取消")
        return

    scim_id_by_feishu_id = {
        u["user_id"]: scim_user_by_ext_id[u["user_id"]]["id"]
        for u in feishu_users if u["user_id"] in scim_user_by_ext_id
    }

    # 创建缺失的用户
    created_users = 0
    for user in feishu_users:
        if user["user_id"] not in scim_user_by_ext_id:
            try:
                resp = scim.create_user(user)
                scim_id_by_feishu_id[user["user_id"]] = resp["id"]
                created_users += 1
            except Exception as e:
                logger.error(f"Failed to create user {user['email']}: {e}")
    logger.info(f"Created {created_users} users")

    # 创建缺失的 Dept- 组
    created_groups = 0
    for dept in feishu_depts:
        display_name = dept_name_map.get(dept["id"], dept["name"])
        group_name = f"Dept-{display_name}"
        if group_name not in scim_group_by_name:
            resp = scim.create_group(group_name)
            scim_group_by_name[group_name] = resp
            group_members_cache[resp["id"]] = set()
            created_groups += 1

    logger.info(f"Created {created_groups} missing Dept- groups")

    # 关联用户到部门组
    added = 0
    for user in feishu_users:
        scim_id = scim_id_by_feishu_id.get(user["user_id"])
        if not scim_id:
            continue
        for dept_id in user.get("department_ids", []):
            dept_name = dept_name_map.get(dept_id)
            if not dept_name:
                logger.warning(f"dept_id={dept_id} not in map, user={user['email']}")
                continue
            group = scim_group_by_name.get(f"Dept-{dept_name}")
            if not group:
                continue
            if scim_id not in group_members_cache.get(group["id"], set()):
                scim.add_group_member(group["id"], scim_id)
                group_members_cache.setdefault(group["id"], set()).add(scim_id)
                added += 1

    # Quick-ReaderPro 自动分配
    auto_depts = set(biz_config.get("auto_assign_departments", []))
    reader_added = 0
    if auto_depts:
        reader_name = biz_config.get("default_quick_group", "Quick-ReaderPro")
        marker_name = "Quick-AutoAssigned"
        for gname in [reader_name, marker_name]:
            if gname not in scim_group_by_name:
                resp = scim.create_group(gname)
                scim_group_by_name[gname] = resp
                group_members_cache[resp["id"]] = set()

        reader_members = group_members_cache.get(scim_group_by_name[reader_name]["id"], set())
        marker_members = group_members_cache.get(scim_group_by_name[marker_name]["id"], set())

        for user in feishu_users:
            scim_id = scim_id_by_feishu_id.get(user["user_id"])
            if not scim_id:
                continue
            user_dept_names = set()
            for did in user.get("department_ids", []):
                display = dept_name_map.get(did)
                if display:
                    user_dept_names.add(display)
                    user_dept_names.add(display.rsplit("-", 1)[-1])
            if user_dept_names & auto_depts and scim_id not in reader_members and scim_id not in marker_members:
                scim.add_group_member(scim_group_by_name[reader_name]["id"], scim_id)
                scim.add_group_member(scim_group_by_name[marker_name]["id"], scim_id)
                reader_added += 1

    print(f"\n✓ 修复完成:")
    print(f"  新建用户: {created_users}")
    print(f"  新建组: {created_groups}")
    print(f"  新增用户-部门组关联: {added}")
    print(f"  新增 Quick-ReaderPro 分配: {reader_added}")


if __name__ == "__main__":
    main()

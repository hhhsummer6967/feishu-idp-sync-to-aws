#!/usr/bin/env python3
"""
本地验证：模拟正式环境场景（旧版代码创建的无 externalId 用户）
验证所有 200 个用户和组的绑定是否正确
"""
import sys, os, json as _json, logging, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')

SCIM_ENDPOINT = os.environ["SCIM_ENDPOINT"]
SCIM_TOKEN = os.environ["SCIM_TOKEN"]

from tests.mock_data import get_mock_users, get_mock_departments
from feishu_client import FeishuClient
from scim_client import ScimClient
from sync_engine import SyncEngine


class MockFeishuClient:
    def __init__(self):
        raw = get_mock_departments()
        self._depts = [{"id": d["department_id"], "name": d["name"],
                        "parent_id": d["parent_department_id"],
                        "open_department_id": d["open_department_id"]} for d in raw]
        self._users = get_mock_users()

    def list_departments(self, parent_id=None): return self._depts
    def list_users(self, departments=None): return self._users
    def get_department_name_map(self, d): return FeishuClient.__new__(FeishuClient).get_department_name_map(d)
    def reset_token(self): pass


config = {
    "dry_run": False,
    "email_domain_filter": "@mockcompany.com",
    "exclude_user_types": ["external", "bot"],
    "auto_assign_departments": ["后端组", "前端组", "用户产品"],
    "default_quick_group": "Quick-ReaderPro",
    "protected_groups": ["Quick-AdminPro", "Quick-AuthorPro"],
    "safety_threshold_percent": 80,
    "sns_topic_arn": "",
}

scim = ScimClient(SCIM_ENDPOINT, SCIM_TOKEN)
feishu = MockFeishuClient()
depts = feishu.list_departments()
name_map = feishu.get_department_name_map(depts)

# === Step 1: 清理 ===
print("=== Step 1: 清理旧数据 ===")
for u in scim.list_users():
    try: scim.delete_user(u["id"])
    except: pass
for g in scim.list_groups():
    try: scim.delete_group(g["id"])
    except: pass
print("清理完成")

# === Step 2: 模拟旧版代码创建所有用户（无 externalId）===
print("\n=== Step 2: 模拟旧版代码创建 200 个无 externalId 用户 ===")
mock_users = get_mock_users()
for u in mock_users:
    body = {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
        "userName": u["email"],
        "displayName": u["name"],
        "name": {"givenName": u.get("en_name", u["name"]), "familyName": u["name"]},
        "active": True,
        "emails": [{"value": u["email"], "type": "work", "primary": True}],
    }
    req = urllib.request.Request(
        f"{SCIM_ENDPOINT}/Users", data=_json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {SCIM_TOKEN}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req)
    except Exception as e:
        print(f"  Failed to create {u['email']}: {e}")
print(f"创建完成: {len(scim.list_users())} 用户")

# === Step 3: 运行 sync ===
print("\n=== Step 3: 运行 SyncEngine ===")
engine = SyncEngine(feishu, scim, config)
result = engine.run()
print(f"结果: {_json.dumps(result, indent=2, ensure_ascii=False)}")

# === Step 4: 验证所有用户-组绑定 ===
print("\n=== Step 4: 验证所有用户-组绑定 ===")
after_users = scim.list_users()
after_groups = scim.list_groups()
after_user_by_name = {u.get("userName"): u for u in after_users}
after_group_by_name = {g["displayName"]: g for g in after_groups}
group_cache = scim.get_all_group_members(after_groups)

total = len(mock_users)
ok_count = 0
fail_users = []

for u in mock_users:
    scim_u = after_user_by_name.get(u["email"])
    if not scim_u:
        fail_users.append(f"{u['email']}: 用户不存在于SCIM")
        continue
    scim_id = scim_u["id"]
    user_group_names = {n for n, g in after_group_by_name.items()
                        if scim_id in group_cache.get(g["id"], set())}
    expected = {f"Dept-{name_map[did]}" for did in u["department_ids"] if did in name_map}
    missing = expected - user_group_names
    if missing:
        fail_users.append(f"{u['email']}: 缺少组 {missing}")
    else:
        ok_count += 1

print(f"\n用户总数: {total}")
print(f"组绑定正确: {ok_count}/{total}")
if fail_users:
    print(f"失败 ({len(fail_users)}):")
    for f in fail_users[:10]:
        print(f"  ✗ {f}")
    if len(fail_users) > 10:
        print(f"  ... 共 {len(fail_users)} 个")
else:
    print("✓ 所有用户组绑定正确")

# Quick-ReaderPro 统计
reader_group = after_group_by_name.get("Quick-ReaderPro")
if reader_group:
    reader_count = len(group_cache.get(reader_group["id"], set()))
    print(f"\nQuick-ReaderPro 成员数: {reader_count}")

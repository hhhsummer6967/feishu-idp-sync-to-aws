import logging
import urllib.request
import urllib.parse
import json

logger = logging.getLogger(__name__)

BASE_URL = "https://open.feishu.cn/open-apis"


class FeishuClient:
    def __init__(self, app_id, app_secret):
        self.app_id = app_id
        self.app_secret = app_secret
        self._token = None

    def _get_tenant_token(self):
        if self._token:
            return self._token
        url = f"{BASE_URL}/auth/v3/tenant_access_token/internal"
        data = json.dumps({"app_id": self.app_id, "app_secret": self.app_secret}).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        resp = json.loads(urllib.request.urlopen(req).read())
        if resp.get("code") != 0:
            raise Exception(f"Failed to get tenant token: {resp}")
        self._token = resp["tenant_access_token"]
        return self._token

    def reset_token(self):
        """清除缓存的token，下次请求时重新获取"""
        self._token = None

    def _request(self, method, path, params=None, body=None):
        token = self._get_tenant_token()
        url = f"{BASE_URL}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        })
        resp = json.loads(urllib.request.urlopen(req).read())
        if resp.get("code") != 0:
            raise Exception(f"Feishu API error: {path} -> {resp}")
        return resp.get("data", {})

    def _paginate(self, path, params=None):
        params = params or {}
        params["page_size"] = 50
        items = []
        page_token = None
        while True:
            if page_token:
                params["page_token"] = page_token
            data = self._request("GET", path, params=params)
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                break
            page_token = data.get("page_token")
        return items

    def list_departments(self, parent_id="0"):
        """递归获取所有部门"""
        all_depts = []
        queue = [parent_id]
        while queue:
            pid = queue.pop(0)
            depts = self._paginate("/contact/v3/departments", {"parent_department_id": pid})
            for d in depts:
                all_depts.append({
                    "id": d["department_id"],
                    "name": d["name"],
                    "parent_id": d.get("parent_department_id", "0"),
                    "open_department_id": d["open_department_id"],
                })
                queue.append(d["open_department_id"])
        return all_depts

    def list_users(self, departments=None):
        """获取所有用户（遍历所有部门）"""
        if departments is None:
            departments = self.list_departments()
        dept_ids = ["0"] + [d["open_department_id"] for d in departments]
        seen_user_ids = set()
        result = []
        for dept_id in dept_ids:
            users = self._paginate("/contact/v3/users", {"department_id": dept_id, "user_id_type": "user_id"})
            for u in users:
                uid = u["user_id"]
                if uid in seen_user_ids:
                    continue
                seen_user_ids.add(uid)
                result.append({
                    "user_id": uid,
                    "name": u.get("name", ""),
                    "en_name": u.get("en_name", ""),
                    "email": u.get("email", ""),
                    "mobile": u.get("mobile", ""),
                    "department_ids": u.get("department_ids", []),
                    "is_activated": u.get("status", {}).get("is_activated", False),
                    "user_type": "employee",
                })
        logger.info(f"Fetched {len(result)} total users from {len(dept_ids)} departments")
        return result

    def get_department_name_map(self, departments):
        """构建部门ID到显示名称的映射（父部门-子部门格式）
        同时以 department_id 和 open_department_id 为 key，兼容用户的 department_ids 字段"""
        # open_department_id -> name 用于查找父部门名称
        open_id_to_name = {d["open_department_id"]: d["name"] for d in departments}
        result = {}
        for d in departments:
            parent_name = open_id_to_name.get(d["parent_id"])
            display_name = f"{parent_name}-{d['name']}" if parent_name else d["name"]
            # 用两种 ID 都建立映射
            result[d["id"]] = display_name
            result[d["open_department_id"]] = display_name
        return result

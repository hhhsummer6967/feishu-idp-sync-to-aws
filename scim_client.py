import logging
import urllib.request
import urllib.parse
import json

logger = logging.getLogger(__name__)


class ScimClient:
    def __init__(self, endpoint, token):
        self.endpoint = endpoint.rstrip("/")
        self.token = token

    def _request(self, method, path, body=None, params=None):
        url = f"{self.endpoint}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        })
        try:
            resp = urllib.request.urlopen(req)
            if resp.status == 204:
                return None
            return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            error_body = e.read().decode() if e.fp else ""
            logger.error(f"SCIM {method} {path} failed: {e.code} {error_body}")
            raise

    def _paginate(self, path, params=None):
        params = params or {}
        params["count"] = 100
        start = 1
        items = []
        while True:
            params["startIndex"] = start
            data = self._request("GET", path, params=params)
            resources = data.get("Resources", [])
            items.extend(resources)
            total = data.get("totalResults", 0)
            if not resources or start + len(resources) > total:
                break
            start += len(resources)
        return items

    # ===== Users =====

    def list_users(self):
        return self._paginate("/Users")

    def get_user_by_external_id(self, external_id):
        users = self._request("GET", "/Users", params={"filter": f'externalId eq "{external_id}"'})
        resources = users.get("Resources", [])
        return resources[0] if resources else None

    def create_user(self, user_data):
        body = {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": user_data["email"],
            "externalId": user_data["user_id"],
            "name": {
                "givenName": user_data.get("en_name") or user_data["name"],
                "familyName": user_data.get("name", ""),
            },
            "displayName": user_data["name"],
            "active": True,
            "emails": [{"value": user_data["email"], "type": "work", "primary": True}],
        }
        if user_data.get("mobile"):
            body["phoneNumbers"] = [{"value": user_data["mobile"], "type": "work"}]
        logger.info(f"SCIM CreateUser: {user_data['email']}")
        return self._request("POST", "/Users", body=body)

    def update_user(self, scim_id, user_data):
        body = {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": user_data["email"],
            "externalId": user_data["user_id"],
            "name": {
                "givenName": user_data.get("en_name") or user_data["name"],
                "familyName": user_data.get("name", ""),
            },
            "displayName": user_data["name"],
            "active": user_data.get("is_activated", True),
            "emails": [{"value": user_data["email"], "type": "work", "primary": True}],
        }
        if user_data.get("mobile"):
            body["phoneNumbers"] = [{"value": user_data["mobile"], "type": "work"}]
        logger.info(f"SCIM UpdateUser: {user_data['email']}")
        return self._request("PUT", f"/Users/{scim_id}", body=body)

    def disable_user(self, scim_id):
        body = {
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "replace", "path": "active", "value": False}],
        }
        logger.info(f"SCIM DisableUser: {scim_id}")
        return self._request("PATCH", f"/Users/{scim_id}", body=body)

    def delete_user(self, scim_id):
        logger.info(f"SCIM DeleteUser: {scim_id}")
        return self._request("DELETE", f"/Users/{scim_id}")

    # ===== Groups =====

    def list_groups(self):
        return self._paginate("/Groups")

    def get_group_by_name(self, display_name):
        groups = self._request("GET", "/Groups", params={"filter": f'displayName eq "{display_name}"'})
        resources = groups.get("Resources", [])
        return resources[0] if resources else None

    def create_group(self, display_name):
        body = {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:Group"],
            "displayName": display_name,
        }
        logger.info(f"SCIM CreateGroup: {display_name}")
        return self._request("POST", "/Groups", body=body)

    def delete_group(self, scim_id):
        logger.info(f"SCIM DeleteGroup: {scim_id}")
        return self._request("DELETE", f"/Groups/{scim_id}")

    def add_group_member(self, group_id, user_id):
        body = {
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "add", "path": "members", "value": [{"value": user_id}]}],
        }
        logger.info(f"SCIM AddMember: group={group_id} user={user_id}")
        return self._request("PATCH", f"/Groups/{group_id}", body=body)

    def remove_group_member(self, group_id, user_id):
        body = {
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "remove", "path": f'members[value eq "{user_id}"]'}],
        }
        logger.info(f"SCIM RemoveMember: group={group_id} user={user_id}")
        return self._request("PATCH", f"/Groups/{group_id}", body=body)

    def get_group_members(self, group_id):
        group = self._request("GET", f"/Groups/{group_id}")
        return {m["value"] for m in group.get("members", [])}

    def get_all_group_members(self, groups):
        """批量获取所有group的成员，返回 {group_id: set(member_ids)}
        如果list_groups已返回members则直接使用，否则逐个获取。"""
        result = {}
        for g in groups:
            gid = g["id"]
            if "members" in g:
                result[gid] = {m["value"] for m in g["members"]}
            else:
                result[gid] = self.get_group_members(gid)
        return result

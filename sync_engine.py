import logging
import boto3
import json

logger = logging.getLogger(__name__)

DEPT_GROUP_PREFIX = "Dept-"
AUTO_ASSIGNED_GROUP = "Quick-AutoAssigned"


class SyncEngine:
    def __init__(self, feishu, scim, config):
        self.feishu = feishu
        self.scim = scim
        self.config = config
        self.dry_run = config.get("dry_run", False)
        self.result = {"users_created": 0, "users_updated": 0, "users_disabled": 0,
                       "groups_created": 0, "groups_deleted": 0,
                       "members_added": 0, "members_removed": 0, "errors": []}

    def run(self):
        try:
            feishu_depts = self.feishu.list_departments()
            dept_name_map = self.feishu.get_department_name_map(feishu_depts)
            feishu_users = self._fetch_feishu_users(feishu_depts)

            scim_users = self.scim.list_users()
            scim_groups = self.scim.list_groups()

            # Build lookup maps
            scim_user_by_ext_id = {u.get("externalId"): u for u in scim_users if u.get("externalId")}
            scim_user_by_username = {u.get("userName"): u for u in scim_users if u.get("userName")}
            scim_group_by_name = {g["displayName"]: g for g in scim_groups}
            logger.info(f"SCIM state: {len(scim_users)} users ({len(scim_user_by_ext_id)} with externalId), {len(scim_groups)} groups")
            if scim_users and not scim_user_by_ext_id:
                sample = scim_users[0]
                logger.warning(f"SCIM user fields sample: {list(sample.keys())} | externalId raw: {sample.get('externalId')} | id: {sample.get('id')}")

            # Pre-cache all group memberships (avoids per-group HTTP calls)
            group_members_cache = self.scim.get_all_group_members(scim_groups)

            # Step 1: Sync users
            feishu_user_ids = set()
            scim_id_by_feishu_id = {}
            for user in feishu_users:
                feishu_user_ids.add(user["user_id"])
                scim_id = self._sync_user(user, scim_user_by_ext_id, scim_user_by_username)
                if scim_id:
                    scim_id_by_feishu_id[user["user_id"]] = scim_id

            logger.info(f"After user sync: scim_id_by_feishu_id has {len(scim_id_by_feishu_id)} entries (feishu users: {len(feishu_users)})")

            # Refresh SCIM users after creation to ensure all users are in the map
            # (newly created users may not have been in the initial scim_user_by_ext_id)
            missing = [u for u in feishu_users if u["user_id"] not in scim_id_by_feishu_id]
            if missing:
                logger.info(f"Re-fetching SCIM users to resolve {len(missing)} missing mappings")
                scim_users_refreshed = self.scim.list_users()
                scim_user_by_ext_id_refreshed = {u.get("externalId"): u for u in scim_users_refreshed if u.get("externalId")}
                for user in missing:
                    scim_u = scim_user_by_ext_id_refreshed.get(user["user_id"])
                    if scim_u:
                        scim_id_by_feishu_id[user["user_id"]] = scim_u["id"]
                    else:
                        logger.warning(f"User {user['email']} not found in SCIM after creation")

            # Step 2: Disable users no longer in Feishu
            self._disable_removed_users(scim_users, feishu_user_ids, scim_group_by_name, group_members_cache)

            # Refresh groups after user sync
            scim_groups = self.scim.list_groups()
            scim_group_by_name = {g["displayName"]: g for g in scim_groups}
            group_members_cache = self.scim.get_all_group_members(scim_groups)

            # Step 3: Sync department groups
            self._sync_department_groups(feishu_users, feishu_depts, dept_name_map,
                                        scim_group_by_name, scim_id_by_feishu_id, group_members_cache)

            # Step 4: Auto-assign Quick-ReaderPro
            self._auto_assign_permissions(feishu_users, dept_name_map,
                                          scim_group_by_name, scim_id_by_feishu_id, group_members_cache)

            # Safety check
            self._safety_check(scim_users)

        except Exception as e:
            logger.error(f"Sync failed: {e}", exc_info=True)
            self.result["errors"].append(str(e))
            self._send_alert(f"飞书同步失败: {e}")

        return self.result

    def _fetch_feishu_users(self, feishu_depts):
        users = self.feishu.list_users(feishu_depts)
        # Filter by user type
        exclude_types = self.config.get("exclude_user_types", [])
        users = [u for u in users if u.get("user_type") not in exclude_types]
        # Filter by email domain
        domain = self.config.get("email_domain_filter", "")
        if domain:
            users = [u for u in users if u.get("email", "").endswith(domain)]
        # Filter out users without email
        users = [u for u in users if u.get("email")]
        logger.info(f"Fetched {len(users)} valid users from Feishu")
        return users

    def _sync_user(self, user, scim_user_by_ext_id, scim_user_by_username=None):
        """Sync a single user. Returns SCIM user ID."""
        existing = scim_user_by_ext_id.get(user["user_id"])
        # Fallback: match by email if externalId not found (e.g. users created by old code without externalId)
        if not existing and scim_user_by_username:
            existing = scim_user_by_username.get(user["email"])
            if existing:
                logger.info(f"Matched user {user['email']} by userName (no externalId match)")
        try:
            if existing:
                scim_id = existing["id"]
                # Patch externalId if missing
                if not existing.get("externalId") and not self.dry_run:
                    self.scim.update_user(scim_id, user)
                    logger.info(f"Patched externalId for {user['email']}")
                elif self._user_needs_update(user, existing):
                    if not self.dry_run:
                        self.scim.update_user(scim_id, user)
                    self.result["users_updated"] += 1
                return scim_id
            else:
                if not self.dry_run:
                    resp = self.scim.create_user(user)
                    self.result["users_created"] += 1
                    return resp["id"]
                self.result["users_created"] += 1
                return None
        except Exception as e:
            logger.error(f"User sync error ({user['email']}): {e}", exc_info=True)
            self.result["errors"].append(f"User sync error ({user['email']}): {e}")
            return existing["id"] if existing else None

    def _user_needs_update(self, feishu_user, scim_user):
        """Check if SCIM user attributes differ from Feishu."""
        if scim_user.get("displayName") != feishu_user["name"]:
            return True
        if scim_user.get("active", True) != feishu_user.get("is_activated", True):
            return True
        scim_emails = scim_user.get("emails", [])
        scim_email = scim_emails[0]["value"] if scim_emails else ""
        if scim_email != feishu_user["email"]:
            return True
        return False

    def _disable_removed_users(self, scim_users, feishu_user_ids, scim_group_by_name, group_members_cache):
        """Disable/remove users that no longer exist in Feishu."""
        for scim_user in scim_users:
            ext_id = scim_user.get("externalId")
            if not ext_id or ext_id in feishu_user_ids:
                continue
            if not scim_user.get("active", True):
                continue

            scim_id = scim_user["id"]
            logger.info(f"User {scim_user.get('userName')} no longer in Feishu, disabling")

            # Check if user was in AdminPro
            admin_group = scim_group_by_name.get("Quick-AdminPro")
            if admin_group and scim_id in group_members_cache.get(admin_group["id"], set()):
                self._send_alert(f"Admin Pro 用户离职: {scim_user.get('userName')}")

            # Remove from all Quick-* and Dept-* groups
            for gname, gdata in scim_group_by_name.items():
                if gname.startswith("Quick-") or gname.startswith(DEPT_GROUP_PREFIX):
                    if scim_id in group_members_cache.get(gdata["id"], set()):
                        if not self.dry_run:
                            self.scim.remove_group_member(gdata["id"], scim_id)
                        self.result["members_removed"] += 1

            # Disable user
            if not self.dry_run:
                self.scim.disable_user(scim_id)
            self.result["users_disabled"] += 1

    def _sync_department_groups(self, feishu_users, feishu_depts, dept_name_map,
                                scim_group_by_name, scim_id_by_feishu_id, group_members_cache):
        """Sync Feishu departments as Dept-* groups in IAM IC."""
        # Build desired dept groups and members
        desired_groups = {}  # group_name -> set of feishu_user_ids
        for dept in feishu_depts:
            display_name = dept_name_map.get(dept["id"], dept["name"])
            group_name = f"{DEPT_GROUP_PREFIX}{display_name}"
            desired_groups[group_name] = set()

        for user in feishu_users:
            for dept_id in user.get("department_ids", []):
                dept_name = dept_name_map.get(dept_id)
                if dept_name:
                    group_name = f"{DEPT_GROUP_PREFIX}{dept_name}"
                    if group_name in desired_groups:
                        desired_groups[group_name].add(user["user_id"])
                else:
                    logger.warning(f"User {user.get('email')} dept_id={dept_id} not found in dept_name_map")

        # Create missing groups
        for group_name in desired_groups:
            if group_name not in scim_group_by_name:
                if not self.dry_run:
                    resp = self.scim.create_group(group_name)
                    scim_group_by_name[group_name] = resp
                    group_members_cache[resp["id"]] = set()
                self.result["groups_created"] += 1

        # Sync members for each dept group
        for group_name, desired_members in desired_groups.items():
            group_data = scim_group_by_name.get(group_name)
            if not group_data:
                continue
            group_id = group_data["id"]
            current_members = group_members_cache.get(group_id, set())

            desired_scim_ids = {scim_id_by_feishu_id[uid] for uid in desired_members
                                if uid in scim_id_by_feishu_id}

            # Add missing members
            for scim_id in desired_scim_ids - current_members:
                if not self.dry_run:
                    self.scim.add_group_member(group_id, scim_id)
                self.result["members_added"] += 1

            # Remove extra members
            for scim_id in current_members - desired_scim_ids:
                if not self.dry_run:
                    self.scim.remove_group_member(group_id, scim_id)
                self.result["members_removed"] += 1

        # Delete groups for departments that no longer exist
        for group_name, group_data in list(scim_group_by_name.items()):
            if group_name.startswith(DEPT_GROUP_PREFIX) and group_name not in desired_groups:
                if not self.dry_run:
                    self.scim.delete_group(group_data["id"])
                self.result["groups_deleted"] += 1

    def _auto_assign_permissions(self, feishu_users, dept_name_map,
                                  scim_group_by_name, scim_id_by_feishu_id, group_members_cache):
        """Auto-assign Quick-ReaderPro to users in configured departments."""
        auto_depts = set(self.config.get("auto_assign_departments", []))
        default_group_name = self.config.get("default_quick_group", "Quick-ReaderPro")
        protected_groups = set(self.config.get("protected_groups", []))

        # Ensure Quick-ReaderPro and Quick-AutoAssigned groups exist
        for gname in [default_group_name, AUTO_ASSIGNED_GROUP]:
            if gname not in scim_group_by_name:
                if not self.dry_run:
                    resp = self.scim.create_group(gname)
                    scim_group_by_name[gname] = resp
                    group_members_cache[resp["id"]] = set()
                self.result["groups_created"] += 1

        default_group = scim_group_by_name.get(default_group_name)
        auto_assigned_group = scim_group_by_name.get(AUTO_ASSIGNED_GROUP)
        if not default_group or not auto_assigned_group:
            return

        default_members = group_members_cache.get(default_group["id"], set())
        auto_assigned_members = group_members_cache.get(auto_assigned_group["id"], set())

        # Pre-compute all Quick-* members and protected group members from cache
        all_quick_members = set()
        for gname, gdata in scim_group_by_name.items():
            if gname.startswith("Quick-") and gname != AUTO_ASSIGNED_GROUP:
                all_quick_members.update(group_members_cache.get(gdata["id"], set()))

        protected_members = set()
        for pg in protected_groups:
            pg_data = scim_group_by_name.get(pg)
            if pg_data:
                protected_members.update(group_members_cache.get(pg_data["id"], set()))

        for user in feishu_users:
            scim_id = scim_id_by_feishu_id.get(user["user_id"])
            if not scim_id:
                continue

            # Skip users in protected groups
            if scim_id in protected_members:
                continue

            # Check if user's department is in auto-assign list
            # Match against both the display name (父-子) and the raw dept name
            user_dept_names = set()
            for did in user.get("department_ids", []):
                display = dept_name_map.get(did)
                if display:
                    user_dept_names.add(display)
                    # Also add the leaf name (part after last '-')
                    user_dept_names.add(display.rsplit("-", 1)[-1])
            dept_in_list = bool(user_dept_names & auto_depts)

            in_any_quick = scim_id in all_quick_members
            in_auto_assigned = scim_id in auto_assigned_members

            if dept_in_list:
                if not in_any_quick and not in_auto_assigned:
                    # New user, never assigned before -> auto assign
                    if not self.dry_run:
                        self.scim.add_group_member(default_group["id"], scim_id)
                        self.scim.add_group_member(auto_assigned_group["id"], scim_id)
                    self.result["members_added"] += 2
                    logger.info(f"Auto-assigned {user['email']} to {default_group_name}")
            else:
                if in_auto_assigned and in_any_quick:
                    # Was auto-assigned, dept no longer qualifies -> remove
                    if not self.dry_run:
                        self.scim.remove_group_member(default_group["id"], scim_id)
                        self.scim.remove_group_member(auto_assigned_group["id"], scim_id)
                    self.result["members_removed"] += 2
                    logger.info(f"Auto-removed {user['email']} from {default_group_name}")
                elif in_auto_assigned and not in_any_quick:
                    # Was revoked and dept not in list -> clean up marker
                    if not self.dry_run:
                        self.scim.remove_group_member(auto_assigned_group["id"], scim_id)
                    self.result["members_removed"] += 1

    def _safety_check(self, original_scim_users):
        """Alert if too many users were disabled."""
        threshold = self.config.get("safety_threshold_percent", 20)
        total = len(original_scim_users)
        if total == 0:
            return
        disabled_pct = (self.result["users_disabled"] / total) * 100
        if disabled_pct > threshold:
            msg = (f"安全告警: 本次同步禁用了 {self.result['users_disabled']}/{total} "
                   f"({disabled_pct:.0f}%) 用户，超过阈值 {threshold}%")
            logger.warning(msg)
            self._send_alert(msg)

    def _send_alert(self, message):
        """Send SNS alert."""
        topic_arn = self.config.get("sns_topic_arn")
        if not topic_arn:
            logger.warning(f"Alert (no SNS configured): {message}")
            return
        try:
            sns = boto3.client("sns")
            sns.publish(TopicArn=topic_arn, Subject="飞书同步告警", Message=message)
        except Exception as e:
            logger.error(f"Failed to send alert: {e}")

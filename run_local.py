#!/usr/bin/env python3
"""本地调试脚本 - 直接运行同步逻辑，无需部署到 Lambda"""
import json
import os
import sys
import boto3

# 添加项目目录到路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from feishu_client import FeishuClient
from scim_client import ScimClient
from sync_engine import SyncEngine

import logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')


def main():
    # --- 配置区域（按需修改）---
    region = os.environ.get("AWS_DEFAULT_REGION", "us-west-2")
    secret_name = "feishu-idc-sync-secrets"
    config_bucket = os.environ.get("CONFIG_S3_BUCKET", "")  # 填你的 bucket
    config_key = os.environ.get("CONFIG_S3_KEY", "feishu-idc-sync-config.json")
    feishu_app_id = os.environ.get("FEISHU_APP_ID", "")  # 填你的 app id
    scim_endpoint = os.environ.get("SCIM_ENDPOINT", "")  # 填你的 SCIM endpoint

    # --- 从 AWS 获取配置和密钥 ---
    session = boto3.Session(region_name=region)

    # Secrets
    sm = session.client("secretsmanager")
    secrets = json.loads(sm.get_secret_value(SecretId=secret_name)["SecretString"])

    # S3 配置文件（也可以直接读本地文件）
    if config_bucket:
        s3 = session.client("s3")
        biz_config = json.loads(s3.get_object(Bucket=config_bucket, Key=config_key)["Body"].read())
    else:
        # 直接读本地配置文件
        with open("feishu-idc-sync-config.json") as f:
            biz_config = json.load(f)

    # 强制 dry_run（本地调试安全），传入 --no-dry-run 参数可关闭
    import sys
    force_dry_run = "--no-dry-run" not in sys.argv
    biz_config["dry_run"] = force_dry_run
    if not force_dry_run:
        print("⚠️  dry_run=False，将对真实环境执行操作！")
        confirm = input("确认继续？(yes/no): ").strip().lower()
        if confirm != "yes":
            print("已取消")
            return

    config = {
        "feishu_app_id": feishu_app_id,
        "feishu_app_secret": secrets["feishu_app_secret"],
        "scim_endpoint": scim_endpoint,
        "scim_token": secrets["scim_token"],
        "sns_topic_arn": "",
        "default_quick_group": biz_config.get("default_quick_group", "Quick-ReaderPro"),
        "auto_assign_departments": biz_config.get("auto_assign_departments", []),
        "protected_groups": biz_config.get("protected_groups", []),
        "exclude_user_types": biz_config.get("exclude_user_types", ["external", "bot"]),
        "email_domain_filter": biz_config.get("email_domain_filter", ""),
        "safety_threshold_percent": biz_config.get("safety_threshold_percent", 20),
        "dry_run": biz_config["dry_run"],
    }

    print(f"=== 配置 ===")
    print(f"  dry_run: {config['dry_run']}")
    print(f"  email_domain_filter: {config['email_domain_filter']}")
    print(f"  auto_assign_departments: {config['auto_assign_departments']}")
    print()

    # --- 执行同步 ---
    feishu = FeishuClient(config["feishu_app_id"], config["feishu_app_secret"])
    feishu.reset_token()
    scim = ScimClient(config["scim_endpoint"], config["scim_token"])
    engine = SyncEngine(feishu, scim, config)

    # --- 验证部门名称映射 ---
    depts = feishu.list_departments()
    name_map = feishu.get_department_name_map(depts)
    print(f"\n=== 部门名称样例（前10个）===")
    for k, v in list(name_map.items())[:10]:
        print(f"  {k} -> Dept-{v}")

    # --- 验证用户 department_ids 能否匹配 ---
    print(f"\n=== 验证用户部门匹配 ===")
    all_users = feishu.list_users(depts)
    sample_users = all_users[:3] if all_users else []
    for u in sample_users:
        print(f"  用户: {u['email']}")
        print(f"    department_ids: {u['department_ids']}")
        for did in u['department_ids']:
            matched = name_map.get(did)
            print(f"    {did} -> {matched if matched else '❌ 未匹配'}")
    print()

    # --- 执行同步 ---
    result = engine.run()

    print(f"\n=== 同步结果 ===")
    print(json.dumps(result, indent=2, ensure_ascii=False))

    if result.get("errors"):
        print(f"\n=== 错误详情 ===")
        for err in result["errors"]:
            print(f"  - {err}")


if __name__ == "__main__":
    main()

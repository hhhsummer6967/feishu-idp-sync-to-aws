import json
import logging
import os
import boto3
from feishu_client import FeishuClient
from scim_client import ScimClient
from sync_engine import SyncEngine

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def get_secret(secret_name):
    client = boto3.client("secretsmanager")
    resp = client.get_secret_value(SecretId=secret_name)
    return json.loads(resp["SecretString"])


def get_s3_config(bucket, key):
    s3 = boto3.client("s3")
    resp = s3.get_object(Bucket=bucket, Key=key)
    return json.loads(resp["Body"].read())


def handler(event, context):
    logger.info("Starting Feishu -> IAM Identity Center sync")

    # Fixed config from environment (set by CloudFormation, rarely changes)
    feishu_app_id = os.environ["FEISHU_APP_ID"]
    scim_endpoint = os.environ["SCIM_ENDPOINT"]
    secret_name = os.environ["SECRET_NAME"]
    config_bucket = os.environ["CONFIG_S3_BUCKET"]
    config_key = os.environ.get("CONFIG_S3_KEY", "feishu-idc-sync-config.json")
    sns_topic_arn = os.environ.get("SNS_TOPIC_ARN", "")

    # Business config from S3 (editable without redeployment)
    biz_config = get_s3_config(config_bucket, config_key)

    # Secrets from Secrets Manager
    secrets = get_secret(secret_name)

    config = {
        "feishu_app_id": feishu_app_id,
        "feishu_app_secret": secrets["feishu_app_secret"],
        "scim_endpoint": scim_endpoint,
        "scim_token": secrets["scim_token"],
        "sns_topic_arn": sns_topic_arn,
        # Business config from S3
        "default_quick_group": biz_config.get("default_quick_group", "Quick-ReaderPro"),
        "auto_assign_departments": biz_config.get("auto_assign_departments", []),
        "protected_groups": biz_config.get("protected_groups", ["Quick-AdminPro", "Quick-AuthorPro", "Quick-Reader"]),
        "exclude_user_types": biz_config.get("exclude_user_types", ["external", "bot"]),
        "email_domain_filter": biz_config.get("email_domain_filter", ""),
        "safety_threshold_percent": biz_config.get("safety_threshold_percent", 20),
        "dry_run": biz_config.get("dry_run", False),
    }

    feishu = FeishuClient(config["feishu_app_id"], config["feishu_app_secret"])
    feishu.reset_token()  # 确保每次调用使用新token（防止warm start复用过期token）
    scim = ScimClient(config["scim_endpoint"], config["scim_token"])
    engine = SyncEngine(feishu, scim, config)

    result = engine.run()

    logger.info(f"Sync completed: {json.dumps(result, ensure_ascii=False)}")
    return result

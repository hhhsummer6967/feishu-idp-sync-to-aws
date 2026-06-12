# 飞书用户同步到 IAM Identity Center

## 相关文档

| 文件 | 用途 |
|------|------|
| `README.md`（本文件） | 部署操作手册：如何部署、配置、更新和调试同步服务 |
| [`飞书用户同步IAM_Identity_Center方案.md`](./飞书用户同步IAM_Identity_Center方案.md) | 方案设计文档：整体架构、同步逻辑、Group 结构设计、用户生命周期场景及管理员操作手册 |
| [`Amazon_Quick_用户权限管理说明.md`](./Amazon_Quick_用户权限管理说明.md) | Amazon Quick 权限说明：各角色（Reader Pro、Author Pro、Admin Pro 等）的功能对比、费用及与 IAM Identity Center Group 的映射关系 |

---

## 前置条件：创建飞书自建应用

### 1. 创建应用

1. 进入[飞书开放平台](https://open.feishu.cn/)，登录企业管理员账号
2. 点击**创建企业自建应用**，填写应用名称（如 `IAM Identity Center Sync`）和描述
3. 进入应用后，**凭证与基础信息** 页面获取 `App ID` 和 `App Secret`

### 2. 申请权限

进入应用的**权限管理**页面，申请以下权限（均为**只读**，无需写权限）：

| 权限标识 | 说明 | 用途 |
|---------|------|------|
| `contact:user.base:readonly` | 获取用户基本信息 | 读取姓名、英文名、状态 |
| `contact:user.email:readonly` | 获取用户邮箱 | 作为 IAM IC 登录标识 |
| `contact:department.base:readonly` | 获取部门基本信息 | 遍历所有部门构建部门树 |

> 申请后需要企业**管理员审批**，审批通过后才能生效。

### 3. 发布应用

权限审批通过后，在**版本管理与发布**中创建版本并发布，应用状态变为**线上**才可正常调用 API。

### 4. 开通通讯录权限范围

进入**权限管理 → 通讯录权限范围**，设置应用可读取的通讯录范围：
- 建议设置为**全部成员**，否则同步服务只能读取到被授权的部门
- 如有安全要求，可指定根部门，确保覆盖所有需要同步的部门

---

## 部署步骤

### 1. 创建 Secrets Manager Secret

```bash
aws secretsmanager create-secret \
  --name feishu-idc-sync-secrets \
  --secret-string '{"feishu_app_secret":"YOUR_FEISHU_APP_SECRET","scim_token":"YOUR_SCIM_TOKEN"}'
```

### 2. 编辑配置文件

修改 `feishu-idc-sync-config.json`，设置你的部门列表和邮箱域名：

```json
{
  "auto_assign_departments": ["产品部", "技术部", "数据分析部"],
  "protected_groups": ["Quick-AdminPro", "Quick-AuthorPro", "Quick-Reader"],
  "default_quick_group": "Quick-ReaderPro",
  "email_domain_filter": "@yourcompany.com",
  "exclude_user_types": ["external", "bot"],
  "safety_threshold_percent": 20,
  "dry_run": true
}
```

### 3. 上传代码和配置到 S3

```bash
# 打包代码
zip feishu-idc-sync.zip lambda_function.py feishu_client.py scim_client.py sync_engine.py config.py

# 上传代码和配置文件
aws s3 cp feishu-idc-sync.zip s3://your-bucket/
aws s3 cp feishu-idc-sync-config.json s3://your-bucket/
```

### 4. 部署 CloudFormation

```bash
aws cloudformation deploy \
  --template-file template.yaml \
  --stack-name feishu-idc-sync \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    FeishuAppId=cli_xxx \
    ScimEndpoint=https://scim.us-east-1.amazonaws.com/xxx/scim/v2 \
    CodeS3Bucket=your-bucket \
    CodeS3Key=feishu-idc-sync.zip \
    ConfigS3Key=feishu-idc-sync-config.json
```

**参数说明：**

| 参数 | 说明 | 示例 |
|------|------|------|
| CodeS3Bucket | S3 bucket 名称（纯名称，不能带路径） | `my-company-deploy` |
| CodeS3Key | 代码 ZIP 在 bucket 中的路径（默认 `feishu-idc-sync.zip`） | `feishu-idc-sync/feishu-idc-sync.zip` |
| ConfigS3Key | 配置文件在 bucket 中的路径（默认 `feishu-idc-sync-config.json`） | `feishu-idc-sync/feishu-idc-sync-config.json` |

如果文件放在 bucket 子目录下，只需修改 Key 参数，例如：

```bash
# 上传到子目录
aws s3 cp feishu-idc-sync.zip s3://my-company-deploy/feishu-idc-sync/
aws s3 cp feishu-idc-sync-config.json s3://my-company-deploy/feishu-idc-sync/

# 部署时指定带目录前缀的 Key
aws cloudformation deploy \
  --template-file template.yaml \
  --stack-name feishu-idc-sync \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    FeishuAppId=cli_xxx \
    ScimEndpoint=https://scim.us-east-1.amazonaws.com/xxx/scim/v2 \
    CodeS3Bucket=my-company-deploy \
    CodeS3Key=feishu-idc-sync/feishu-idc-sync.zip \
    ConfigS3Key=feishu-idc-sync/feishu-idc-sync-config.json
```

### 5. 首次验证（dry_run 模式）

配置文件中 `dry_run` 默认为 `true`，首次执行只输出不操作：

```bash
aws lambda invoke --function-name feishu-idc-sync --payload '{}' output.json
cat output.json
```

### 6. 正式启用

确认无误后，修改配置文件将 `dry_run` 改为 `false` 并上传：

```bash
# 编辑 feishu-idc-sync-config.json，将 "dry_run": true 改为 false
aws s3 cp feishu-idc-sync-config.json s3://your-bucket/
```

**无需重新部署 CloudFormation，下次 Lambda 执行时自动生效。**

### 7. 订阅告警

```bash
aws sns subscribe \
  --topic-arn <AlertTopicArn from stack outputs> \
  --protocol email \
  --notification-endpoint admin@yourcompany.com
```

---

## 日常配置变更

**修改业务配置不需要重新部署，只需编辑配置文件并上传到 S3：**

```bash
# 下载当前配置
aws s3 cp s3://your-bucket/feishu-idc-sync-config.json .

# 编辑（如添加新部门到自动分配列表）
# ...

# 上传回去
aws s3 cp feishu-idc-sync-config.json s3://your-bucket/

# 下次 Lambda 执行时自动生效（最多等 30 分钟）
# 或手动触发立即生效：
aws lambda invoke --function-name feishu-idc-sync --payload '{}' output.json
```

---

## 配置文件说明

| 字段 | 说明 | 示例 |
|------|------|------|
| auto_assign_departments | 这些部门的用户自动获得 Quick-ReaderPro（精确匹配部门名称，不递归子部门） | `["产品部", "技术部"]` |
| protected_groups | 同步服务日常不触碰的组（仅离职时清理） | `["Quick-AdminPro"]` |
| default_quick_group | 自动分配的默认组 | `"Quick-ReaderPro"` |
| email_domain_filter | 只同步此域名的用户 | `"@yourcompany.com"` |
| exclude_user_types | 排除的用户类型 | `["external", "bot"]` |
| safety_threshold_percent | 单次禁用超过此比例时告警 | `20` |
| dry_run | true=只输出不执行 | `true` / `false` |

**关于 `auto_assign_departments` 的匹配规则：**

- 匹配的是用户**直接所属部门**的名称，不会递归匹配父部门
- 如果组织结构为 `技术部 → 后端组 / 前端组`，配置 `"技术部"` 只匹配直接挂在技术部下的用户，不包含后端组和前端组的用户
- 如需覆盖整个技术部，需列出所有子部门：`["技术部", "后端组", "前端组"]`
- 如果用户属于多个部门，任一部门匹配即生效

---

## 更新代码

```bash
zip feishu-idc-sync.zip lambda_function.py feishu_client.py scim_client.py sync_engine.py config.py
aws s3 cp feishu-idc-sync.zip s3://your-bucket/
aws lambda update-function-code \
  --function-name feishu-idc-sync \
  --s3-bucket your-bucket \
  --s3-key feishu-idc-sync.zip
```

---

## 本地调试

使用 `run_local.py` 在本地直接运行同步逻辑，无需部署到 Lambda：

```bash
cd feishu-idc-sync

# 设置环境变量
export AWS_DEFAULT_REGION=us-west-2
export FEISHU_APP_ID=cli_xxx
export SCIM_ENDPOINT=https://scim.us-east-1.amazonaws.com/xxx/scim/v2
export CONFIG_S3_BUCKET=your-bucket  # 留空则读取本地 feishu-idc-sync-config.json

# dry_run 模式（只输出不执行，默认）
python3 run_local.py

# 正式执行（会弹出确认提示）
python3 run_local.py --no-dry-run
```

**说明：**
- 默认 `dry_run=True`，只输出不执行，安全
- `--no-dry-run` 会弹出确认提示，输入 `yes` 才真正操作
- 密钥从 Secrets Manager 获取，需要本地有 AWS credentials
- 如果不设置 `CONFIG_S3_BUCKET`，会直接读取本地的 `feishu-idc-sync-config.json`
- 确认输出正确后再部署到 Lambda 正式执行

### 验证 SCIM 用户是否有 externalId

如果发现用户和组没有关联，首先排查 SCIM 中的用户是否有 `externalId`（旧版代码创建的用户可能没有此字段）：

```bash
curl -s -H "Authorization: Bearer $SCIM_TOKEN" \
  "$SCIM_ENDPOINT/Users?count=5" | python3 -c "
import sys, json
for u in json.load(sys.stdin).get('Resources', []):
    print(u['userName'], '| externalId:', u.get('externalId'))
"
```

**结果解读：**
- `externalId: None` 或缺失 → 用户由旧版代码创建，新版代码会通过 email 兜底匹配并自动补写 externalId，重新运行 sync 即可修复
- `externalId: ou_xxx` → 正常，用户由当前版本代码创建

### 验证组绑定是否生效

```bash
curl -s -H "Authorization: Bearer $SCIM_TOKEN" \
  "$SCIM_ENDPOINT/Groups?count=10" | python3 -c "
import sys, json
d = json.load(sys.stdin)
print('总组数:', d['totalResults'])
for g in d.get('Resources', []):
    print(' ', g['displayName'], '| members:', len(g.get('members', [])))
"
```

---

## 文件结构

```
feishu-idc-sync/
├── lambda_function.py              # Lambda 入口
├── feishu_client.py                # 飞书 API 客户端
├── scim_client.py                  # SCIM 客户端
├── sync_engine.py                  # 核心同步逻辑
├── config.py                       # 配置模块
├── run_local.py                    # 本地调试脚本
├── feishu-idc-sync-config.json     # 业务配置文件（上传到 S3）
├── template.yaml                   # CloudFormation 模板
├── tests/                          # 测试
│   ├── mock_clients.py
│   └── test_sync.py
└── README.md
```

## 什么时候需要重新部署 CloudFormation

| 变更内容 | 需要重新部署？ |
|---------|-------------|
| 修改自动分配的部门列表 | ❌ 改配置文件上传 S3 |
| 修改邮箱域名过滤 | ❌ 改配置文件上传 S3 |
| 开启/关闭 dry_run | ❌ 改配置文件上传 S3 |
| 修改安全阈值 | ❌ 改配置文件上传 S3 |
| 更换飞书 App ID | ✅ 重新部署 |
| 更换 SCIM Endpoint | ✅ 重新部署 |
| 修改同步频率 | ✅ 重新部署 |
| 更新代码逻辑 | ❌ 上传新 ZIP + update-function-code |
| 轮换密钥 | ❌ 直接改 Secrets Manager |

---

## 错误排查

### 飞书 API 错误

**症状：** Lambda 日志中出现 `Feishu API error` 或 `Failed to get tenant token`

| 错误码 | 含义 | 解决方法 |
|-------|------|---------|
| `99991663` / `app_ticket` 相关 | App ID 或 App Secret 错误 | 检查 Secrets Manager 中的 `feishu_app_secret` 和 CloudFormation 参数中的 `FeishuAppId` |
| `230013` | 缺少通讯录读取权限 | 飞书开放平台 → 权限管理，确认 `contact:user.base:readonly`、`contact:user.email:readonly`、`contact:department.base:readonly` 已申请并审批通过 |
| `230006` | 通讯录权限范围不足 | 飞书开放平台 → 权限管理 → 通讯录权限范围，将范围扩大到包含目标部门 |
| `99991400` | 应用未发布或未上线 | 飞书开放平台 → 版本管理与发布，确认应用状态为**线上** |

**在飞书开放平台查看 API 调用日志：**

进入[飞书开放平台](https://open.feishu.cn/) → 选择应用 → **开发工具 → API 调用日志**，可查看每次调用的请求参数、响应码和详细错误信息，比 Lambda 日志更直接。常见用途：
- 确认 API 是否被调用到（排查网络/认证问题）
- 查看完整的错误 `msg` 字段（比错误码更具体）
- 确认权限范围是否覆盖了目标部门

**快速验证飞书 App 连通性：**

```bash
# 先获取 tenant_access_token
curl -s -X POST https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal \
  -H "Content-Type: application/json" \
  -d '{"app_id":"cli_xxx","app_secret":"YOUR_SECRET"}' | python3 -m json.tool

# 用 token 拉取根部门用户（验证通讯录权限）
TOKEN="your_tenant_access_token"
curl -s -H "Authorization: Bearer $TOKEN" \
  "https://open.feishu.cn/open-apis/contact/v3/users?department_id=0&page_size=3" | python3 -m json.tool
```

---

### 用户同步后没有出现在 Quick 权限组

**排查顺序：**

1. **确认用户已同步到 IAM IC**
   ```bash
   curl -s -H "Authorization: Bearer $SCIM_TOKEN" \
     "$SCIM_ENDPOINT/Users?filter=userName+eq+%22user@example.com%22" | python3 -m json.tool
   ```

2. **确认用户的部门在 `auto_assign_departments` 列表中**（注意是精确匹配直接所属部门名称）

3. **确认 Quick-ReaderPro 组存在于 IAM IC 并已映射到 Quick 角色**
   ```bash
   curl -s -H "Authorization: Bearer $SCIM_TOKEN" \
     "$SCIM_ENDPOINT/Groups?filter=displayName+eq+%22Quick-ReaderPro%22" | python3 -m json.tool
   ```

4. **以 dry_run 模式运行查看预期操作：**
   ```bash
   aws lambda invoke --function-name feishu-idc-sync \
     --payload '{}' output.json && cat output.json
   ```

---

### 大批量用户未同步（安全阈值触发）

**症状：** SNS 收到告警，日志中出现 `Safety threshold exceeded`

原因：单次执行中，需要禁用/删除的用户比例超过了 `safety_threshold_percent`（默认 20%）。这通常发生在组织架构大调整或首次同步数据差异很大时。

**解决：**
1. 用 dry_run 确认变更是否符合预期：`python3 run_local.py`
2. 确认无误后，临时提高阈值或手动触发：
   ```bash
   # 临时提高阈值（修改 S3 配置文件）
   aws s3 cp s3://your-bucket/feishu-idc-sync-config.json .
   # 编辑 safety_threshold_percent 为更高值（如 50）
   aws s3 cp feishu-idc-sync-config.json s3://your-bucket/
   aws lambda invoke --function-name feishu-idc-sync --payload '{}' output.json
   ```

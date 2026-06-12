# 飞书用户同步到 IAM Identity Center 方案
* 权限的问题
## 一、背景

- IAM Identity Center 支持 SCIM 协议接收用户同步
- 飞书不支持 SCIM 推送
- 需要一个中间同步服务桥接两端
- Quick 的权限管理应脱离 IdP，由 IAM Identity Center 的 Group 控制

---

## 二、设计原则

```
飞书（身份源）──► Lambda（同步服务）──► IAM Identity Center（权限管理）──► Amazon Quick
```

| 职责 | 负责方 | 说明 |
|------|--------|------|
| 身份信息（谁是谁） | 飞书 | 用户创建/离职/部门调动 |
| 用户同步 | Lambda（自动） | 飞书 → IAM IC 的用户和部门组 |
| 默认权限分配 | Lambda（自动，按配置） | 指定部门用户自动获得 Reader Pro |
| 权限升降级 | AWS 管理员（手动） | 在 IAM IC 中调整 Quick-* 组成员 |
| 角色映射 | Quick 管理员（一次性） | Group → Quick Role 的映射关系 |

**核心原则：身份来自飞书，权限归 AWS 管理。**

---

## 三、架构

```
┌──────────┐    通讯录 API     ┌──────────────────────────┐    SCIM 2.0     ┌─────────────────────┐
│          │ ◄──────────────── │                          │ ──────────────► │                     │
│  飞书    │   拉取用户/部门    │  Lambda + EventBridge    │   创建/更新/删除  │  IAM Identity Center│
│          │                   │  (每30分钟全量同步)       │                 │                     │
└──────────┘                   └──────────────────────────┘                 └──────────┬──────────┘
                                                                                       │
                                                                              Group 映射│
                                                                                       ▼
                                                                            ┌─────────────────────┐
                                                                            │   Amazon Quick      │
                                                                            │   (角色权限生效)     │
                                                                            └─────────────────────┘
```

---

## 四、IAM Identity Center Group 结构

```
IAM Identity Center Groups
│
├── 权限组（映射到 Quick 角色，控制功能权限）
│   ├── Quick-AdminPro         → Admin Pro ($40/人)
│   ├── Quick-AuthorPro        → Author Pro ($40/人)
│   ├── Quick-ReaderPro        → Reader Pro ($20/人)
│   └── Quick-Reader           → Reader (按会话)
│
├── 标记组（辅助自动化逻辑，不映射角色）
│   └── Quick-AutoAssigned     → 标记哪些用户是自动分配的
│
└── 部门组（自动同步，用于 Quick 内部数据/空间权限）
    ├── Dept-产品部
    ├── Dept-技术部
    ├── Dept-数据分析部
    └── ...
```

### 两类 Group 的区别

| | 权限组（Quick-*） | 部门组（Dept-*） |
|---|---|---|
| 管理方式 | 默认权限自动 + 升级手动 | 全自动同步 |
| 映射到 Quick 角色 | ✅ | ❌ |
| 决定能否访问 Quick | ✅ | ❌ |
| 用途 | 功能权限（能做什么） | 数据权限（能看什么） |

---

## 五、同步逻辑

### 5.1 配置项

```json
{
  "feishu_app_id": "cli_xxx",
  "feishu_app_secret": "存储在 Secrets Manager",
  "scim_endpoint": "https://scim.us-east-1.amazonaws.com/xxx/scim/v2",
  "scim_token": "存储在 Secrets Manager",
  "default_quick_group": "Quick-ReaderPro",
  "auto_assign_departments": ["产品部", "技术部", "数据分析部"],
  "protected_groups": ["Quick-AdminPro", "Quick-AuthorPro", "Quick-Reader"],
  "exclude_departments": ["财务部", "法务部"],
  "exclude_user_types": ["external", "bot"],
  "email_domain_filter": "@yourcompany.com",
  "safety_threshold_percent": 20,
  "scim_token_expiry_alert_days": 30,
  "dry_run": false
}
```

- `auto_assign_departments`：这些部门的用户自动获得 Quick-ReaderPro
- `protected_groups`：同步服务日常不触碰这些组（仅离职时自动清理）

### 5.2 每次执行的步骤

```
1. 从飞书拉取全量用户（过滤外部用户和机器人）
2. 从飞书拉取部门列表
3. 从 SCIM 获取 IAM IC 当前用户和 Group
4. 同步用户（创建/更新/禁用）
5. 同步部门组（Dept-*）成员关系
6. 执行默认权限自动分配逻辑
7. 安全检查（变更量超阈值则暂停告警）
8. 检查 SCIM Token 有效期
```

### 5.3 默认权限自动分配逻辑

**组管理策略：**

| 组 | 自动添加 | 部门变动时移除 | 离职时移除 | 管理方式 |
|---|---|---|---|---|
| Quick-AdminPro | ❌ 禁止 | ❌ 禁止 | ✅ 自动 | 仅 AWS 管理员手动 |
| Quick-AuthorPro | ❌ | ❌ | ✅ 自动 | AWS 管理员手动 |
| Quick-ReaderPro | ✅ 按部门规则 | ✅ 按 AutoAssigned 逻辑 | ✅ 自动 | 自动 + 手动 |
| Quick-Reader | ❌ | ❌ | ✅ 自动 | AWS 管理员手动 |

**核心规则：同步服务日常运行时不触碰 AdminPro / AuthorPro / Reader 组的成员关系，仅在用户离职时统一清理所有组。**

```python
for user in 飞书用户:

    # ===== 离职处理（所有组统一清理）=====
    if user.status == 离职/删除:
        从所有 Quick-* 组移除
        从 Quick-AutoAssigned 移除
        删除/禁用 IAM IC 用户
        if user 曾在 Quick-AdminPro 中:
            发送通知（"Admin Pro 用户已离职并自动移除"）
        continue

    # ===== Admin Pro 用户跳过自动分配逻辑 =====
    if user 在 Quick-AdminPro 中:
        continue  # 不做任何自动操作

    # ===== 默认权限自动分配（仅操作 ReaderPro）=====
    in_quick_group = user 在任何 Quick-* 权限组中
    in_auto_assigned = user 在 Quick-AutoAssigned 中
    dept_in_list = user 任一部门在 auto_assign_departments 中

    if dept_in_list:
        if not in_quick_group and not in_auto_assigned:
            # 新用户，从未分配过，自动分配默认权限
            加入 Quick-ReaderPro
            加入 Quick-AutoAssigned
        elif not in_quick_group and in_auto_assigned:
            # 曾经自动分配过，但被管理员手动撤销了
            # 尊重管理员决定，不再自动恢复
            pass
        elif in_quick_group:
            # 已有权限（自动分配的或管理员升级的），不动
            pass
    else:
        # 部门不在自动分配列表中
        if in_auto_assigned and in_quick_group:
            # 自动分配的用户，部门已不符合条件，移除默认权限
            从 Quick-ReaderPro 移除
            从 Quick-AutoAssigned 移除
        elif in_auto_assigned and not in_quick_group:
            # 已被撤销且部门也不在列表中，清理标记
            从 Quick-AutoAssigned 移除
        else:
            # 管理员手动分配的（AuthorPro/Reader等），不动
            pass
```

### 5.4 状态判断速查表

| 在权限组？ | 在 AutoAssigned？ | 部门在列表？ | 动作 |
|---|---|---|---|
| ❌ | ❌ | ✅ | 新用户，自动分配 Reader Pro |
| ❌ | ✅ | ✅ | 管理员已撤销，**不恢复** |
| ✅ | ✅ | ✅ | 正常自动分配状态，不动 |
| ✅ (已升级) | ✅ | ✅ | 管理员已升级，不动 |
| ✅ | ❌ | ✅ | 管理员手动分配的，不动 |
| ✅ | ✅ | ❌ | 部门不再符合，移除权限和标记 |
| ❌ | ✅ | ❌ | 清理 AutoAssigned 标记 |
| ❌ | ❌ | ❌ | 无权限，不处理 |

### 5.4 用户属性映射

| 飞书字段 | SCIM 属性 | 说明 |
|---------|-----------|------|
| user_id | externalId | 唯一标识（不变，用于匹配） |
| email | userName + emails[0].value | 登录标识 |
| name | displayName | 显示名 |
| en_name | name.givenName | 英文名 |
| department_ids | （通过 Group 成员关系体现） | 部门归属 |
| status.is_activated | active | 是否启用 |

---

## 六、用户生命周期场景

### 正常场景

| 事件 | 自动行为 | 管理员操作 |
|------|---------|-----------|
| 新员工入职（部门在列表中） | 同步用户 + 自动加入 Quick-ReaderPro | 无需操作 |
| 新员工入职（部门不在列表中） | 仅同步用户 | 如需 Quick 权限，手动加入 Quick-* 组 |
| 权限升级 | — | 将用户加入 Quick-AuthorPro |
| 权限降级 | — | 从高权限组移除 |
| 管理员撤销权限（不允许自动恢复） | 不恢复（AutoAssigned 标记阻止） | 从权限组移除，保留 AutoAssigned |
| 管理员撤销后恢复自动分配 | 下次同步自动分配 | 从 AutoAssigned 移除 |
| 部门调动（两个部门都在列表中） | 更新部门组，Quick 权限不变 | 无需操作 |
| 部门调动（从列表内到列表外） | 从 Quick-ReaderPro 移除（仅自动分配的） | 如仍需权限，手动加入 |
| 部门调动（管理员曾手动升级的用户） | 部门组更新，Quick 权限不动 | 如需变更，手动调整 |
| 员工离职（飞书删除） | 删除 IAM IC 用户，所有权限自动失效 | 无需操作 |
| 员工停用（飞书冻结） | IAM IC 用户设为 active=false | 无需操作 |
| 员工恢复 | IAM IC 用户重新激活，权限恢复 | 无需操作 |

### 边界场景

| 场景 | 处理方式 |
|------|---------|
| 用户属于多个部门，其中一个在列表中 | 只要任一部门在列表中，就自动分配 |
| 用户邮箱变更 | 通过 externalId（飞书 user_id）匹配，更新 email 属性而非删除重建 |
| 同名部门（不同层级） | Group 名称使用路径格式（如 `Dept-技术部-运维组`）或用部门 ID |
| 外部协作者/访客 | 通过 user_type 和 email_domain_filter 过滤，不同步 |
| 飞书中的机器人用户 | exclude_user_types 配置排除 |

### 安全场景

| 场景 | 处理方式 |
|------|---------|
| 组织架构重组（大批量调动） | 单次移除超过 safety_threshold_percent 时暂停并发送 SNS 告警 |
| SCIM Token 即将过期 | 剩余 <30 天时发送告警，提醒管理员轮换 |
| 同步服务故障 | 全量对比模式，恢复后自动修复所有差异；CloudWatch 告警监控 Lambda 失败 |
| 首次部署 | dry_run=true 模式先预演，确认无误后开启 |

---

## 七、管理员操作手册

### 7.1 一次性配置

| 步骤 | 操作 |
|------|------|
| 1 | 在 IAM Identity Center 中创建 Group：Quick-AdminPro、Quick-AuthorPro、Quick-ReaderPro、Quick-Reader、Quick-AutoAssigned |
| 2 | 在 Quick 管理控制台 → Manage role groups 中映射 Group 到角色 |
| 3 | 部署 Lambda 同步服务 |
| 4 | 配置 auto_assign_departments |
| 5 | 首次以 dry_run=true 运行，确认结果 |
| 6 | 关闭 dry_run，正式启用 |

### 7.2 日常操作

| 操作 | 方法 |
|------|------|
| 给某人开通 Quick（部门不在自动列表中） | IAM IC → 将用户加入 Quick-ReaderPro（不加入 AutoAssigned） |
| 升级为 Author Pro | IAM IC → 将用户加入 Quick-AuthorPro |
| 升级为 Admin Pro | IAM IC → 将用户加入 Quick-AdminPro（建议至少保持 2 人） |
| 撤销某人的 Quick 权限（保留在自动部门中） | IAM IC → 从 Quick-ReaderPro 移除，**保留 Quick-AutoAssigned**（防止下次同步恢复） |
| 撤销权限并允许未来自动恢复 | IAM IC → 从 Quick-ReaderPro 和 Quick-AutoAssigned 同时移除 |
| 恢复被撤销用户的自动分配 | IAM IC → 从 Quick-AutoAssigned 移除（下次同步会重新自动分配） |
| 新增一个部门到自动分配列表 | 修改 Lambda 配置的 auto_assign_departments |
| 查看谁是自动分配的 | 查看 Quick-AutoAssigned 组成员 |
| 查看谁被管理员撤销过 | 在 AutoAssigned 中但不在任何 Quick-* 权限组中的用户 |

**Admin Pro 管理注意事项：**
- Quick-AdminPro 组建议至少保持 2 人，防止唯一管理员离职后无人管理
- 同步服务日常不会自动添加或移除 Admin Pro 成员
- 用户离职时 Admin Pro 会被自动移除，同时发送通知提醒管理员确认交接

### 7.3 操作场景示例

**场景 A：撤销某人的 Quick 权限，且不希望自动恢复**

张三在产品部（auto_assign 列表中），管理员想撤销他的 Quick 权限：
1. 从 Quick-ReaderPro 移除
2. 保留 Quick-AutoAssigned 不动
3. 结果：同步服务看到"在 AutoAssigned 但不在权限组"→ 判定为管理员已撤销，不恢复

**场景 B：撤销后又想恢复自动分配**

管理员改变主意，想让张三重新通过自动规则获得权限：
1. 从 Quick-AutoAssigned 移除
2. 下次同步时：张三在产品部 + 不在权限组 + 不在 AutoAssigned → 视为新用户，自动分配

**场景 C：管理员手动分配（不走自动规则）**

李四在财务部（不在 auto_assign 列表中），但需要 Quick 权限：
1. 将李四加入 Quick-ReaderPro（不加入 AutoAssigned）
2. 同步服务看到"在权限组但不在 AutoAssigned"→ 判定为管理员手动分配，不干预

**场景 D：管理员升级权限**

王五当前是自动分配的 Reader Pro，需要升级为 Author Pro：
1. 将王五加入 Quick-AuthorPro
2. 可选：从 Quick-ReaderPro 移除（不移除也行，Quick 取最高权限）
3. 同步服务看到"在权限组中"→ 不动

### 7.3 SCIM Token 轮换

SCIM Token 有效期 1 年，轮换步骤：
1. IAM Identity Center → Settings → Automatic provisioning → Generate new token
2. 更新 Secrets Manager 中的 token 值
3. 删除旧 token

---

## 八、技术实现

### 8.1 AWS 资源

| 资源 | 用途 |
|------|------|
| Lambda | 同步逻辑（Python） |
| EventBridge Scheduler | 每 30 分钟触发 |
| Secrets Manager | 存储飞书 App Secret + SCIM Token |
| DynamoDB（可选） | 同步状态记录和审计日志 |
| SNS | 告警通知 |
| CloudWatch | 监控和日志 |

### 8.2 费用估算

几乎为零：
- Lambda：每月 ~1440 次调用 × <10 秒 = 免费额度内
- Secrets Manager：2 个 secret = $0.80/月
- EventBridge：免费
- SNS：免费额度内

### 8.3 飞书应用权限

| 权限 | 用途 |
|------|------|
| contact:user.base:readonly | 读取用户基本信息 |
| contact:user.email:readonly | 读取用户邮箱 |
| contact:user.department:readonly | 读取用户所属部门 |
| contact:department.base:readonly | 读取部门列表 |

---

## 九、监控告警

| 告警 | 条件 | 通知方式 |
|------|------|---------|
| 同步失败 | Lambda 执行错误 | SNS → 邮件/飞书 |
| 大批量变更 | 单次移除 >20% 用户 | SNS → 管理员确认 |
| SCIM Token 即将过期 | 剩余 <30 天 | SNS → 管理员轮换 |
| 飞书 API 异常 | 连续 3 次获取用户失败 | SNS → 排查 |

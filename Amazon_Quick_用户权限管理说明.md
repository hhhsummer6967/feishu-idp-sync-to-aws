# Amazon Quick 用户权限管理说明

## 一、角色与订阅对应关系

Amazon Quick 有 6 个用户角色，每个角色对应一个订阅级别和费用：

| 角色 | 等同订阅 | 月费 | 定位 |
|------|---------|------|------|
| **Reader Pro** | Professional | $20/user | AI 助手 + 桌面应用用户 |
| **Reader** | Quick Sight Reader | 按会话计费 | 仅查看 BI 仪表盘 |
| **Author Pro** | Enterprise | $40/user | 内容创建者（仪表盘 + 自动化） |
| **Author** | Quick Sight Author | $20/user | 仅 BI 内容创建 |
| **Admin Pro** | Enterprise | $40/user | 全功能管理员 |
| **Admin** | = Author | $20/user | 仅 BI 管理 |

> 参考：https://docs.aws.amazon.com/quick/latest/userguide/user-types.html

**另有账号级基础设施费：$250/account/month**

---

## 二、各角色能力对比

| 能力 | Reader | Reader Pro | Author | Author Pro | Admin | Admin Pro |
|------|--------|-----------|--------|-----------|-------|----------|
| 查看仪表盘和报告 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| AI 聊天助手 | ❌ | ✅ | ❌ | ✅ | ❌ | ✅ |
| **桌面应用 (Desktop)** | ❌ | ✅ | ❌ | ✅ | ❌ | ✅ |
| 浏览器/M365 扩展 | ❌ | ✅ | ❌ | ✅ | ❌ | ✅ |
| 协作空间 (Spaces) | ❌ | ✅ | ❌ | ✅ | ❌ | ✅ |
| Quick Flows 自动化 | ❌ | ✅ | ❌ | ✅ | ❌ | ✅ |
| 创建数据集和仪表盘 | ❌ | ❌ | ✅ | ✅ | ✅ | ✅ |
| Quick Automate 多步自动化 | ❌ | ❌ | ❌ | ✅ | ❌ | ✅ |
| 认证和发布资产 | ❌ | ❌ | ❌ | ✅ | ❌ | ✅ |
| 用户/账号管理 | ❌ | ❌ | ❌ | ❌ | ✅ | ✅ |

**关键结论：使用 Quick Desktop 桌面应用的用户，至少需要 Reader Pro 角色。**

---

## 三、Pro 与非 Pro 的核心区别

- **Pro 角色**（Reader Pro / Author Pro / Admin Pro）：包含 AI 能力 + 桌面应用 + 扩展
- **非 Pro 角色**（Reader / Author / Admin）：仅 BI 功能，无 AI、无桌面应用

简单理解：
- Reader Pro = AI 助手用户（能聊天、能用桌面应用，但不能创建仪表盘）
- Author Pro = Reader Pro + BI 创建者（能创建仪表盘 + 高级自动化）
- Admin Pro = Author Pro + 管理员

---

## 四、权限管理方式（IAM Identity Center 集成）

### 通过 Group 分配角色

在 Quick 管理控制台的 **Manage Users → Manage role groups** 页面，将 IAM Identity Center 的 Group 映射到 Quick 的角色：

```
IAM Identity Center Group    →    Quick 角色
─────────────────────────         ──────────
Quick-AdminPro               →    Admin Pro (Enterprise)
Quick-AuthorPro              →    Author Pro (Enterprise)
Quick-Author                 →    Author
Quick-ReaderPro              →    Reader Pro (Professional)
Quick-Reader                 →    Reader
```

### 权限生效规则

- 用户被加入已映射的 Group → 自动获得对应 Quick 权限
- 用户从所有已映射 Group 中移除 → 失去 Quick 访问权限
- 用户属于多个 Group → **取最高权限**（如同时在 Reader Pro 和 Author Pro 组，实际为 Author Pro）
- 权限变更生效时间：**5 分钟内**

### 角色升级/降级

将用户从一个 Group 移到另一个 Group 即可：

- **升级**（Reader Pro → Author Pro）：加入 Author Pro 组（可不移除原组，系统取最高权限）
- **降级**（Author Pro → Reader Pro）：从 Author Pro 组移除，确保只在 Reader Pro 组中
- **撤销访问**：从所有 Quick 相关 Group 中移除

> 参考：https://docs.aws.amazon.com/quick/latest/userguide/managing-user-access-idc.html

---

## 五、费用示例

假设 50 人使用 Quick：

| 角色 | 人数 | 单价 | 小计 |
|------|------|------|------|
| Admin Pro | 2 | $40 | $80 |
| Author Pro | 8 | $40 | $320 |
| Reader Pro | 30 | $20 | $600 |
| Reader（仅 BI） | 10 | ~$5/人（按会话上限） | ~$50 |
| 基础设施费 | — | — | $250 |
| **合计** | **50人** | | **~$1,300/month** |

不在任何 Quick Group 中的用户不产生费用。

---

## 六、常见场景

| 场景 | 推荐角色 | 费用 |
|------|---------|------|
| 需要用 Quick Desktop 做日常 AI 助手 | Reader Pro | $20/人 |
| 需要创建仪表盘给团队看 | Author Pro | $40/人 |
| 只需要看别人做好的仪表盘 | Reader | 按会话 |
| 管理 Quick 账号和用户 | Admin Pro | $40/人 |
| 只做 BI 报表不需要 AI | Author | $20/人 |

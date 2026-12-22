# National Staffing V3 · 端到端测试场景（按使用场景）

> 配套：`TEST_PLAN.md`（功能清单，做覆盖矩阵）
> 本文档：按真实业务流走端到端，每个版本发版前过一遍
> 状态：[ ] 待测 · [~] 测试中 · [x] 通过 · [!] 失败

---

## A. 创建到转化（最高频）

### 场景 A1 · partner 建 tentative → admin 转 confirmed → 同人被其它 tentative 让出并补位

**前提**：员工 X 同时在某 confirmed 候选池 + 另一 tentative 项目 T 上

**步骤**
1. [partner] 新建 tentative 项目 P，Step 3 自动匹配到 X
2. [partner] Step 4 确认创建 → P 写入 PL/Calendar（不写 Experience）
3. [admin] 进修改页，选 P，点「变为 confirmed」
4. [admin] 上传资料（可选）→ 确认转化
5. [admin] 查 T 项目：X 应被让出，自动补位 Layer1/2

**预期**
- P 的 occupancy → confirmed，status = in_progress
- P 的 Experience 写入（转化时落盘）
- T 上 X 的 tentative 占用被删，补位成功 → 日志 backfill；失败 → slot_pending P0
- **补位职级**：L1 先同级，同级无人再邻档（L1e）；仍无人再 L2 放开 Office
- 通知中心出现相关 P0（若补位失败）

**验证点**：[ ] P 转化成功 · [ ] T 补位日志 · [ ] 同级优先于邻档 · [ ] 通知中心 · [ ] Experience 落盘

---

### 场景 A2 · partner 建 tentative → 转 confirmed 失败（产能不足）→ slot_pending

**前提**：员工 X 在 P(tentative) 上 100%，同日已有 confirmed 100%

**步骤**
1. [partner] 建 tentative 项目 P，匹配 X
2. [admin] 转 confirmed → 产能校验失败

**预期**
- 转化返回错误信息（X · 100% · 真实产能不足）
- P 仍为 tentative，未写 Experience
- 无补位发生

**验证点**：[ ] 报错文案 · [ ] P 状态未变 · [ ] 无 Experience 写入

---

### 场景 A3 · partner 建 confirmed → 拒绝满 → inactive → admin 解锁 → 继续抽

**步骤**
1. [partner] 建 confirmed 项目，坑位 #1 抽签 → 拒绝（`MAX_REJECT=1`）
2. [partner] 坑位 #1 显示「已锁死」；项目 status = inactive
3. [partner] 试图改人 → 只读
4. [admin] 修改页 → 「按 Opp 解锁」→ 输入 Opp → 解锁
5. [partner] 刷新 → status = active，坑位 #1 可再抽

**预期**
- 拒绝日志 P0；unlock 日志写入
- 解锁后 reject 计数窗口清空，可重抽

**验证点**：[ ] 拒绝锁死 · [ ] inactive 只读 · [ ] admin 解锁 · [ ] 重抽成功

---

## B. 修改与锁定

### 场景 B1 · partner 改人 → 同时增删 → 疑似换人锁 → admin 解锁

**步骤**
1. [partner] 选一 active 项目，新增员工 A，删除员工 B（同次保存）
2. [partner] 保存 → 提示「疑似换人已锁定」
3. [partner] 再进项目 → 只读
4. [admin] 解锁 → partner 恢复编辑

**预期**
- 保存成功（已写入），但触发 suspected_swap P0
- status → inactive
- admin 增删不触发锁（绝对权）

**验证点**：[ ] 锁定提示 · [ ] inactive · [ ] admin 解锁恢复 · [ ] admin 不触发锁

---

### 场景 B2 · partner 改 inactive 项目只读；admin 直接编辑保存

**步骤**
1. [partner] 选 inactive 项目 → 只读卡片 + 联系管理员提示
2. [admin] 选同项目 → 「管理员特权：可直接编辑」提示
3. [admin] 改人员/日期 → 保存成功
4. [admin] 点「解锁本项目」→ partner 恢复

**预期**
- partner 不可改；admin 可改且不触发疑似换人
- 解锁后 partner 可编辑

**验证点**：[ ] partner 只读 · [ ] admin 可编辑 · [ ] admin 不锁 · [ ] 解锁恢复

---

### 场景 B3 · partner 改 office 后 rerun 保留（#17 回归）

**步骤**
1. [partner] 进修改页，选一项目，选某员工
2. 改 Office 为 SH → 点「应用」
3. 触发 rerun
4. 看 Office 是否仍为 SH

**预期**：Office 保留为 SH，不被清空

**验证点**：[ ] office 保留

---

## C. 终局

### 场景 C1 · admin 提前结束 → 后续释放 → 同 Opp 新建 confirmed 复用

**步骤**
1. [admin] 选 active 项目，结束日期 = 今天+5
2. 点「正常/提前结束」→ 二次确认
3. 看 Calendar：今天+6 起的占用已释放
4. [admin] 新建同 Opp → 仅允许 confirmed → 创建成功

**预期**
- status = finished，actual_end_date 写入
- 后续占用释放为空闲模板
- 同 Opp 复用新建 confirmed 通过

**验证点**：[ ] finished · [ ] 释放 · [ ] 复用创建

---

### 场景 C2 · admin 取消项目 → 全部释放 → 同 Opp 新建 confirmed 复用

**步骤**
1. [admin] 选 active 项目 → 「取消项目」→ 二次确认
2. 看 Calendar：本 Opp 全部占用释放
3. [admin] 新建同 Opp → 仅允许 confirmed → 创建成功

**预期**
- status = cancelled
- 全部占用释放
- 同 Opp 复用新建 confirmed 通过

**验证点**：[ ] cancelled · [ ] 全释放 · [ ] 复用创建

---

### 场景 C3 · partner 改已到期项目 → 提示延期或提前结束

**步骤**
1. [partner] 选一已到期项目（project_end < 今天，status 仍 active）
2. 看顶部提示「已到期」
3. 改结束日延期 → 保存
4. 或点「提前结束」

**预期**
- 顶部黄色「已到期」告警
- 延期后告警消失
- 提前结束走 C1 流程

**验证点**：[ ] 已到期告警 · [ ] 延期消除 · [ ] 提前结束可用

---

## D. 跨模块联动

### 场景 D1 · admin 加 leave → 同人 tentative 产能告警 → 通知中心 P0

**步骤**
1. [admin] 非项目时间管理：给员工 X 加 leave（未来 5 天 100%）
2. X 同日已有 tentative 100% → 写入后复检
3. [admin] 通知中心 → 看到 capacity_warning P0

**预期**
- leave 写入成功
- 触发 tentative 产能告警 P0
- 通知中心可见，操作日志可见

**验证点**：[ ] leave 写入 · [ ] 告警 P0 · [ ] 通知中心 · [ ] 操作日志

---

### 场景 D2 · partner 改人保存 → 通知中心出现本人 P0 → 操作日志 admin 可见

**步骤**
1. [partner] 改本人项目，触发疑似换人锁（参考 B1）
2. [partner] 通知中心 → 看到该 P0
3. [admin] 操作日志 → 看到完整 P1/P2 日志
4. [partner] 操作日志侧栏不可见

**预期**
- partner 通知中心：仅本人相关 P0
- admin 操作日志：全部
- partner 看不到操作日志模块

**验证点**：[ ] partner 通知可见 · [ ] admin 日志全量 · [ ] partner 无日志模块

---

### 场景 D3 · admin 改枚举 → partner 下次进页面下拉同步

**步骤**
1. [admin] 数据管理 → Location 新增「XM」
2. [partner] 重新进新建项目页
3. 看 Office 下拉是否含 XM

**预期**：partner 下拉同步含 XM

**验证点**：[ ] 枚举同步

---

## E. 边界与异常

### 场景 E1 · Excel 打开时写入 → PermissionError 友好提示

**步骤**
1. 用 Excel 打开 `Project List.xlsx`
2. [admin] 修改项目保存
3. 看报错

**预期**：友好提示 + 另存为新文件名

**验证点**：[ ] PermissionError 提示 · [ ] 另存

---

### 场景 E2 · 跨天 rerun 草稿不丢

**步骤**
1. [partner] 修改项目，改员工 A 日期，不保存
2. 关浏览器
3. 次日重新登录进同一项目
4. 看草稿

**预期**：草稿保留（session_state 在同一浏览器会话内有效；跨会话则清，属预期）

**验证点**：[ ] 同会话草稿保留

---

### 场景 E3 · 同秒 unlock + 后续 draw 抽签闸门

**步骤**
1. [admin] 解锁 Opp X（写 unlock 日志）
2. 立即 [partner] 在 X 上抽签
3. 看是否允许

**预期**：unlock 之后的 draw 允许；unlock 之前的旧 draw 不再算

**验证点**：[ ] 闸门按 unlock 切割

---

## F. 回归专项（本周改动）

| 场景 | 改动 | 验证点 | 结果 |
|------|------|--------|------|
| B3 | #17 office | rerun 保留 | [ ] |
| A1/C1/C2 后 | #1/#2 缓存 | 保存后立即读到新 PL | [ ] |
| D2 | #6 通知 | partner 同名仍只看本人 | [ ] |
| B1 大项目 | #3 do_save | 半年+5 人 < 3s | [ ] |
| A1 转 confirmed | #4 capacity | exclude_opp 判定正确 | [ ] |
| B2 admin 解锁面板 | #11/#12 日志 | 打开流畅 | [ ] |
| E1 体验表 | #9 | PermissionError 友好 | [ ] |
| A1 创建 | #7/#8/#16 | 日历 dtype 一致 · occ 大小写 | [ ] |

---

## 缺陷记录

| ID | 场景 | 角色 | 描述 | 复现步骤 | 严重度 | 状态 |
|----|------|------|------|----------|--------|------|
|    |      |      |      |          |        |      |

---

## 验收口径

- A/B/C 三类（核心业务流）全部通过 → 可发版
- D 类（跨模块联动）允许带条件通过
- E 类（边界）失败项回到 `CODE_REVIEW_TODO.md` 跟踪

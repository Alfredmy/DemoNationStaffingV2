
# National Staffing 重大修改规格说明（Agent 可执行版）

> **文档定位**：本文档是对 v3.02 需求文档的**修改指令集**，供 AI Agent / DS 团队直接对照执行。 **阅读顺序**：先读 v3.02 原文档建立全貌 → 读本文档第 0 章决策地图 → 按修改点逐条执行。 **标记约定**：
> 
> - `[已确认]` = 业务方已拍板，直接执行
> 
> - `[待定]` = 尚未拍板，按默认方案执行、参数可调
> 
> - `[待老板确认]` = 机制就绪，政策待上级确认
> 
> - `[代办]` = 本期不实现，规则已定留给 Vue 阶段
> 
> - `[v3.02 冲突]` = 与 v3.02 原文直接矛盾的条款，原文作废 **术语统一**：合伙人 = partner；管理员 = admin；项目组/负责人 = 该项目的 EP/EM。

---

## 0. 执行摘要（决策地图）

### 0.1 修改点一览

|   |   |   |
|---|---|---|
|修改点|一句话概括|状态|
|0. 权限与账号|轻量登录（管理员/合伙人两类），单一系统+角色开关，审批后置|已确认|
|1. 数据模型|一人一天多占用；confirmed/leave/training 按 50/100 两档消耗真实产能，tentative 检查产能不消耗、条数 ≤2|已确认|
|2. 推荐机制|系统推人不可挑选：硬过滤→产能校验→打分→排名加权随机抽 1 人；拒绝 1 次锁死|已确认|
|3. 项目状态|confirmed/tentative 二态 + 生命周期（撤销/提前结束/手动 finish）；转化触发同 Grade 自动补位；tentative 仅管理员可见|已确认|
|4. 调整机制|员工日期调整统一为区间变更 diff 模式；人员增减不限制；防绕过 = 1 周内新增+取消共存 → P1 预警 + 直接锁死|已确认（老板确认项已全部拍板）|
|5. 操作日志|单张 append-only operation_log（含 level 列）；通知中心 = log 筛选视图|已确认|

### 0.2 全局常量表（Agent 实现时统一取参）

|   |   |   |
|---|---|---|
|常量|值|用途|
|`MAX_TENTATIVE_PER_DAY`|2|同一员工同一日最多挂 2 个 tentative 项目|
|`MAX_REJECT`|1|每坑位每项目拒绝 1 次即锁死|
|`SWAP_WINDOW_DAYS`|7|疑似换人检测窗口（1 周内新增+取消共存）|
|`NOTIFY_WINDOW_DAYS`|7|通知中心默认展示最近一周（可调）|
|`HOURS_PER_DAY`|8|工作日按 8 小时计|
|`HKD_TO_CNY`|0.92|香港员工费率折算（沿用 v3.02）|
|`TIER_A_PCT`|25%|展示层"A 级推荐"标注阈值（仅展示，不参与抽取）|
|`ALLOCATION_TIERS`|{50, 100}|占用率仅允许两档|

### 0.3 数据文件全景

|   |   |   |
|---|---|---|
|文件/表|角色|来源|
|Staff List|员工主表|v3.02 不变（新增 created_by/updated_by）|
|Charge Rate|费率表|v3.02 不变|
|Project Experience|项目经历|v3.02 不变（新增 created_by/updated_by）|
|Staff Calendar|排班日历|**本修改点 1 重构**（多占用 + allocation_pct）|
|Project List|项目主表|**本修改点 3 重构**（二态 + status + 5 个新列）|
|user|账号表|**新增**（修改点 0）|
|operation_log|审计日志|**新增**（修改点 5）|

---

## 修改点 0：权限与账号 —— 轻量登录（管理员/合伙人），审批后置

### 变更概述

- **原来**（v3.02）：无任何用户/登录概念，所有人共用一个入口，所有数据全员可见可改。

- **现在**：上线**轻量登录**，只有**管理员**和**合伙人**两类账号，选定员工后直接生效；普通账号与"需合伙人审批"的规则**本版本不开放**，只埋好挂靠点，后期增量插入。

### 0.1 账号管理

新增 `user` 表：

|   |   |   |
|---|---|---|
|字段|类型|说明|
|account|str|登录名（主键）|
|password|str|原型阶段明文（内网原型；Vue 阶段换哈希）|
|role|str|admin / partner|
|name|str|显示姓名（写入 created_by / operator）|

登录后 `st.session_state["role"]` 存角色，所有页面据此做过滤与控件开关。账号增删改为**管理员专属页面**。

### 0.2 单一系统，不搭管理员平行系统

管理员 = 合伙人全部能力 + 三个增量特权（同一页面条件渲染，不复制页面）：

1. 可见 tentative 数据（`filter_by_visibility` 对合伙人过滤，tentative 行**整行隐藏**而非置灰）；

2. 项目创建/修改中可开关"**直接指定人员**"（跳过加权抽取）；

3. 修改范围不受限（全部项目可改，含 tentative）。

**普通账号预留** `[已确认]`：booking 写入的 `approval_status` 字段本阶段恒填 `approved`；普通账号上线时改写 `pending` 并走审批流。写库已收口于 `approve_and_write()`，届时只改此函数。

### 0.3 页面清单（9 项，与 v3.02 模块映射）

|     |         |          |                        |                                      |
| --- | ------- | -------- | ---------------------- | ------------------------------------ |
| #   | 页面      | 对应 v3.02 | 管理员                    | 合伙人                                  |
| 0   | 登录      | —        | ✅                      | ✅                                    |
| 1   | 项目创建    | 模块一      | ✅ 默认抽签                 | ✅ 仅抽签                                |
| 2   | 项目查询与修改 | 模块二      | ✅ 全部项目（含 tentative）无限制 | ✅ 仅 confirmed 仅自己项目；**拒绝锁死的解锁入口在本页** |
| 3   | 排班日历    | 模块三      | ✅ 全量（含 tentative 角标）   | ✅ tentative 隐藏（展示规则见 3.4）            |
| 4   | 非项目时间管理 | 模块四      | ✅                      | ✅                                    |
| 5   | 通知中心    | 新增       | ✅ 全部项目 P0/P1           | ✅ 仅自己 EP/EM 项目 P0/P1                 |
| 6   | 操作日志    | 新增       | ✅ 全量四维检索               | `[待定 #A-2]`                          |
| 7   | 账号管理    | 新增       | ✅ 专属                   | ❌                                    |
| 8   | 数据管理    | 模块五      | ✅ 专属                   | ❌                                    |

模块 0 初始化（active 员工日历补全）为**启动逻辑**（任何页面加载前执行），非页面。项目查询与修改页为"筛选→选中→展示→编辑"一页四步流，不单独设"项目展示"页。

### 0.4 基础设施三件套（写库与审计的挂靠点）

1. **操作人字段**：所有可写表（Project List、Staff Calendar、Project Experience、operation_log）的 `created_by` / `updated_by` 填**真实登录账号**（系统自动操作填 `system`）。

2. **审计日志格式**：每条日志必须含操作人、时间戳、目标表、目标行主键、操作类型、变更前后快照。格式从第一天定死（详见修改点 5）。

3. **写库收口**：所有数据写入/更新统一走单一入口函数 `approve_and_write()`（含写入 + 日志记录），禁止在 UI 回调里裸写库。后期审批流在此函数内插状态分支。

另预留统一可见性过滤函数 `filter_by_visibility(data, role)`，**所有查询模块必须经由它取数** `[已确认：tentative 仅管理员可见，本阶段启用]`。

---

## 修改点 1：数据模型 —— 一人一天多项目、百分比占用

### 变更概述

- **原来**（v3.02）：每位员工每天**只有一条**日历记录，主键 `staffNo + work_date`；`is_bookable` 是布尔值——一天要么空闲、要么被整日独占，不可能"半天项目 + 半天请假"。

- **现在**：一天可以拆分。项目、请假、培训都按**百分比占用**当日产能，仅 50/100 两档；一天可有"50% 请假 + 50% 项目"或"50% 项目 A + 50% 项目 B"。意向项目（tentative）特殊：**检查产能但不消耗产能**，按条数限流。

### 1.1 `[v3.02 冲突]` 表结构重定义

- v3.02 规定"每位员工每天只有一条记录"，主键 `staffNo + work_date`，`is_bookable` 为布尔。**全部作废。**

- 新粒度：**每行 = 员工 + 日期 + 一个项目/占用**。主键三元组 `StaffNo + work_date + Opp_code`（非项目占用 leave/training 的 Opp_code 为 None，同员工同日同种非项目占用仅一条）。

- 勾稽校验"Calendar 唯一性"改为：**同一员工同一日期同一 Opp_code 不得重复**。

- 新增字段 `allocation_pct`（float，取值仅 50 或 100）：项目、请假、培训必填；**tentative 填写用户实际需求的产能**（如该坑位需要 50% 就填 50）——该值参与产能门槛检查、该项目自身的预算校验、转化验产能与补位重抽的筛选条件，但**不参与真实产能求和**（tentative 不扣减产能）。

- `is_bookable` 字段废弃（可保留但不作任何筛选依据）。

**改造前后对照示例（同一位员工 Ethan Li）：**

原表（v3.02，一天一条、整日占用或整日空闲）：

|   |   |   |   |   |   |   |   |   |
|---|---|---|---|---|---|---|---|---|
|staff_name|StaffNo|work_date|day_type|occupancy_type|occupancy_ref|Opp_code|is_bookable|last_updated|
|Ethan Li|SHOFS13|2026/7/1|weekend|weekend|||FALSE|24/07/2026 7:16|
|Ethan Li|SHOFS13|2026/7/2|workday|engagement|PJ GS Photon #1686799 (PH)|397|FALSE|24/07/2026 7:16|
|Ethan Li|SHOFS13|2026/7/3|workday|engagement|PJ GS Photon #1686799 (PH)|397|FALSE|24/07/2026 7:16|
|Ethan Li|SHOFS13|2026/7/4|weekend|weekend|||FALSE|24/07/2026 7:16|

新表（一天可多行、每行带占用百分比；`is_bookable` 废弃不再展示）：

|            |         |           |          |                |                       |          |                |                            |
| ---------- | ------- | --------- | -------- | -------------- | --------------------- | -------- | -------------- | -------------------------- |
| staff_name | StaffNo | work_date | day_type | occupancy_type | occupancy_ref         | Opp_code | allocation_pct | 当日说明                       |
| Ethan Li   | SHOFS13 | 2026/7/2  | workday  | confirmed      | PJ GS Photon #1686799 | 397      | 50             | 半天项目 + 半天年假（合计 100，当天不可再订） |
| Ethan Li   | SHOFS13 | 2026/7/2  | workday  | leave          | AL                    |          | 50             | ↑                          |
| Ethan Li   | SHOFS13 | 2026/7/6  | workday  | confirmed      | PJ GS Photon #1686799 | 397      | 50             | 50% 产能被 confirmed 占用       |
| Ethan Li   | SHOFS13 | 2026/7/6  | workday  | tentative      | PJ Horizon #1687021   | 512      | 50             | 2 个意向挂名：不扣产能，              |
| Ethan Li   | SHOFS13 | 2026/7/6  | workday  | tentative      | PJ Vega #1687068      | 518      | 50             | 仅检查“剩余 ≥ 所需 pct” 且条数 ≤2 —— 此日已满 2 条 |

### 1.2 双轨产能模型


**核心原则**：员工一天有 100% 产能。confirmed 项目、leave、training **消耗真实产能**；tentative **只检查、不消耗**；holiday/weekend 整日不可订。

**轨道一：真实产能（confirmed + leave + training）**

- 每条记录占 `allocation_pct`（50 或 100）；

- 按员工+日期分组校验：`SUM(allocation_pct WHERE occupancy_type IN ('confirmed','leave','training')) ≤ 100`；

- 典型组合：1 个 100% confirmed ✅；2 个 50% confirmed ✅；50% leave + 50% confirmed ✅（当天不能再订）；50% training + 50% leave + 50% confirmed ❌（150%）。

**轨道二：意向（tentative，检查产能但不消耗）**

- 进入推荐/定人队列的双重门槛：`100 - 当日真实产能占用 ≥ 所需 pct` **且** 当日 tentative 条数 < `MAX_TENTATIVE_PER_DAY`；

- 校验通过并定人后**不扣减真实产能**：同一份剩余产能可同时挂在多个 tentative 上（故产能已满者不会出现在 tentative 推荐列表）；

- tentative 定人时**将用户实际需求的 allocation_pct（50/100）存入记录**——用途有四：① 该项目自身的预算校验；② 转化时验产能（`100 - 已有真实产能 ≥ 该记录的 allocation_pct`）；③ 产能缩小复检的门槛比对；④ 该员工被抽走后**系统补位/重抽时按此原始需求产能筛选候选池**；

- 一天可有“1 个 50% confirmed + max. 2 个 100% tentative”等组合（tentative 各自的 pct 为各自坑位的实际需求）。

**硬占用（holiday / weekend）**：整日固定 100%，禁止当日任何新 booking（没有"半天"概念）。

**统一判断函数**：
```
check_capacity(staffNo, date_range, occupancy_type, required_pct):
    对范围内每个工作日 d:
        if 当日为 holiday/weekend → 不可订
        if occupancy_type == 'confirmed':
            if 100 - SUM(当日 confirmed+leave+training 的 allocation_pct) < required_pct → 不可订
        if occupancy_type == 'tentative':
            if (100 - SUM(当日 confirmed+leave+training 的 allocation_pct) < required_pct)
               or (COUNT(当日 tentative 项目数) >= MAX_TENTATIVE_PER_DAY) → 不可订
    全部通过 → 可订
    注：tentative 通过校验后不写入产能求和（不扣减）
```

### 1.3 连锁影响

1. **预算校验**：confirmed 与 tentative 的定人成本均计入各自项目的预算校验，公式 `成本 = 实收费率 × 工作日天数 × 8h × allocation_pct`；同一员工可出现在多个 tentative 项目成本中（各项目独立校验，不跨项目去重）。

2. **tentative → confirmed 转化时才真正扣减产能**：转化时再次检查 `100 - 已有真实产能占用 ≥ 该 tentative 记录存储的 allocation_pct`；通过 → 转化并从其他 tentative 项目移除该员工；不通过 → 系统自动补位（降级链见修改点 3.2.3，补位候选池筛选条件 = 被移除记录的原始 allocation_pct）。

3. **推荐排序暂不按产能空闲度加分**，保留参数开关后期可启用 `[已确认]`。

4. **confirmed 定人时不通知该员工的 tentative 挂名项目**，不弹提示；转化/替换发生时系统静默处理并记日志 `[已确认]`。

5. **候选池准入（推荐算法 b1 步骤）**：tentative 项目选人时排除「产能不足者」与「已挂满 2 个 tentative 者」；confirmed 项目选人按产能求和校验。转化处理按时间戳串行执行，先转化者得 `[已确认]`。

6. **非项目时间管理（模块四）联动**：请假/培训录入新增必填项"占用比例"（50% 半天 / 100% 全天）；删除时恢复对应比例产能。

7. **产能变化触发 tentative 复检** `[已确认]`：员工新增 leave/training 使剩余产能缩小时，系统**即时**复检该员工受影响日期上的全部 tentative 挂名门槛（`剩余产能 ≥ 该 tentative 记录存储的 allocation_pct`）；不通过 → 写日志（flags=`capacity_warning`，P0）+ 告警管理员，**不自动移除**，是否清退由管理员裁决。同步触发，无需后台任务。

---

## 修改点 2：推荐机制 —— 排名加权随机抽取（系统推人，不可挑选）

### 变更概述

- **原来**（v3.02）：系统给出推荐列表，用户**自己挑人**、自己定 booking 时间。

- **现在**：用户填好坑位要求后，系统按匹配得分**加权随机抽 1 人**推送；用户只能点「确定」或「拒绝」，不能挑选。确定前数据只存内存，确认后才写库。账号与审批规则见修改点 0。

### 2.1 `[v3.02 冲突]` 交互哲学变更

**系统推人、用户只能"确定"或"拒绝"**。

### 2.2 抽取算法 `[已确认：加权随机制]`

**筛选顺序**（便宜的集合运算在前，贵的逐日产能计算在后）：

```
Step 1: 硬过滤（纯 Staff List 集合运算）
        剔除 inactive → Office（b5）→ Grade（b6）→ 得到"够格的人"
Step 2: 产能校验（b1）—— 对 Step 1 的小集合调用 check_capacity → "够格且可订的人"
Step 3: 打分（b2~b4）—— 只打分、不筛选：按 Direction/Sector/ClientType
        命中计分（每命中一项 +1 分，三维度累加）
        注：三维度全不匹配者也可留在池中，仅得 0 分、推中概率极低
Step 4: 加权随机抽取（见下）
```

**抽取算法完整计算过程：**

```
Step A: 排名 —— 幸存者按命中得分降序（并列按 StaffNo 稳定排序），rank = 1, 2, 3, …
Step B: 权重 —— weight_i = 1 / rank_i
Step C: 概率 —— P_i = weight_i / Σ weight
Step D: 轮盘赌 —— 生成随机数 u ∈ [0,1)，从第一名起累加概率，
                   累加值首次 ≥ u 的人即被推中

示例：4 人池，得分 5/4/2/0 → 排名 1~4
权重 = 1, 0.5, 0.333, 0.25（Σ=2.083）
概率 = 48% / 24% / 16% / 12%
若 u = 0.617：累加 A→0.48（不足）→ B→0.72（≥0.617，命中）→ 推送 B

```
**规模边界**：候选池 = 0 → 提示「无合适员工，请放宽 Office 限制或调整 Grade」；候选池 ≥ 1 → 加权随机照常执行（N=1 即直接推该人）。

**多坑位抽取**：逐坑位独立执行本算法（各自的 Grade/Office 硬过滤、各自的日期区间产能校验）。三条防打架/防误写规则：

1. 同一项目内，前序坑位已确认的人从后续坑位候选池剔除（同一人不得被本项目重复抽取）；

2. 后续坑位的产能校验须计入前序坑位已确认的占用（内存中先记账）；

3. **用户点击「确定」前，一切选择结果只存内存，不写数据库**；全部坑位确认完成后统一落盘（走 `approve_and_write()`）。刷新/放弃 = 未确认结果全部作废；已写入日志的拒绝记录除外（日志即时落盘）。

### 2.3 拒绝机制 `[已确认：落盘计数，≥1 即锁死]`

- 每坑位每项目允许最多 `MAX_REJECT = 1` 次拒绝（拒绝 1 次即锁死）；

- **阈值状态存文件（operation_log 落盘），不存 session**——Streamlit 刷新页面不重置计数，防刷新绕过；

- 超阈值：锁定该坑位，**解锁入口 = 管理员的项目查询与修改页**（该项目为"inactive"状态 + x需要管理员手动改为“active”；通知中心仅展示 P0 告警，不含处理按钮）；所以我们的project list中概项目的状态改为inactive --> active 

- 每次拒绝即时写入 operation_log（`action_type='reject'`，含 opp_code + 坑位标识 + 被拒员工 StaffNo，拒绝原因可选填，P0）。

---

## 修改点 3：项目状态 —— confirmed/tentative 二态与生命周期

### 变更概述

- **原来**（v3.02）：项目占用类型三档（engagement/opportunity/opportunity_tentative），无生命周期（不会作废、不能撤销、不能提前结束）。

- **现在**：项目只分 **confirmed**（已确认）和 **tentative**（意向）两态，有完整生命周期：可撤销、可提前结束、可手动 finish；意向转正时触发系统自动补位。

### 3.1 `[v3.02 冲突]` 枚举缩减与可见性

|             |         |          |                                      |
| ----------- | ------- | -------- | ------------------------------------ |
| 取值          | 含义      | 可见性      | 产能规则                                 |
| `confirmed` | 已确认项目   | 管理员、合伙人  | 消耗真实产能（修改点 1）                        |
| `tentative` | 暂定/意向项目 | **仅管理员** | 检查产能不消耗；同日 ≤ `MAX_TENTATIVE_PER_DAY` |

**tentative 可见性 `[已确认：方案 A，严格全隐]`**：`filter_by_visibility` 本阶段启用，**合伙人不可见任何 tentative booking——包括自己作为 EP/EM 的项目**（人员名单、日历挂名、项目行均隐藏）。

**tentative 修改权 `[已确认：方案 A 推论]`**：只有管理员能修改 tentative 项目；合伙人创建 tentative 后即"失明"，后续依赖 P0 通知（补位失败）与管理员线下同步。

### 3.2 状态流转规则

1. **confirmed**：定人当场生效。定人时要求**上传相关资料**（文件上传控件，存本地 uploads 目录，路径写入 `material_path`）——**必传，格式暂不限制** `[已确认]`。

2. **tentative**：定人**当场生效**——点「确定」即写库，名额立即占用（条数 +1、进入复检范围），无审批、无生效日期、无需等周四确认（周四环节转的是项目整体状态，不影响"人已在项目上"的事实）。

3. **tentative → confirmed 转化联动**（按时间戳**串行处理，先转化者得** `[已确认]`）：
    
    - 该项目 booking 的员工从**其他所有 tentative 项目**中移除；
    
    - 受影响项目由系统**自动换人入清单**（重新抽签直接生效），全程**不通知**对方 `[已确认]`；
    
    - **替换限定同 Grade**（同职级同费率，预算口径不变）`[已确认]`；不允许相邻职级顶替、不允许降占用率接替 `[已确认]`；
    
    - 分层降级（自动执行，逐层写日志）：
        
        - **Layer 1**：同 Grade + 同 Office + 产能够；
        
        - **Layer 2**：同 Grade，放开 Office 限制（全国找同职级）；
        
        - **Layer 3（全空）→ 立即补位流程** `[已确认]`：
            
            - 员工被转 confirmed 带走（时刻 A）→ 曾预定该员工的全部 tentative 项目**立即**自动补位（时刻 B，走 Layer 1→2）；
            
            - 补位失败 → **立即页内提示**（popup 弹窗，`st.toast`，仅当时在线的对应合伙人可见）`【Email待拓展：补位失败邮件通知对应合伙人】` + 写日志（`action_type='slot_pending'`，P0，进通知中心持久可见）`[已确认：邮件本期不实现，一律页内提示]`；
            
            - 同时允许该合伙人**调整方案**：改 Grade / Office / 日期后重新发起选人（走完整抽取流程 + 预算校验，改 Grade 则费率重算——与自动替换限同 Grade 的区别：自动替换是系统行为不动预算口径，人工重选是完整新 booking 预算重算）；
    
    - 联动事件全部记入双方项目日志。

4. **过期作废** `[代办：本期不实现，Vue 阶段实现]`：规则已定（周四页内提示确认 `【Email待拓展：周四统一确认提醒邮件】`、周五 17:00 作废、置 `status='expired'`、释放全部占用、记录保留），但本期原型不实现（Streamlit 无后台进程）；本期 tentative 不自动作废，由管理员手动处理状态。

5. **Opp_code 复用规则** `[已确认]`：新建项目时，若该 Opp_code 已存在且为 tentative 但已过期/作废（查重数据源 = Project List 永久保留的旧行：`Opp_code 相同 + occupancy_type='tentative' + status ∈ {expired, cancelled}`，不加新列），则新建项目**仅允许 confirmed**并要求上传资料。复用事件写日志（`action_type='opp_reuse'`，before/after 快照，P1）——**数据在表、事件在日志**。

6. **项目终局操作**：
    
    - **撤销项目**：整体取消 → `status='cancelled'`、释放全部占用、记录保留；同 Opp_code 再建仅限 confirmed `[已确认]`（并入复用规则）；
    
    - **提前结束**：录入 `actual_end_date` 时同步置 `status='finished'`；释放该日期之后的占用，之前的部分保留 `[待定 #A-3：对预算校验口径无影响，默认按已发生部分计入]`；
    
    - **正常结束** `[已确认：状态手动 + 展示层提示]`：`status='finished'` **只能手动确认**，不做到期自动修改（自动 finish 会把计划当事实、误伤延期项目）；项目列表对 `当前日期 > project_end` 且 `status='active'` 的项目**实时显示"已到期"标记**（派生值不落库，与 `is_bookable` 废弃同理：可推导的不存库）；延期 = 直接改 `project_end`（active 状态随时可改）。

### 3.3 Project List 表结构与示例

|                                          |       |                                                                       |
| ---------------------------------------- | ----- | --------------------------------------------------------------------- |
| 字段                                       | 类型    | 变更说明                                                                  |
| Opp_code                                 | str   | 主键                                                                    |
| FRR                                      | float | 不变                                                                    |
| Engagement_Name                          | str   | 命名规范 `PJ 名称 #编码`                                                      |
| EP                                       | str   | 单人（变更时追加，沿用 v3.02 规则）                                                 |
| EM                                       | str   | **多人，`/` 分隔** `[v3.02 冲突：原为单选]`；EM 非勾稽关联键，多人不影响执行                     |
| Project_direction / Client_type / Sector | 枚举    | 不变                                                                    |
| project_begin / project_end              | date  | 不变                                                                    |
| budget                                   | float | 不变                                                                    |
| occupancy_type                           | 枚举    | 缩减为 confirmed / tentative `[v3.02 冲突]`                                |
| status                                   | 枚举    | **新增**：active / cancelled / expired / finished/ inactive /in_progress |
| material_path                            | str   | **新增**：资料上传路径（confirmed 必传）                                           |
| actual_end_date                          | date  | **新增**：提前结束日期                                                         |
| created_by / updated_by                  | str   | **新增**：登录账号                                                           |


**示例数据：**

|          |     |                       |                 |                                                   |                   |             |                   |               |             |            |                |             |                    |                 |            |
| -------- | --- | --------------------- | --------------- | ------------------------------------------------- | ----------------- | ----------- | ----------------- | ------------- | ----------- | ---------- | -------------- | ----------- | ------------------ | --------------- | ---------- |
| Opp_code | FRR | Engagement_Name       | EP              | EM                                                | Project_direction | Client_type | Sector            | project_begin | project_end | budget     | occupancy_type | status      | material_path      | actual_end_date | created_by |
| 551      | 0.2 | PJ Energy #1684680    | David Lee       | Joseph Zhao / Andrew Zhou                         | Outbound          | MNC         | Business service  | 02/07/2026    | 10/07/2026  | 2000000000 | confirmed      | in_progress | uploads/551_资料.pdf |                 | admin01    |
| 397      | 0.3 | PJ GS Photon #1686799 | Sarah Thompson  | Jessica Zhang / Amanda Xu / Rachel Lin / Ethan Li | Outbound          | MNC         | Consumer & Retail | 02/07/2026    | 10/07/2026  | 2000000000 | confirmed      | in_progress | uploads/397_资料.pdf |                 | admin01    |
| 401      | 0.2 | PJ Galaxy #1687430    | Michael Johnson | Sophie Sun                                        | Outbound          | MNC         | ENR               | 02/07/2026    | 31/07/2026  | 2000000000 | confirmed      | finished    | uploads/401_资料.pdf | 20/07/2026      | partner01  |
| 338      | 0.3 | PJ Peak #1681530      | David Lee       | David Lee                                         | Outbound          | PEVC        | Healthcare        | 06/07/2026    | 10/07/2026  | 2000000000 | tentative      | in_progress |                    |                 | partner02  |
| 414      | 0.2 | PJ LF #1683115        | Daniel Huang    | Daniel Huang                                      | Outbound          | PEVC        | Food and beverage | 02/07/2026    | 10/07/2026  | 2000000000 | confirmed      | cancelled   | uploads/414_资料.pdf |                 | admin01    |

> 示例说明：551/397 为正常 confirmed 在跑项目；401 已提前结束（actual_end_date 有值、status=finished）；338 为 tentative（无资料路径）；414 已撤销（记录保留、同 Opp_code 再建仅限 confirmed）。

### 3.4 排班日历展示规则（多占用同日）`[已确认]`

- **底色只画真实产能**：confirmed 绿 / leave 黄 / training 浅橙；**100% 全色、50% 同色系浅色**；

- **tentative 上底色（仅管理员可见）：单元格右上角 `T×n`——颜色语义与双轨产能模型对齐，避免一格双色打架；

- 多项目同日：单元格内逐行显示"项目名缩写 (pct)"，超长截断，tooltip 看全量；

- 进阶选项（Vue 阶段）：plotly 甘特图，confirmed 实心条、tentative 虚线条、同日叠放。

---

## 修改点 4：项目与人员调整 —— 区间变更 + 人员增减 + 防绕过（P1 预警 + 锁死）

### 变更概述

- **原来**（v3.02）：修改项目时项目信息和人员 booking 混在同一操作里；只讨论了"延长"；无防绕过机制。

- **现在**：项目日期调整与员工 booking 调整是**两个独立操作**；员工操作统一为“日期区间变更 + 人员增减”两类；防绕过 = P1 预警 + 直接锁死（老板拍板，见 4.3）。

### 4.0 操作允许清单 `[已确认：老板已拍板全部允许]`


| 类别  | 操作                 | 是否允许                 | 备注                           |
| --- | ------------------ | -------------------- | ---------------------------- |
| 项目级 | 新增 / 取消（撤销）        | ✅ 已定（见 3.2）          | —                            |
| 项目级 | **项目前移 / 后移 / 延期** | ✅ 允许 `[已确认：老板拍板]` | 日期变更后需提示变更相关人员的booking期间     |
| 项目级 | **提前结束**           | ✅ 允许 `[已确认：老板拍板]` | 规则已定（3.2.6）                  |
| 人员级 | 人员新增 / 取消          | ✅ **不限制** `[已确认]`    | 1 周内同时存在新增与取消 → P1 预警 + **直接锁死**（见 4.3） |
| 人员级 | **人员时间前移 / 后移**    | ✅ 允许 `[已确认：老板拍板]` | 机制已就绪（4.1），老板已拍板放开           |
### 4.1 员工 booking 日期调整 —— 统一为"日期区间变更" `[已确认]`

延长、缩短、前后移动统一为**一种操作：输入新起止日期 (b', e')**，系统对日期集合做 diff，不按操作类型分别设计规则。

1. **不限制调整次数**——日期调整只改"什么时候"、不改"是谁"，无绕过抽签的通道；每次调整全量记日志（`action_type='adjust_booking'`，before/after 快照）。

2. **流程**：
```
Step 1  输入校验：b' ≤ e'；新区间须落在项目起止日期范围内
        （员工 booking 超出项目期？先改项目日期，再改 booking——
         项目时间调整与员工 booking 调整分离，沿用既定原则）

Step 2  集合 diff：
        added_dates    = 新区间 - 旧区间   （要新占的日子）
        removed_dates  = 旧区间 - 新区间   （要释放的日子）
        kept_dates     = 交集              （不动，不校验）

Step 3  对 added_dates 逐日产能校验（按本项目的 occupancy_type 走不同分支）：
        本项目是 confirmed：
          · added_dates 上剩余产能 ≥ 本 booking pct → 通过
          · 与该员工其他 confirmed 日期撞额（求和 >100）→ 拦截，
            列出冲突日期与对应项目负责人，线下协商
          · added_dates 上有该员工的 tentative 挂名 → 不拦（tentative
            不占产能），但触发既有"产能缩小复检"规则进行复检
        本项目是 tentative：
          · added_dates 上剩余产能 ≥ pct 且 tentative 条数 <2 → 通过
          · 不满足 → 重新走完整加权抽取流程，若无合适员工，直接返回要求修改条件，不存在协商

Step 4  释放 removed_dates：恢复产能/名额（tentative 则条数-1），日志记录

Step 5  预算重算：新区间工作日 × 费率 × 8h × pct，重新校验项目预算

Step 6  全部通过 → 统一落盘（原子写入，任一失败全不写）
```

### 4.2 人员增减（同一模块、独立操作）

- **新增员工**：走完整加权抽取流程（硬过滤 → 产能校验 → 打分 → 加权抽取 → 确认/拒绝，同新建项目），确认后写入并记日志（`action_type='add'`）；

- **释放员工**：释放该员工在本项目 booking 区间内的全部占用——confirmed 恢复真实产能、tentative 条数 -1（仅存在于删除项目的情况）；已发生成本保留计入项目总成本（沿用 v3.02 模块二口径）；Project Experience 沿用 v3.02 规则（从未实际上班则删经历记录，已上班则保留）；记日志（`action_type='release'`，含 before 快照）。

### 4.3 防绕过（P1 预警 + 直接锁死）`[已确认：老板拍板，由“纯审计”升级为“预警 + 拦截”]`

1. 自动检测：同一项目 `SWAP_WINDOW_DAYS` 窗口内**同时存在人员新增与取消** → 触发 **P1 预警**（flags 标记 `suspected_swap`，进通知中心）；

2. **触发即锁死**：预警的同时，**直接锁定该项目后续的人员增减操作**（add / release 一律拦截，页面提示“疑似换人已锁定，请联系管理员处理”）；若属正常操作（如项目进展超预期提前释放），由管理员核实后解锁，不阻碍正当流程的最终完成；

3. **解锁入口 = 管理员的项目查询与修改页**（与拒绝锁死共用解锁入口，见 2.3）；解锁动作本身记日志（`action_type='unlock'`，P1）。

实现说明：检测 = operation_log 单表查询（项目内窗口期 add/release 记录配对），实现成本低；锁死 = add / release 写库前检查该项目是否存在未解锁的 `suspected_swap` 预警记录。

---

## 修改点 5：操作日志与通知

### 变更概述

- **原来**（v3.02）：只有 Staff Calendar 的 `last_updated` 一个时间戳，无操作历史。

- **现在**：新增**单张** `operation_log` 表，全系统所有写操作 append 记录（谁、何时、改了哪行、改前改后），含推送等级列；通知中心 = 该表的筛选视图，**不设独立的收件箱表**。

### 5.1 表结构

存储：原型阶段 `operation_log.csv`，逐行 append；**只增不改不删**（任何"修改日志"的需求本身视为审计红旗）。

> **在执行过程中你帮我完善**

|                 |           |                                                                                                                                                                   |
| --------------- | --------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 字段              | 类型        | 说明                                                                                                                                                                |
| log_id          | str       | 递增主键                                                                                                                                                              |
| created_at      | datetime  | ISO 格式时间戳，排序键                                                                                                                                                     |
| operator        | str       | 登录账号；系统自动操作填 `system`                                                                                                                                             |
| role            | str       | 操作时角色快照（admin/partner/system）                                                                                                                                     |
| source          | str       | **manual / auto**——区分人工操作与系统自动行为，供管理员分流                                                                                                                           |
| action_type     | str       | `create / modify / adjust_booking / add / release / reject / convert / auto_replace / slot_pending / re_select / opp_reuse / expire / cancel / early_finish / unlock`（可扩展） |
| opp_code        | str       | 项目键（非项目操作留空）                                                                                                                                                      |
| staff_no        | str       | 员工键（非员工操作留空）——"按员工查历史"便利列                                                                                                                                         |
| target_table    | str       | Project List / Staff Calendar / Project Experience                                                                                                                |
| target_key      | str       | 目标行主键拼接（如 `SHOFS13\|2026-07-07\|397`）                                                                                                                             |
| summary         | str       | **模板拼接生成**（非 AI）：每个 action_type 一条写死模板 + 变量替换，如 `release → "释放 {grade} {staff}({staff_no})，项目 {opp_code}，区间 {b}~{e}"`；逐操作模板实现中定义 `[代办：后期 Agent 总结〈日志书写规范〉附录]`     |
| before_snapshot | str(JSON) | 改前行数据                                                                                                                                                             |
| after_snapshot  | str(JSON) | 改后行数据                                                                                                                                                             |
| flags           | str       | 审计标记（写入时派生，逗号分隔）：`suspected_swap` / `frequent_adjust` / `capacity_warning`；无则空                                                                                    |
| level           | str       | **推送等级 P0/P1/P2**（写入时按 action_type + flags 判定）——分级是数据本身，支持任意时间范围事后追溯                                                                                              |


### 5.2 推送分级 `[已确认：无点击处理]`

|   |   |   |
|---|---|---|
|级别|事件|展示|
|**P0**|补位失败（slot_pending）；拒绝锁死（reject 超阈值）；tentative 门槛复检不通过（capacity_warning）|通知中心展示，信息自包含，**不要求点击处理**——看完即止|
|**P1**|疑似换人（suspected_swap，**触发即锁死该项目人员增减，见 4.3**）；频繁调整（frequent_adjust）；预算超支；Opp_code 复用（opp_reuse）；解除锁死（unlock）|通知中心展示，知悉即可|
|**P2**|正常 create/modify/adjust_booking/add/release/convert；自动换人成功（auto_replace）|不进通知中心，仅档案查询|

**通知中心实现**：在"操作日志"页面，operation_log 筛选查询——`level IN (P0,P1) AND created_at ≥ 今天 - NOTIFY_WINDOW_DAYS`（默认最近一周，管理员可修改时间范围）；

**通知通用规则** `[已确认：邮件本期不实现]`：所有原设计中的邮件通知一律改为**页内提示双保险**，并以 **`【Email待拓展】`** 标记所有预留的邮件发送点——事件发生时 `st.toast` 弹窗（即时性，仅当时在线的对应人员可见）+ 写入 operation_log 对应 P0/P1 记录进通知中心（持久性，登录后必见）+"操作日志"页面展示。Vue 阶段接入真邮件服务时，在所有 `【Email待拓展】` 标记处追加邮件发送动作即可，规则不变。

**核心原则**：通知自包含，看通知即知全貌，不跳转日志页；operation_log 是档案柜（按项目/员工/类型/level 四维检索），不是告警阅读面。拒绝阈值计数、疑似换人检测、频繁调整检测均为对本表的单表查询。

---

## 修改点 6：数据结构变更速查表（供 Agent 直接执行）

|                    |                                                                                                                                                                                                                                    |         |
| ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------- |
| 表                  | 变更                                                                                                                                                                                                                                 | 详见      |
| Staff Calendar     | confirmed 与 tentative 同存一张表（`occupancy_type` 区分，转化=单条 UPDATE）；主键改 `StaffNo + work_date + Opp_code`；废弃 `is_bookable`；新增 `allocation_pct`（项目/请假/培训必填 50/100；tentative 存**实际需求产能**，用于门槛检查/预算校验/转化验产能/补位重抽筛选，但不参与真实产能求和）；双轨产能（修改点 1.2） | 修改点 1   |
| Project List       | occupancy_type 二态；新增 status / material_path / actual_end_date / created_by / updated_by；EM 多人 `/` 分隔                                                                                                                               | 修改点 3.3 |
| user（新增）           | account / password / role / name                                                                                                                                                                                                   | 修改点 0.1 |
| operation_log（新增）  | 15 列，含 level；append-only                                                                                                                                                                                                           | 修改点 5.1 |

---

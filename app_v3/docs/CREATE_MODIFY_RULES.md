# 新建项目 / 修改项目 · 业务规则说明

> 基于 `app_v3` 当前实现整理，供后续大改对照。  
> 源码主入口：`pages/staffing_app.py` → `staffing_utils/pages/create_project.py` / `modify_project.py`，逻辑在 `src/create_steps.py`、`src/modify_steps.py`、`src/recommend.py`、`src/budget.py`。

---

## 0. 共用规则（两模块都用）

### 0.1 成本与 FRR

| 项 | 规则 |
|----|------|
| 工作日 | 含首尾；周末不计；`Staff Calendar` 中 `day_type=holiday` 不计 |
| 工时 | 工作日天数 × **8** |
| 费率 | 按 Staff List 的 `Grade` + `CN_HK` 查 Charge rate；`Currency≠CNY` 时 × **0.92**（HKD→CNY） |
| FRR | **小时费率折扣系数**（非对预算打折）：有效费率 = 标准费率 × FRR |
| 坑位/成员成本 | `费率_cny × 工时 × FRR` |
| 预算通过 | `估算/精确总成本 ≤ 项目预算` |

### 0.2 智能推荐 `recommend_for_slot`

**硬过滤（必须满足）：**

1. Staff Status ≠ `inactive`
2. **Grade** 等于坑位要求
3. **Office/Location**：空 = 不限；多选 = `Location ∈ 所选`（OR）
4. **可用性**：Booking 区间内，所有 `day_type=workday` 的日历行 `is_bookable` 全为 True（有任一不可约则剔除）

**软打分（排序，不淘汰）：**

- `score = Sector匹配次数 + Direction匹配次数 + Client匹配次数`（按 Project Experience 行计数）
- 共享筛选项为空时，该项计 0
- **无任何 Experience 的员工**：仍可入池，score 固定 0

**展示：** 按 score 降序；UI 默认展示 Top 50（已选始终保留）。

### 0.3 三表写入语义（落库时）

| 表 | 含义 |
|----|------|
| **Project List** | 项目主数据（Opp_code、预算、FRR、EP/EM、行业/客户/方向、起止、occupancy_type） |
| **Staff Calendar** | 工作日占用：`is_bookable=False`；`occupancy_type` + `occupancy_ref`（项目名）+ `Opp_code` |
| **Project Experience** | 成员经历；角色：姓名=EM → `EM`，否则 `Member`；**EP 不写入 Experience** |

项目占用类型集合（修改模块清/写 Calendar 时）：`engagement` / `opportunity` / `opportunity_tentative`。

### 0.4 EP / EM 选项

- **EP**：仅 Staff List 中 `Grade = P`；若当前值不在列表中，仍保留显示（兼容历史数据）
- **EM**：全部员工姓名

---

## 1. 新建项目（模块一 · 4 步）

流程：`项目信息 → 预算初校验 → 智能推荐 → 确认创建`

### 1.1 Step 1 · 项目信息与坑位

#### 项目基本信息（必填）

| 字段 | 规则 |
|------|------|
| Engagement Name | 非空 |
| Opp. code | 非空；与 Project List `Opp_code` **不可重复**（数字会规范化再比） |
| EP / EM | 必选（非「请选择…」） |
| 预算（CNY） | 必填且 **> 0** |
| FRR | 必填；UI 范围 0～1 |
| 项目开始 / 结束 | 必填；结束 ≥ 开始 |
| Sector / Client Type / Project Direction / Occupancy Type | 必填（单选，写入项目主数据） |

#### 共享要求（多选，用于推荐打分）

- Sector / Client Type / Project Direction **多选**
- **空 = 该项打分记 0**（不是硬过滤）
- 与上方项目单选字段独立：单选进 Project List；多选进推荐打分

#### 个人要求 · 坑位表

| 项 | 规则 |
|----|------|
| 数量 | 至少 **1** 个坑位 |
| Grade | 每坑位必填 |
| Office | **多选**；空 = 不限 |
| Booking 开始/结束 | 结束 ≥ 开始 |
| 默认日期 | 项目开始=今天，结束=今天+7；坑位默认跟随项目起止 |
| 跟随规则 | 改项目起止时：坑位日期仍等于「改前项目日期」的自动跟随；已手改的不覆盖 |
| 新加坑位 | Office 默认空（不限）；日期用当前项目起止 |

**门禁：** Step 1 校验不通过 → 禁止进入 Step 2。

---

### 1.2 Step 2 · 预算初校验

| 项 | 规则 |
|----|------|
| 估算口径 | 按坑位 Grade，**一律按 CN 费率**估算（尚未选人） |
| 日期 | 用坑位 Booking 起止 |
| 门禁 | **未通过禁止进入 Step 3** |

---

### 1.3 Step 3 · 智能推荐

| 项 | 规则 |
|----|------|
| 候选 | 每坑位调用 `recommend_for_slot(grade, offices, begin, end, sectors, directions, client_types)` |
| 互斥 | 同一员工不可被多个坑位同时选中（已选从其他坑位候选中剔除） |
| Booking | 每坑位可再调 Booking 起止（默认=坑位表日期）；**精确成本用这里的日期** |
| 推荐日期 | 当前实现用坑位表 begin/end 做可用性过滤（Step3 改 Booking **不重算**可用性，仅影响后续成本） |

---

### 1.4 Step 4 · 二次校验与创建

| 项 | 规则 |
|----|------|
| 精确成本 | 用**已选员工**真实 `Grade` + `CN_HK` + Step3 Booking 日期 + FRR |
| 重复员工 | 同一 StaffNo 占多坑位 → 阻断创建 |
| 须有成员 | 至少选中 1 人 |
| 门禁 | 预算通过 **且** 无重复 **且** 有成员 → 才允许「创建项目」 |

#### 创建落库 `do_create`

1. 再次校验 Opp 不重复、StaffNo 不重复  
2. **Project List** 追加一行  
3. **Staff Calendar**：对每个已选人，Booking 内每个工作日写占用（周末/假日跳过）  
4. **Project Experience**：每人一行；EM 匹配姓名写 `EM`，否则 `Member`  
5. 清数据缓存  

---

## 2. 修改项目（模块二 · 3 步）

流程：`筛选与修改 → 预算校验 → 确认修改`

**总原则：Step 1 只改 session 草稿；仅 Step 3 确认且预算通过后才写三表。**

### 2.1 Step 1 · 筛选与修改

#### 筛选条件（可空）

- 项目名称（模糊）、Opp. code（包含）、EP（模糊）
- Sector（包含）、Direction（精确）、Client Type（精确）、Occupancy Type（精确）

#### 项目信息可编辑

- 可改：名称、EP、EM、预算、FRR、Occupancy Type、起止、Sector、Client、Direction  
- **Opp. code 锁定不可改**（主键）

#### 人员 Booking（草稿）

| 能力 | 规则 |
|------|------|
| 数据来源 | 从 Calendar 中本 Opp 的项目占用（engagement/opportunity/opportunity_tentative）种子草稿 |
| 调整日期 | 「应用日期」写入草稿（`dirty=True`）；未应用前，非新增员工会随 Calendar 同步 |
| Office | 调整 Booking 时为**单选**（写草稿 OFS）；新增推荐筛选用**多选** |
| 删除员工 | 进 `removed` 列表（草稿）；未落库 |
| 新增员工 | 打开推荐抽屉；确认后进草稿（`is_new=True`），**未写 Calendar** |
| 甘特窗口 | 默认：项目开始−1 周 ～ 结束+2 周；草稿超窗则自动扩展 |
| 甘特颜色 | engagement / opportunity / leave / training 等（项目占用以草稿为准） |

#### 新增员工推荐（抽屉）

与新建类似：`recommend_for_slot(Grade, Offices多选, begin, end, sectors, directions, clients)`  

- Office 空 = 不限  
- Sector / Direction / Client 打分多选，默认带当前项目单值，可改  
- 排除已在本项目活跃成员  
- 加入草稿时 OFS = **员工本人 Location**（筛选条件不写死为 OFS）

**门禁：** Step 1→2 **不**因预算阻断（可随时下一步）。

---

### 2.2 Step 2 · 预算校验（草稿）

成本合计包括：

| 类别 | 规则 |
|------|------|
| 已发生（删除） | 被删且非「新增草稿」的原成员：原 Booking **开始～min(原结束, 今天)** 的成本仍计入 |
| 在项（草稿） | 当前活跃成员：按草稿 Booking 全区间计成本 |
| 新增（草稿） | 同上，按草稿区间计；用员工真实 `CN_HK` |

| 项 | 规则 |
|----|------|
| UI 提示 | 超预算显示 **warning**（不在 Step2 按钮层禁用下一步） |
| 真正门禁 | **预算未通过 → `do_save` 拒绝写 Calendar** |

---

### 2.3 Step 3 · 确认并保存 `do_save`

| 项 | 规则 |
|----|------|
| 前置 | `tsns_mp_budget_ok == True`，否则返回错误、不落库 |
| Project List | 更新该 Opp 行（名称/EP/EM/预算/FRR/日期/行业/客户/方向/occupancy_type） |
| Staff Calendar | ① 删除本 Opp 全部项目占用；② 释放无替代的工作日为可约；③ 按活跃草稿重写占用 |
| Project Experience | 删除本 Opp 旧成员行，按活跃草稿重写（EM/Member 规则同新建） |
| 收尾 | 清缓存；清该 Opp 的 drafts / removed |

---

## 3. 新建 vs 修改 · 关键差异对照

| 维度 | 新建 | 修改 |
|------|------|------|
| 步数 | 4 | 3 |
| Opp | 新建且唯一 | 锁定不可改 |
| 预算初估 | 按坑位、强制 CN | 无坑位；按草稿真实 CN_HK |
| 预算门禁 | Step2 卡下一步；Step4 卡创建 | Step2 可前进；**保存时**卡 |
| 人员模型 | 坑位 → 选人 | 在项成员草稿 + 增删改期 |
| 删除成本 | 无 | 删除在项员工仍计「已发生至今天」成本 |
| Calendar 写 | 追加占用 | 先清本 Opp 项目占用再重写 |
| 推荐 Office | 坑位多选 | 新增抽屉多选；改期 Office 单选 |
| 落库时机 | 点「创建项目」 | 点「确认修改并保存」 |

---

## 4. 已知实现细节 / 改版时注意点

1. **新建 Step2 初估一律 CN**，选到 HK 员工后 Step4 才会用 HK 费率折算——初估与精确可能不一致。  
2. **新建 Step3 改 Booking 日期不重跑可用性推荐**（仍用坑位表日期筛人）。  
3. **共享多选 vs 项目单选**：两套字段，改版时勿混为一谈。  
4. **Experience 打分是「匹配次数」不是 0/1**，多人多项目经历会抬高分。  
5. **修改删除**：Calendar 要等保存才释放；草稿阶段甘特已不显示该人。  
6. **Session 前缀**：所有 key 使用 `tsns_`，与 Series 其他 App 隔离。  
7. UI 文案仍有「示意 / 不含业务逻辑」——以本文规则 + 代码为准。

---

## 5. 建议改版时优先对齐的问题清单（可选）

- [ ] 新建初估是否应按「假设 Location / CN_HK」或默认费率策略调整？  
- [ ] Step3 Booking 变更是否应触发重新可用性校验？  
- [ ] 修改模块「已发生成本」口径是否符合财务预期？  
- [ ] Opp 唯一性是否应按 `Opp_code + occupancy_type` 复合键？  
- [ ] EP 是否应写入 Experience？  
- [ ] 推荐硬过滤是否要加入 Sector/Client/Direction（目前仅为打分）？

---

*文档生成自当前 `app_v3` 代码行为；改代码后请同步更新本节。*

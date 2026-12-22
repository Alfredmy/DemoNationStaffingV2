# Timesheet 工时差异 Notes 生成规则

> 工作文档 · 用于实现「按周对比计划 vs 实际，自动生成 Notes 与跟进清单」

---

## 1. 范围与前提

| 项 | 说明 |
|----|------|
| 基表 | **Staffing 计划表**为基准，只保留计划表里的人；实际表里多出的人忽略 |
| 输入频率 | 每次一周 Staffing 计划表 + 一份实际工时表（可含多周，按日期过滤） |
| 实际表周口径 | 按 **Week Ending = 本周五** 读取；再按 **Work Date ∈ 业务周 7 天** 计入本周合计 |
| 业务周定义 | **上周六、日 + 本周一～五**；Week Ending = 本周五。计划表推断：各日映射后取众数（并列取较晚周五） |
| Notes 日期列 | 固定输出 **周六～周五** 共 7 列（及对应「实际」列）；Staffing 无该日则为空白 |
| MISSING / 全周 GA | 仍只看 **周一～周五**；周末差异走逐日对比 / Missing hour |
| 不做 | Staffing 回写（Phase 4 不做）；表外原因（项目开 code 时间、邮件沟通等）不自动生成 |
| AI | **不使用**，全部规则引擎 |

---

## 2. 数据源

### 2.1 计划表（Staffing）

- 走颜色 occupancy 解析（现有 `calendar_comparison` 逻辑）
- 绿（深绿 #00FF00 / 浅绿 #DAF2D0）= chargeable，含 UT% 文本时按比例拆
- 黄/红/粉 = 休假
- 蓝 = 培训
- 橙/空白/其它 = GA
- 输出每人每日：`plan_time` / `plan_leave` / `plan_training` / `plan_ga`

### 2.2 实际表（Timesheet）

| 列 | 用途 |
|----|------|
| Staff No. | 匹配计划表 |
| Week Ending Date | 确定属于哪一周 |
| Work Date | 区分本周 vs 跨周 |
| Chargeable Hours | 实际工时 |
| Leave | 实际休假 |
| Training | 实际培训 |
| Internal Project + Administrative + Engagement Development + Other | 合计为实际 GA |

### 2.3 实际行拆分

```
本周行 = Work Date 在业务周内（上周六～本周五）
跨周行 = Work Date 不在业务周（更早或其它周）
```

- Staffing 计划 **只和「本周行」对比**（含上六/日实际）
- 跨周行单独标出，不参与 delta 计算

---

## 3. 前置计算（每人 × 本周）

| 字段 | 公式 |
|------|------|
| `plan_time` | 计划 chargeable 小时（含 UT% 拆分） |
| `plan_leave` | 计划休假小时 |
| `plan_training` | 计划培训小时 |
| `plan_ga` | 计划 GA 小时 |
| `act_chargeable` | 本周行 Chargeable 合计 |
| `act_leave` | 本周行 Leave 合计 |
| `act_training` | 本周行 Training 合计 |
| `act_ga` | 本周行 GA 四列合计 |
| `delta` | `act_chargeable − plan_time` |
| `NonCharge` | `（该员工业务周非灰天数 × 8）− act_chargeable − act_leave`；非灰 = Staffing 非 weekend/holiday（白底空白计入）；无上周六/日列视为灰不计（按人，可为负） |
| `cross_week_hours` | 跨周行 Chargeable + Leave 合计 |

业务周日期集合 = Week Ending 对应的上周六～本周五（7 天）；核心工作日 = 其中周一～周五。

---

## 4. Pass A — 完整性检查（Follow-up 原因码）

**目的：找出需要联系员工复核的情况。** 可多选。

### 4.1 原因码定义

| 原因码 | 条件 | Notes 话术 | 优先级 |
|--------|------|------------|--------|
| `CROSS_WEEK` | 存在 Work Date 不在本周的实际行 | `补填 X月X日–X月X日 timesheet（Xh）` | 1 |
| `MISSING_FULL_WEEK` | plan 任意类 > 0 且 每个工作日的本周行四类合计 = 0 | `本周未填 timesheet` | 2 |
| `MISSING_PARTIAL` | 存在工作日 D：计划当日有占用 且 当日本周行合计 = 0，且非整周未填 | `周X/周Y没填 timesheet` | 3 |
| `LEAVE_NOT_CHARGED` | `plan_leave > 0 且 act_leave ≈ 0` | `没 charge 休假` | 4 |
| `FULL_WEEK_GA` | 实际 5 天均为 GA-only（有填、无 C/T/L），且计划至少 1 天有 charge/leave/training | `全周 GA 但计划有非 GA，请核对` | 5 |
| `OTHER_REVIEW` | 所有已知原因码都没命中，且 逐日类别（charge/leave/training/ga）与计划不一致 | `计划与实际 chargeable 差异 Xh，请核对` / `实际与计划不一致，请核对` | 6 |

### 4.2 命中规则

- 原因码 **可多选**（如同时 MISSING_PARTIAL + LEAVE_NOT_CHARGED）
- **CROSS_WEEK 优先**：若 CROSS_WEEK 命中且本周行全为 0，只写跨周补填，不重复写「未填」
- **MISSING_FULL_WEEK 命中时跳过 Pass B**（无数据可对比内容差异）
- 命中任一原因码 → `Follow-up = YES`；否则 `NO`

### 4.3 不自动检测的情况（人工判断）

- **WRONG_CODE_SUSPECT**（计划 engagement 但实际进 Internal/Admin）：**不自动判**，留给人工
- **哺乳假等固定假**：当普通 leave 差异处理，不单独标

---

## 5. Pass B — 内容差异（Notes 事实句 + 更新建议）

**仅在未命中 `MISSING_FULL_WEEK` 时执行。** 只拿「本周行」算。

### 5.1 触发条件

> **新设计（结论 + 明细）**：Pass B 只产出「结论」级事实（UT%、OT）；逐日实际明细由统一逻辑拼接，**所有有差异且有实际数据的行都给**，替代旧的 training/leave/GA/plan-empty 碎片句。

| 触发 | Notes 事实句（结论） | 建议更新 Staffing |
|------|----------------------|-------------------|
| UT%：有 charge 天的实际 charge 一致且落在 {50,60,65,75,80,100}±2%，非 100%；与计划 UT（`plan_time / (计划有 charge 的天数×8)`）差 > 0% | `timesheet按 UT N% 填写` | 是（已被 daily_mismatch 覆盖） |
| OT（按天：每个工作日 chargeable 超过 8h 的部分累加，> 0） | `OT Xh` | 否 |

### 5.2 逐日明细（detail）

对所有「对不上」的行（命中任一原因码 或 daily_mismatch）且有本周实际数据，输出逐日实际填写：

```
周一 C 8h，周二 G 8h，周三 0h，周四 C 4.8h G 3.2h，周五 L 8h
```

- 类别码：`C`=Chargeable / `G`=GA / `T`=Training / `L`=Leave
- 一天多类别空格连：`周一 C 4.8h G 3.2h`
- 0 小时天显示 `周X 0h`（不省略）
- MISSING_FULL_WEEK（无本周实际）不输出明细

### 5.3 无差异

全部一致 → Notes 为空，`建议更新 Staffing = 否`。

---

## 6. 拼接规则

### 6.1 Notes 列（结论）

```
Notes = [结论] + [. 更新Staffing]
```

- **结论** = Pass A 完整性句 + Pass B 汇总事实（UT%、OT），用「，」连接
- 末尾按需追加 `. 更新Staffing`
- 不编造表外原因

### 6.2 实际明细（5 列逐日实际填写）

拆为 `周一实际`…`周五实际` 5 列，每格内容为该日实际填写：

```
C 8h / C 4.8h G 3.2h / 0h
```

- 类别码 `C/G/T/L`；一天多类别空格连；0 小时天显示 `0h`（计划周六/日为空时对应实际列留空，不写 `0h`）
- **不匹配日整格字体标蓝 `#1E49E2`**（字号 9）：该日 plan 与 actual 任一类别不一致
- 标蓝仅用于**内容差异行**（OTHER_REVIEW、LEAVE_NOT_CHARGED 等）
- **CROSS_WEEK / MISSING_FULL_WEEK / MISSING_PARTIAL 行不标蓝**（完整性问题，不标）
- CROSS_WEEK 行实际明细列留空；MISSING_FULL_WEEK 留空

### 6.3 建议更新 Staffing

```
建议更新 = daily_mismatch（逐日类别与计划不一致）
          且 未命中 CROSS_WEEK / MISSING_FULL_WEEK / MISSING_PARTIAL
```

- 内容差异（含 UT 差异）→ 建议更新
- 跨周、未填的情况要先解决完整性再谈改计划
- **OT 不触发更新**（计划没错，是实际多干）

---

## 7. 输出表结构（单周）

与 dummy 表对齐，每人一行：

| 列 | 来源 |
|----|------|
| **Region** / **location** / Staff No. / Staff / **Grade** / Week Ending | Staffing（location 取 Loca-tion 原值；Region 由其映射；Grade 取自 D 列） |
| 周六～周五 | Staffing 日格内容（无数据留空；调休周末有占用则显示）；区段最左/最右竖线加粗 |
| 周六实际～周五实际 | 逐日实际填写，不匹配日整格标蓝 #1E49E2（字号 9）；区段最左/最右竖线加粗；计划周六/日为空时对应实际不写 `0h`（留空；有真实工时仍显示） |
| 【Actual】chargeable hours | 本周行 Chargeable 合计（默认隐藏） |
| 【Actual】Leave | 本周行 Leave 合计（默认隐藏） |
| 【Cal】Non-chargeable | `该员工业务周非灰天数 × 8 − chargeable − leave`（白底空白计入；无周六/日列不计；可为负，默认隐藏） |
| 【Plan】Booked hours | `plan_time` |
| 【Actual】Actual charged hours | 本周行 Chargeable 合计 |
| 【Cal】delta | `act_chargeable − plan_time` |
| **Notes** | 规则生成（结论 + 更新Staffing）；**本周任一日**实际 charge > 8h 时按 Grade 前缀：`A/B` → `【OT】`，`C/D` → `【异常】` |
| **差异说明** | 标蓝天的类别错位文字 + charge 差异汇总（便于邮件引用） |
| **原因码** | 如 `CROSS_WEEK,MISSING_PARTIAL`（逗号分隔，可空） |

### 7.1 Missing hour log by week（第二张表）

按员工、**按周**写入。进表条件（并集）：
1. `Hours = max(0, 计划 chargeable − 实际 chargeable) > 0`；
2. 业务周（上周六～本周五）**任一天**：计划为 engagement / leave / training，且当天实际为 **GA-only**。

`All GA`（周一～周五实际全 GA-only 且计划有非 GA）是规则 2 的特例，仍写入且 Remark 标 `All GA`。计划全周无非 GA booking、实际全 GA **不**因规则 2 写入。

| 列 | 说明 |
|----|------|
| Period | **Week Ending**（`YYYY-MM-DD`，本周五） |
| Staff No. / Staff / Grade | Staffing |
| Plan chargeable | 本周计划 chargeable 合计 |
| Actual chargeable | 本周实际 chargeable 合计（模块一核对当时） |
| Hours | `max(0, Plan chargeable − Actual chargeable)`（仅因规则 2 进表时可为 0） |
| Hourly rate / FRR / Expected NI | 留空 |
| Region | 由 Staffing Location 映射（见下表） |
| Remark | 周一～周五实际均为 GA-only **且** 计划至少一天有非 GA booking 时填 `All GA`，否则空 |

### 7.2 模块二：Missing hour 复检

输入：模块一 Excel（`Missing hour log by week`）+ **最新** Timesheet。  
用模块一 **Period**（本周五）展开业务周 7 天（上周六～本周五，含周末）；在最新表中按 `Staff No.` + **Work Date ∈ 该 7 天** 加总（**不用**行上 Week Ending，以便计入下月改上月）。无匹配行时 Latest 为 **0**。**最终输出仅保留**：

| 列 | 说明 |
|----|------|
| Period / Staff No. / Staff / Grade / Region | 沿用模块一 |
| Latest chargeable | 最新 Timesheet 该业务周 Work Date 的 chargeable 净合计 |
| Latest GA | 同上 GA 净合计 |
| Latest Training | 同上 Training 净合计 |
| Latest Leave | 同上 Leave 净合计 |

（不再输出 Plan/Actual/Hours、Hourly rate/FRR/Expected NI、Remark。）  
用于检查员工是否已修改 Timesheet 以贴近计划。

---
|--------|----------|
| NCN | BJ, QD, ZZ |
| SH | SH, HZ |
| NJ | NJ |
| CD | CD |
| SCN | SZ, GZ |
| HK | HK |
| FS-HK | FS - HK |
| FS-Mainland | FS-SH, FS-SZ, FS-BJ |

---

## 8. OT 与跨周判定（用 Work Date，不用阈值）

### 8.1 判定流程

```
取 Week Ending = 本周 的所有实际行
    ↓
按 Work Date 拆分：
  本周行 → Work Date 在业务周（上六～本五）
  跨周行 → Work Date 不在业务周
    ↓
存在跨周行？
  是 → CROSS_WEEK，Follow-up YES
       Notes: 「补填 X月X日–X月X日 timesheet（Xh）」
       本周对比只用本周行
  否 → 正常
```

**注意**：OT 按天计算 —— `OT = Σ max(0, 当天本周行chargeable − 8)`，遍历每个工作日；不是 `Σchargeable − 40`。这样不均匀分布（如两天各 10h 其余 0h）也能识别出 OT。混合情况（本周 OT + 跨周补填/修改）会同时出 `补填…/补填/修改…` + `OT Xh`。

### 8.2 举例

| 员工 | 跨周行 | 本周行 ch | 判定 | Notes | Follow-up |
|------|--------|-----------|------|-------|-----------|
| Gao Junjie | 无 | 52 | OT 12h | `OT 12h` | NO |
| Yu Tianyu | 40h（7/27–7/31） | 24 | 跨周补填 | `补填 7月27–7月31日 timesheet（40h）` | YES |
| Huang Zixuan | 48h（7/27–7/31） | 32 | 跨周补填 | `补填 7月27–7月31日 timesheet（48h）` | YES |

---

## 8.5 差异说明列（`差异说明`）

把计划 vs 实际的不一致翻译成 1～2 句话，便于直接复制到邮件/IM。

### 生成方式（混合）

| 模式 | 条件 | 说明 |
|------|------|------|
| **AI** | 文件顶部 `api_key` + `base_url` 已填写 | 规则引擎先算标蓝、delta、Notes；AI 只写「差异说明」 |
| **规则模板** | API 未配置，或 `--no-ai` | 回退到类别错位模板句 |
| **失败回退** | AI 调用异常 | 自动用规则模板 |

配置位置（`notes_generator.py` 顶部）：

```python
api_key = ''
base_url = r''
AI_MODEL = "qwen3_chat"
AI_ENABLE_THINKING = False
```

AI 输入（结构化 JSON，每人一次，**仅传有差异的天**）：

```json
{
  "差异日": [
    {
      "星期": "周二",
      "计划": [{"类别": "项目", "小时": 8}],
      "实际": [{"类别": "项目", "小时": 6.4}, {"类别": "培训", "小时": 1.6}]
    }
  ]
}
```

不传：员工名、Notes、原因码、charge 差异、项目名、与计划一致的天。

AI 输出要求：**只写差异、不写一致**；中文 1～3 句；量化；合并相同模式；**严禁编造**（星期/类别/小时必须来自 JSON）。仅使用 AI 生成文本，不做程序校验、不回退规则模板。

命令行：`python notes_generator.py --no-ai` 时差异说明才使用规则模板。

### 规则模板（回退）生成规则

1. **遍历标蓝天**：仅处理 `_per_day_mismatch_flags` 标记为 True 的天。
2. **类别判定**：
   - 计划日主类别：项目 / 休假 / 培训 / GA（按 plan_time → plan_leave → plan_training → plan_ga 优先级）
   - 实际日主类别：项目(C) / 休假(L) / 培训(T) / GA(G) / 未填(0)
3. **合并连续天**：相邻天若 (计划类别, 实际类别) 相同，合并为「周X至周Y」。
4. **文案**：
   - 实际未填：`周X应为项目，实际未填`
   - 类别不同：`周X应为项目，实际为GA`
   - 类别相同但小时不同：`周X应为项目，实际小时不同`
5. **charge 差异汇总**：末尾追加 `多charge Xh` / `少charge Xh`（仅 |delta| > 容差时）。
6. **不触发场景**：CROSS_WEEK / MISSING_FULL_WEEK / MISSING_PARTIAL 行不生成差异说明（结论句已足够）。

### 示例

- `周二至周五应为休假，实际为项目，多charge 24h`
- `周一至周五应为项目，实际为GA，少charge 40h`
- `周一至周五应为项目，实际小时不同`（类别对、小时不对）
- `周五应为休假，实际为项目，多charge 8h`

---

## 9. Notes 文案原则

1. **先事实后动作**：`4h training。更新Staffing` 而非 `更新Staffing，因为有4h training`
2. **量化**：用 `Xh` / `周X` / `UT N%`，不用模糊词
3. **能多事实**：`2h training，1h GA`（逗号连）
4. **不编表外**：不写「Linda 沟通过」「code 周四才开」等
5. **语气对齐 dummy**：简短、中文、句号分隔

---

## 10. 实现计划

| Phase | 内容 | 状态 |
|-------|------|------|
| Phase 0 | 口径对齐（已完成本文档） | ✅ |
| Phase 1 | 单周分析表生成（计划 + 实际汇总） | 待开始 |
| Phase 2 | 规则引擎（Pass A + Pass B + 拼接） | 待开始 |
| Phase 3 | Follow-up 列输出（表内一列） | 待开始 |
| Phase 4 | Staffing 回写 | 不做 |

---

## 11. 待确认项

| # | 问题 | 状态 |
|---|------|------|
| 1 | WRONG_CODE_SUSPECT 人工判断，不自动检测 | ✅ 已定 |
| 2 | 哺乳假当普通 leave 处理 | ✅ 已定 |
| 3 | Follow-up 作为表内一列，不单独 sheet | ✅ 已定 |
| 4 | OT/跨周用 Work Date 区分，不用阈值 | ✅ 已定 |
| 5 | `UNDERFILLED`（当天有填但 < 4h）暂不加 | ✅ 暂定 |
| 6 | `OTHER_REVIEW`（|delta| > 4h 且无已知解释）加入 | ✅ 已定 |

# National Staffing · 待确认问题

> 编程过程中逻辑不清的点记录于此。已确认的请在状态列改为 `已确认` 并补充结论。  
> 创建日期：2026-07-31

---

## 使用约定

| # | 问题 | 结论 | 状态 |
|---|------|------|------|
| Q1 | UI 线框目录 | 使用 **`02 UI`** | 已确认 |
| Q2 | Streamlit 代码位置 | **`04 Coding/`** | 已确认 |
| Q3 | 写回数据 | **直接覆盖 `0 Input` 内文件**（原型） | 已确认 |
| Q4 | 预算校验失败 | **禁止进入下一步 / 禁止确认保存** | 已确认 |
| Q5 | HK→CNY 汇率 | **1 HKD = 0.92 CNY** | 已确认 |
| Q6 | Charge Rate 单位 | 按 **小时费率** 计算 | 已确认 |
| Q7 | 如何排除离职员工 | Staff List 字段 **`Status == "inactive"`** 排除；仅保留非 inactive（含 `active`） | 已确认 |
| Q8 | 无 Project Experience 的新员工 | 只要满足 **时间可用性**（及 Grade/Office）即可进入推荐；**不受** Sector / Client Type / Project Direction 共享筛影响；综合分固定为 **0** | 已确认 |
| Q9 | Staff List xlsx 文件名 | 目录内匹配 `Staff List updated*.xlsx` | 已确认 |
| Q10 | 日期格式 | Project List 等：**DD/MM/YYYY**；**Staff Calendar** `work_date`：**YYYY/MM/DD**（加载兼容旧 DD/MM/YYYY） | 已确认 |
| Q11 | 列名尾空格 | 加载时 **strip 规范化** | 已确认 |
| Q12 | 枚举持久化 | 原型：内存 + 可选 `0 Input/enums.json` | 已确认 |
| Q13 | EP/EM 多人历史 | 原型单选；变更时可追加「、」 | 已确认 |
| Q14 | Opp_code 重复 | **阻止创建并提示** | 已确认 |
| Q15 | 并发写文件 | 原型 **不考虑锁** | 已确认 |

---

## 数据现状备注

- `0 Input/Project List.xlsx`：字段与文档基本一致。
- `0 Input/Staff Calendar.csv`：日期 `DD/MM/YYYY`。
- `0 Input/Staff List updated*.xlsx`：含 `Status`（`active` / `inactive`）等 sheet。

---

## 已确认业务规则（编程遵循）

1. **预算**：未通过 → 禁止下一步 / 禁止保存。
2. **数据**：读写均以 `0 Input` 为准，原地更新。
3. **UI**：对齐 `02 UI`。
4. **需求文档**：`National Staffing 项目文件_v3.0 1.md`。
5. **在职过滤**：`Status != inactive`（大小写不敏感）。
6. **新员工推荐**：无经历者只要时间可用即可入池，综合分恒为 0（共享筛不影响入池）。

---

## 变更日志

| 日期 | 内容 |
|------|------|
| 2026-07-31 | 创建文件；录入 Q1–Q15 |
| 2026-07-31 | 用户确认：Q1–Q6、Q9–Q15 按默认；Q7=Status inactive；Q8=三共享筛全空才荐无经历员工 |
| 2026-07-31 | **修订 Q8**：新员工只要时间可用即可推荐，得分恒为 0（共享筛不挡入池） |
| 2026-07-31 | **修订 Q10**：Staff Calendar 统一为 YYYY/MM/DD；保存按 Grade→StaffNo→date 排序 |

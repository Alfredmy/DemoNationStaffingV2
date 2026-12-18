# SQLite D0 · schema / 字段映射 / 事务备忘

对齐实施真源：Cursor plan `sqlite_migration_plan_737f6c8b` · Todo `T01`。  
DDL 文件：[`../staffing_utils/schema.sql`](../staffing_utils/schema.sql)（`schema_version = 1`）。

**本阶段只交付设计，不切运行时后端。**

---

## 1. 文件 → 表

| 现文件 / Sheet | 表 | 主键 / 说明 |
|----------------|-----|-------------|
| `Staff List.xlsx` · Staff list | `staff_list` | `StaffNo` TEXT |
| `Staff List.xlsx` · Project | `project_experience` | 自增 `id`（经历多行） |
| `Staff List.xlsx` · Charge rate* | `charge_rate` | `(Grade, CN_HK)` |
| `Staff List.xlsx` · Sector* | `sector_list` | `Sector` |
| `Project List.xlsx` | `project_list` | `Opp_code` + **`row_version`** |
| `Staff Calendar.csv` | `staff_calendar` | 自增 `id`；**无** `(StaffNo, work_date)` UNIQUE |
| `operation_log.csv` | `operation_log` | `log_id` |
| `user.csv` | `app_user` | `account`；密码一期明文 |
| `calendar_year_holiday_template.xlsx` | `holiday_calendar` | `(region, kind, date)`；一期可读 xlsx |
| `enums.json` | — | **不进库** |
| `uploads/` | — | **文件系统**；与 `.db` 同点备份 |

\* Sheet 名以实际工作簿为准（Charge / Sector 等）。

---

## 2. 类型与清洗规则（ETL / loader 共用）

| 规则 | 约定 |
|------|------|
| StaffNo | **TEXT**；禁止 float；前导零保留；无法确定的编号写入对账报告 |
| 库内日期 | **TEXT `YYYY-MM-DD`** |
| loader 读出 | 还原为今日页面类型：日历/`project_begin` 等 → pandas datetime；StaffNo → str |
| Excel 导出格式 | Project List 等仍可 `DD/MM/YYYY`；日历导出 `YYYY/MM/DD`（仅人读副本） |
| `is_bookable` | SQLite INTEGER 0/1 ↔ Python bool |
| `allocation_pct` | REAL；空闲行可为 NULL |
| `occupancy_type` / `Opp_code` 空闲 | SQL NULL 或 `''`；loader 与现 DF 空值语义对齐（ETL 时统一） |
| `actual_end_date` | 源里可能是空/异常类型 → 能解析则 ISO 日，否则 NULL 并记报告 |
| `CN_HK` | 写入时按 Location 推导（与现 `derive_cn_hk` 一致） |
| 外键 | **一期不开** `PRAGMA foreign_keys`；孤儿日历行先报告 |
| 日历 UNIQUE | **不加** |

---

## 3. `row_version`（一期）

- 列：`project_list.row_version INTEGER NOT NULL DEFAULT 1`
- **新建**：插入为 1
- **任何改该 Opp 的写路径**（页面修改、转化、T06 过期/清理、Admin 改字段）：事务内 `row_version = row_version + 1`
- **修改页提交**：带回打开时的 `row_version`；事务内比对，不等 → 回滚 +「表单已过期，请刷新后重试」
- 日历整表替换不单独版本化；以 Opp 版本覆盖「项目头 + 本 Opp 占用」冲突

---

## 4. 空闲日与历史行

- 空闲日：**每人每天一行**（与现 CSV 相同），`occupancy_type` / `Opp_code` / `allocation_pct` 空
- 同人同日可多行：项目 50%+50%、Member tentative≤2、leave/training/NPT 等 — 由 `check_capacity` 管，不靠 UNIQUE
- 离职员工：先核对是否仍以 `inactive` 留在 `staff_list`；日历历史行 ETL **保留**并报告无法关联的 StaffNo
- 重复空闲行：ETL 报告；写路径删旧再建，不靠约束硬扛

---

## 5. 事务边界与三种错误文案

### 5.1 `write_transaction()`（D2 实现）

```text
connect(DATABASE_PATH)
PRAGMA busy_timeout = 30000
PRAGMA journal_mode = DELETE    -- 本机/测试 SQLite 3.49.1；≥3.51.3 后再改 WAL
BEGIN IMMEDIATE
  同连接读最新依赖表 + 将被替换的整表
  若修改 Opp：比对 row_version → 冲突则 ROLLBACK
  将本次业务变更合入【最新】数据（禁止写回打开表单时的旧 DF）
  check_capacity(cal=本事务最新日历, exclude_opp=…)
  DELETE + 参数化 executemany 写回（禁止 pandas to_sql if_exists=replace）
  operation_log 同连接插入
COMMIT / 任一失败 ROLLBACK
关闭连接
```

多表一单（例：新建 = `project_list` + `staff_calendar` + `project_experience` + `operation_log`）必须同一事务。

### 5.2 三种 UI 文案（固定口径）

| 码 | 何时 | 文案 |
|----|------|------|
| `busy` | `busy_timeout` 内拿不到写锁 | 系统忙，请稍后重试 |
| `stale` | `row_version` 不匹配或关键原值已被改 | 该项目已被他人更新，请刷新后重试 |
| `capacity` | 事务内 `check_capacity` 失败 | 产能不足或档期冲突，请调整后重试（可附 reason） |

另保留 `create_guard` 防同会话连点（与上三者独立）。

### 5.3 启动校验（D1）

- 仅以「打开现有文件」方式连接 `DATABASE_PATH`
- 读 `schema_version`；缺失或 version ≠ 应用期望 → **明确报错**，不要静默建空库盖掉生产路径
- 路径不存在 / 无权限 → 明确报错

---

## 6. 列级映射摘要

### staff_list ← Staff list

`StaffNo, Staff, Chinese, Grade, Location, Region, Status, CN_HK, Plan_join_date, Plan_leave_date`

### project_list ← Project List.xlsx

现有列全部迁入，并 **新增** `row_version`（ETL 默认 1）。

### staff_calendar ← Staff Calendar.csv

`staff_name, StaffNo, work_date, day_type, occupancy_type, occupancy_ref, Opp_code, allocation_pct, is_bookable, last_updated, office`  
+ 代理键 `id`。

### project_experience ← Staff List · Project

`Staff, StaffNo, Project_Role, Engagement name, Opp_code, EP, EM, Project_direction, Client_type, Sector`  
（列名 `Engagement name` 含空格，SQL 中引号保留，便于 DF 列名一致。）

### operation_log / app_user

与 CSV 列一一对应（见 `config.OPERATION_LOG_COLUMNS` / auth `_USER_COLS`）。

### holiday_calendar ← template

| region | kind | 源 sheet |
|--------|------|----------|
| CN | holiday | CN_holiday |
| CN | workday | CN_workday |
| HK | holiday | HK_holiday |

---

## 7. D0 验收

- [x] `schema.sql` 可被 `sqlite3` 执行建空库
- [x] 映射与事务/文案写在本文
- [x] `.gitignore` 含 `*.db` / `-wal` / `-shm`
- [ ] （人工）对照一份真实 Project List / Calendar 抽两行，确认无漏列

---

## 8. D1 状态（已完成）→ 下一步 D2

ETL：`staffing_utils/tools/migrate_excel_to_sqlite.py`  
**默认 backend = `sqlite`**（2026-12-17 切库）。逃生：`STAFFING_DB_BACKEND=excel`。  
库路径：`STAFFING_DATABASE_PATH` 或默认 `0 Database/staffing.db`。  
启动：`staffing_app` 校验库存在 + `schema_version`。

**D2（主路径已接）**：`write_transaction` + `write_staffing_bundle`（合并最新 / 产能再验 / `row_version`）+ `WriteConflictError` 三种文案；竞态脚本 `tools/smoke_d2_race.py`。  
`row_version`：`expected_versions=None` 新建；`{}` 强制 bump；`{opp:n}` 乐观锁。  
已挂 `touched_opps`：create（Partner/Admin）、modify、convert/backfill、lifecycle、lottery unlock/inactive、修改页解锁/上传。整表覆盖保留：日历扩年、roster、NPT。

**D3（备份主路径已接）**：
- 同点备份目录：`0 Database_point_backup/`（`Connection.backup()` + `enums.json` + `uploads/` + `human/` 人读导出）
- 时间戳快照：`backups/YYYYMMDD_HHMMSS/`
- CLI：`python tools/backup_point.py`
- 侧栏「重置数据」→ `restore_point_backup`（恢复前旁路保全到 `_restore_preserve_*`；`db_only` 只恢复库）
- 冒烟：`tools/smoke_d3_backup.py`
- 已做：默认 backend = `sqlite`（Excel writer 仍保留作 `STAFFING_DB_BACKEND=excel` 逃生）  

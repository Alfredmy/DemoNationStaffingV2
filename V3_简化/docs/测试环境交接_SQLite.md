# TS National Staffing · 数据层交接（SQLite）

> **如果你是第一次接触本系统**：请先完整阅读并跟做  
> [测试环境交接.md](./测试环境交接.md)（从零启动、登录、走通一单业务）。  
> **本文是附录**：只给「要搭库 / 备份 / 跑脚本」的技术同学；功能验收不必从这里开始。

**对象**：测试环境部署 / 联调开发人员  
**日期**：2026-12-18  
**状态**：主路径已切 **SQLite**（默认）；Excel/CSV 仅作逃生与历史残留  

更细的 schema / 事务设计见：[SQLite_D0.md](./SQLite_D0.md)；任务跟踪见：[todo/T01-写库并发与数据层.md](../todo/T01-写库并发与数据层.md)。

---

## 1. 一句话结论

业务主数据已从「多个 Excel/CSV 整表覆盖」改为 **单文件 `staffing.db` + 事务写**。  
测试机上请以 **`staffing.db` + `enums.json` + 假日模板 + `uploads/`** 为运行时真相；目录里残留的 xlsx/csv **默认不会再被读写**。

**读路径（2026-12-18）**：默认 sqlite 下 Project List / Staff Calendar / Staff List / 操作日志等 **按需直读库**，侧栏已 **取消「刷新数据」**；业务页不依赖进程缓存刷新才能看到写库结果。

---

## 2. 目录与入口

```
V3_简化/
├─ main.py                          # Series Hub 入口（推荐）
├─ pages/staffing_app.py            # National Staffing 模块页（侧栏：清理/备份/重置）
├─ requirements.txt
├─ .streamlit/config.toml
└─ staffing_utils/
   ├─ schema.sql                    # 建库 DDL（schema_version = 1）
   ├─ 0 Database/
   │  ├─ staffing.db                # ★ 业务主库（必带）
   │  ├─ enums.json                 # ★ 枚举配置（必带，不进库）
   │  └─ calendar_year_holiday_template.xlsx  # ★ 日历扩年模板
   ├─ uploads/                      # ★ 项目附件（文件系统，与 .db 同点备份）
   ├─ 0 Database_point_backup/      # 同点备份（侧栏「重置数据」恢复源）
   ├─ 00 data_backup/               # 侧栏「备份数据库」历史快照 data_YYYYMMDD_HHMM/
   ├─ backups/                      # CLI backup_point 带时间戳副本（可选）
   ├─ src/                          # 业务逻辑（厚 src）
   ├─ pages/                        # 各业务子页 render()
   └─ tools/                        # ETL / 备份 / 冒烟脚本
```

### 启动（Windows PowerShell）

```powershell
cd "D:\KPMQ\PJ National Staffing\Project\V3_简化"
# 建议建 venv 后：
pip install -r requirements.txt
python -m streamlit run main.py --server.headless true --server.port 8502
```

浏览器打开后：侧栏 Apps → **TS national staffing** → 登录。

侧栏登录后会显示 `库=sqlite`（确认后端模式）。若库缺失或 schema 不匹配，页面会阻断并提示跑 ETL。

---

## 3. 运行时数据源（重要）

| 路径 | 是否运行时有效 | 说明 |
|------|----------------|------|
| `0 Database/staffing.db` | **是 · 主库** | 员工 / 项目 / 日历 / 经历 / 用户 / 操作日志 / 费率 / Sector / 假日表等 |
| `0 Database/enums.json` | **是 · 配置** | Grade、Location、Sector 等下拉；Admin「数据管理」相关 |
| `0 Database/calendar_year_holiday_template.xlsx` | **是 · 模板** | 日历扩年导入用；不是日常主数据 |
| `uploads/` | **是 · 附件** | 按 Opp 分子目录；与 `.db` 同点备份 |
| `Staff List.xlsx` / `Project List.xlsx` / `Staff Calendar.csv` / `user.csv` / `operation_log.csv` | **默认否** | 旧 Excel 时代主库；仅 `STAFFING_DB_BACKEND=excel` 时启用 |
| `Staff Calendar - 副本.csv`、带时间戳 csv、`migrate_report_*.txt` | **否** | 历史残留，可归档 |
| `_restore_preserve_*` | **否** | 恢复前临时保全；确认正常后可删 |
| `0 Database_point_backup/` | 运维 · 重置源 | 侧栏「重置数据」默认从此覆盖回来 |
| `00 data_backup/data_*` | 运维 · 历史快照 | 侧栏「备份数据库」写入；可多份保留 |
| `backups/` | 运维 | CLI `backup_point.py` 的时间戳副本（非 UI 主路径） |

**禁止**：在测试环境用手改 `staffing.db` 旁的旧 xlsx/csv 指望页面生效——默认不会读它们。

---

## 4. 环境变量

| 变量 | 默认 | 说明 |
|------|------|------|
| （不设） | `sqlite` | 使用 `0 Database/staffing.db` |
| `STAFFING_DB_BACKEND` | `sqlite` | 设为 `excel` 可临时切回文件库（逃生 / 对比） |
| `STAFFING_DATABASE_PATH` | `…/0 Database/staffing.db` | 可指向其它 `.db` 路径 |

示例：

```powershell
# 正常（可省略）
$env:STAFFING_DB_BACKEND = "sqlite"

# 逃生回 Excel（仅排障）
$env:STAFFING_DB_BACKEND = "excel"
```

当前 SQLite 运行约定：`journal_mode=DELETE`（本机 3.49.1）；`busy_timeout=30s`；写事务 `BEGIN IMMEDIATE`。

---

## 5. 测试账号（原型明文）

种子账号在 `staffing_utils/src/config.py` 的 `SEED_USERS`，ETL 迁入 `app_user` 表。

| 账号 | 密码 | 角色 | 用途 |
|------|------|------|------|
| `admin01` | `Admin123456` | admin | 全模块、解锁、备份/重置、清理过期 |
| `partner01` | `Partner123456` | partner | 人员预定申请 / 本人项目修改与转化 |

> 原型阶段密码明文；上公司 SSO 前勿当生产凭据。

---

## 6. 新环境首次部署清单

1. 拷贝整棵 `V3_简化`（或至少代码 + `staffing_utils`）。
2. 确认存在：
   - `staffing_utils/0 Database/staffing.db`
   - `staffing_utils/0 Database/enums.json`
   - `staffing_utils/0 Database/calendar_year_holiday_template.xlsx`
   - `staffing_utils/uploads/`（可为空，保留 `.gitkeep`）
3. 若**只有旧 Excel/CSV、没有 `.db`**：

```powershell
cd staffing_utils
$env:PYTHONPATH = "."
python tools/migrate_excel_to_sqlite.py
```

4. 生成基线备份（建议部署后立刻做一次）——**任选其一**：

   - **UI（推荐给测机 Admin）**：登录 `admin01` → 侧栏「备份数据库」（转圈完成后侧栏成功提示）  
   - **CLI**：

```powershell
cd staffing_utils
$env:PYTHONPATH = "."
python tools/backup_point.py --note "test-env-baseline"
```

5. 启动 Streamlit（见 §2），用 `admin01` / `partner01` 各登录一次确认侧栏显示 `库=sqlite`。

---

## 7. 备份与重置

### 侧栏「备份数据库」（Admin · 推荐日常用）

- 位置：侧栏「重置数据」**下方**。
- 行为：
  1. 写入 `staffing_utils/00 data_backup/data_YYYYMMDD_HHMM/`  
     （含 `staffing.db` + `enums.json` + `uploads/` + `MANIFEST.json`；目录不存在会自动创建）
  2. **同步覆盖** `0 Database_point_backup/`，使随后「重置数据」能回到这份快照
- 执行中：按钮禁用 + 转圈（`create_guard`），勿连点。
- 同分钟内连点两次：第二次目录名带秒，避免覆盖。

### CLI 同点备份

```powershell
cd staffing_utils
$env:PYTHONPATH = "."
python tools/backup_point.py --note "试用前"
```

会写入：

- `0 Database_point_backup/`（覆盖式「当前基线」）
- `backups/YYYYMMDD_HHMMSS/`（时间戳副本；与 UI 的 `00 data_backup` 是两套目录）

### 侧栏「重置数据」（Admin）

用 **`0 Database_point_backup/`** 覆盖当前库（`.db` + enums + uploads）。  
恢复前会把现库拷到 `_restore_preserve_*` 旁路保全。

### 注意

- 重置**不可撤销**（除非从 `_restore_preserve_*`、`00 data_backup/data_*` 或更早快照手工拷回）。
- **测破坏性操作前先点「备份数据库」**。
- 确认恢复成功后，可删除多余的 `_restore_preserve_*`。
- `00 data_backup/` 已进 `.gitignore`，勿指望提交进 git。

---

## 8. 写库与并发（测试时要知道）

- 业务写一律经 `write_gateway` / `write_staffing_bundle`，**禁止**页面直接 `to_csv` / `to_excel`。
- SQLite 下热点路径（新建 / 修改 / 转化 / 撤销 / 提前结束 / 解锁等）按 `touched_opps` **合并最新**，并带：
  - `row_version` 乐观锁（项目表）
  - 事务内 `check_capacity` 再验
- 冲突时 UI/返回文案固定三类：
  - **系统忙，请稍后重试**（busy）
  - **该项目已被他人更新，请刷新后重试**（stale）——这里的「刷新」指**重新查询 / 重新进入页面**，不是已删除的侧栏按钮
  - **产能不足或档期冲突…**（capacity）

读路径：sqlite 下 `load_project_list` / `load_staff_calendar` / `load_all` **不再进程缓存**；日历常用 `load_staff_calendar_range` / `for_opp` / `for_staff` 切片。  
写后仍会 `clear_data_cache()`（兼容 Excel 逃生与新建页 session 缓存）。

仍可能整表覆盖的路径（有意）：日历扩年/修订（数据管理）、部分 Admin 全量写等。

---

## 9. 建议冒烟（脚本）

在 `staffing_utils` 下，先设 `$env:PYTHONPATH="."`（默认已是 sqlite，可不设 backend）：

| 脚本 | 作用 |
|------|------|
| `python tools/smoke_accounts.py` | admin/partner 认证 + Partner 端到端建单 + Admin unlock |
| `python tools/smoke_d2_race.py` | 双进程同人同日竞态（一成一败） |
| `python tools/smoke_d2_wires.py` | cancel / restore / early_finish / row_version |
| `python tools/smoke_d3_backup.py` | 备份 / 恢复往返 |
| `python tools/smoke_phase_d.py` | 阶段 D 全流程回归（较久） |

开发机近期结果（参考）：accounts 15/15、wires 19/19、race PASS、backup ALL PASS、phase_d 35/35。

### UI 手工冒烟（必做）

1. **Partner**：新建 tentative → 再转化 confirmed；或直接 confirmed 申请。  
2. **Partner**：修改本人项目档期 / 加人，保存后到日历点「查询」核对（无需侧栏刷新）。  
3. **Admin**：解锁 inactive、清理过期意向；侧栏「备份数据库」一次，确认 `00 data_backup/` 有新目录。  
4. （可选）重置演练：备份 → 故意改一点 → 重置 → 确认回到备份点。  
5. 两人同时订同一人同一天（若可安排）：后提交者应看到产能冲突提示。

---

## 10. 已知边界 / 未做项

- Excel writer **未删**；设 `STAFFING_DB_BACKEND=excel` 仍可走旧文件（逃生）；excel 模式仍有进程缓存。
- 「数据导出」已改为从 `staffing.db` SELECT 再序列化为 xlsx/csv/zip；若异常请按主交接 §9 提缺陷。
- 密码一期明文；无 SSO / 无 Argon2（按既定一期范围）。
- **侧栏「刷新数据」已移除**；勿再按旧文档找该按钮。
- 本机 SQLite 版本约 3.49.1；勿强行升 WAL，除非库版本与方案文档对齐。

---

## 11. 常见问题

**Q：侧栏提示数据库未就绪？**  
A：检查 `0 Database/staffing.db` 是否存在；或跑 `migrate_excel_to_sqlite.py`；schema 版本须为 1。

**Q：改了目录里的 Staff Calendar.csv，页面没变？**  
A：正常。默认只读 `.db`。要么改库，要么临时 `STAFFING_DB_BACKEND=excel`（不推荐作正式测试）。

**Q：找不到「刷新数据」？页面会不会旧？**  
A：已取消。sqlite 下页面按需直读库；日历等请点页面内 **「查询」**，或换模块再进。

**Q：`_restore_preserve_*` 是什么？**  
A：恢复前的临时保全，不是正式备份源；确认无误后可删。正式重置源是 `0 Database_point_backup/`；历史 UI 快照在 `00 data_backup/`。

**Q：如何整库交给另一台测试机？**  
A：至少打包：`staffing.db` + `enums.json` + 假日模板 + `uploads/`；或拷 `00 data_backup/data_*` / `0 Database_point_backup/` 后再启动并用重置/手工覆盖。

**Q：写库报 NOT NULL / IntegrityError？**  
A：近期已修经历等表空串落库；若仍现，保留报错全文与操作步骤反馈。

---

## 12. 联系与真源

| 文档 | 用途 |
|------|------|
| [测试环境交接.md](./测试环境交接.md) | **新人第一天**：启动、登录、走通一单 |
| 本文 | 测试环境部署 / 运维交接 |
| [SQLite_D0.md](./SQLite_D0.md) | Schema / 事务 / 文案口径 |
| [todo/T01-写库并发与数据层.md](../todo/T01-写库并发与数据层.md) | 实施清单与剩余项 |
| [Partner_Training_Manual.md](./Partner_Training_Manual.md) | Partner 业务规则与算法说明 |

代码约定：**业务规则在 `staffing_utils/src/`，页面只做展示与调用**；写库只走 `write_gateway`。

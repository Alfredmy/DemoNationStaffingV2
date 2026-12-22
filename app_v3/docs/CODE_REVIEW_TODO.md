# National Staffing V3 · 代码审查 TODO

> 来源：2026-10-15 全量 code review（app_v3/staffing_utils）
> 状态标记：[ ] 待办 · [~] 进行中 · [x] 完成

---

## P0 · 应尽快修（小改动、高收益、低风险）

- [x] **#17 `_booking_editor` office 初值可读性**（2026-10-19）
  - 文件：`src/modify_steps.py`
  - 说明：原 `off in ([""] + enums.LOCATIONS)` 语义正确（成员判断），非永远 False；已改为 `allowed_offices = [""] + list(enums.LOCATIONS)` 更清晰。

- [x] **#1 `save_project_list` 不清缓存**（2026-10-19）
  - 文件：`src/data_writer.py`
  - 改法：末尾 `clear_data_cache()`，与 calendar / experience 对齐。

- [x] **#2 `load_project_list` 未缓存**（2026-10-19）
  - 文件：`src/data_loader.py`
  - 改法：`_load_project_list_cached` + `load_project_list()` 返回 `.copy()`；`clear_data_cache` 清该缓存。

- [x] **#6 `notify_center._filter_for_partner` 用姓名匹配 EP/EM**（2026-10-19）
  - 文件：`pages/notify_center.py`
  - 改法：经 `filter_by_visibility` + `current_staff_no` / `created_by` 取本人 Opp；顺带去掉 #20 冗余兜底。

---

## P1 · 明显性能/健壮收益

- [x] **#3 `do_save` 写日历循环**（2026-10-19）
  - 文件：`src/modify_steps.py`
  - 改法：先收集 `new_rows`，用 MultiIndex 一次性 drop 空闲/本 Opp 旧行再 concat；free 回补用 occupied set。

- [x] **#4 `capacity.check_capacity` 每天全表 `.copy()`**（2026-10-19）
  - 文件：`src/capacity.py`
  - 改法：循环外一次性去掉本 Opp 旧项目占用，循环内复用同一视图。

- [x] **#11 `_proj_label` 每行 `is_swap_locked`**（2026-10-19）
  - 文件：`pages/modify_project.py` + `src/swap_guard.py`（新增 `swap_locked_opp_set`）
  - 改法：筛选结果一次算 locked 集合，label 查集合。

- [x] **#12 `list_locked_slot_keys` 重复读日志**（2026-10-19）
  - 文件：`src/lottery.py`
  - 改法：`count_rejects` / `is_slot_locked` / `get_active_draw` 支持 `df=`；list 内复用。

- [x] **#9 `save_project_experience` 整本重写**（2026-10-19）
  - 文件：`src/data_writer.py`
  - 改法：`ExcelWriter(mode="a", if_sheet_exists="replace")` 只换 Project sheet；PL/Experience 补 PermissionError 另存提示。

- [x] **#10 `_life_mask` apply**（2026-10-19）
  - 文件：`pages/modify_project.py`
  - 改法：`project_end` 向量化算 overdue。

- [x] **#13 visibility apply**（2026-10-19）
  - 文件：`src/visibility.py`
  - 改法：`_series_has_staff_no` 用 `/no/` 向量化 contains。

- [x] **logo 缓存**（2026-10-19）
  - 文件：`src/ui_common.py`
  - 改法：`@lru_cache(maxsize=1)`。

---

## P2 · 代码质量 / 安全 / 健壮

- [ ] **#5 `_after_last_unlock` 两套实现不一致**
  - `swap_guard.py:22-43` 用 log_id+行号；`lottery.py:65-86` 用时间字符串+index。
  - 改法：抽 `src/lock_window.py` 统一一个 `after_last_unlock(df, rows, opp)`，两处共用。

- [x] **#7 `do_create` 中 `occ` 二次赋值丢 `.strip().lower()`**（2026-10-19）
  - 文件：`src/create_steps.py`
  - 改法：删掉第二次用原始表单值覆盖 `occ` 的赋值。

- [x] **#8 `do_create` 新日历行用 `date` 而非 `Timestamp`**（2026-10-19）
  - 文件：`src/create_steps.py`
  - 改法：`"work_date": pd.Timestamp(cur)`，与 `modify_steps.do_save` 对齐。

- [ ] **#14 `auth.load_users` 有写副作用**
  - 文件：`src/auth.py:26-33`
  - 改法：partner01 staff_no 补全迁到 `migrate_phase_a` 一次性做。

- [ ] **#15 `budget.to_date` 只认 DD/MM/YYYY 字符串**
  - 文件：`src/budget.py:12-19`
  - 改法：统一用 `pd.to_datetime(..., errors="coerce").date()` 或抽公共 `to_date`。

- [x] **#16 `do_save` 中 `cal_mask` 与 `cal_mask0` 风格不一致**（2026-10-19）
  - 文件：`src/modify_steps.py`
  - 改法：`cal_mask` / `is_same_opp` 统一 `map(normalize_opp_code).astype(str) == str(key)`。

- [ ] **#19 `early_finish_project` 不校验 actual_end ≤ 今天**
  - 文件：`src/lifecycle.py:125-132`
  - 改法：加 `if ae > date.today(): return False, "提前结束日期不能晚于今天"`。

- [x] **#20 `_filter_for_partner` 兜底逻辑冗余**（2026-10-19，随 #6 完成）
  - 文件：`pages/notify_center.py`
  - 改法：配合 #6 重写，去掉多余兜底。

- [ ] **明文密码** `config.SEED_USERS` / `user.csv`
  - 上线前改 hash（bcrypt/argon2）。

- [ ] **`operation_log` 加单调 `seq` 列**
  - 现状：秒级 `created_at`，同秒靠 `log_id`/行号兜底；外部编辑日志后行号语义失效。
  - 改法：加 `seq` 列（文件内 max+1），排序/窗口判定都用它。

- [ ] **抽公共 `src/normalize.py`**
  - `_norm_pct` / `_norm_occ` / `_to_date` / `_cell_str` 在 5+ 文件各自重写。

- [ ] **`_idx` 函数多处重复**
  - `modify_project.py:227`、`create_project.py:43`、`modify_steps.py:62` → 提到 `ui_common`。

- [ ] **`do_save` 拆函数**（300+ 行）
  - 拆 `_save_project_list` / `_save_calendar` / `_save_experience` / `_log_person_level` / `_post_save_swap_and_backfill`。

- [ ] **`except Exception: pass` 静默**
  - `swap_guard.py:121`、`capacity.py:200`、`lottery.py` 多处 → 至少 `logging.warning`。

- [ ] **`migrate_phase_a._migrate_project_list` 每次启动全量比对**
  - 改法：marker 文件/列，避免重复扫描。

- [ ] **`series_pages/` 与 `pages/` 重复目录**
  - 确认 `main.py` 只挂 `pages/`；`series_pages/` 若废弃则删。

- [ ] **`smoke_phase_d.py` 等测试脚本位于 `staffing_utils/tools/`**
  - 移出生产包或加 `.gitignore`。

- [ ] **`app_v3` 子仓 `.gitignore` 不继承父仓**
  - 本次 `git status` 仍见 `.pyc` 未跟踪，确认子仓 ignore 生效。

---

## 验收建议

- P0 改完跑 `tools/smoke_phase_d.py` + 手动 partner/admin 切换验证修改页 office、通知中心。
- P1 改完用大项目（半年 + 5 人）测 `do_save` 耗时与 rerun 流畅度。
- 每批改完同步 push 到 `pkmq/backup/phase-d-complete`。

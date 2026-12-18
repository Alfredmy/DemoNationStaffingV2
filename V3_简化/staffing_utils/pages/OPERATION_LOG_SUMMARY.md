# 操作日志 · summary 书写规则

> 本文档约定 `operation_log.csv` 中 **summary**（及关联字段）的写法。  
> **改文案 / 加新操作时：先改本文档，再改代码**，避免各处风格漂移。

相关代码入口：

| 模块 | 路径 |
|------|------|
| 写库网关 | `src/write_gateway.py` → `approve_and_write` / `append_operation_log`（`skip_log=True` 只写盘不记日志） |
| 新建 | `src/create_steps.py` → `do_create` |
| 修改 | `src/modify_steps.py` → `do_save` |
| 抽签占用/拒绝/解锁 | `src/lottery.py` → `log_draw` / `log_reject` / `log_unlock` |
| 转化 / 补位 | `src/convert.py` → `convert_project_to_confirmed` / `release_tentatives_for_confirmed_staff` |
| 非项目时间 | `pages/non_project_time.py` |
| 产能告警 | `src/capacity.py` → `recheck_tentative_after_shrink` |
| 疑似换人 | `src/swap_guard.py` → `detect_and_flag_swap` |
| 终局 | `src/lifecycle.py` → `cancel_project` / `early_finish_project` |

---

## 1. 通用约定

### 1.1 分隔符

- 段与段之间用 **` · `**（空格+中点+空格）分隔
- 人名列表用 **`、`** 连接（中文顿号）
- 变更人员用前缀 **`+`**（新增）/ **`−`**（移除）/ **`改`**（调整）区分

### 1.2 人名格式

- **`姓名(工号)`**（因可能有同名，工号必须保留）
- 多人：`张三(S001)、李四(S002)`
- 无成员：`（无成员）`

### 1.3 日期格式

- 统一 **`YYYY/MM/DD`**（如 `2026/10/19`）
- 区间用 **`–`**（en dash）：`2026/10/19–2026/10/26`
- 单日只写一个日期：`2026/10/19`

### 1.4 合并规则

- **一次业务操作**（create / modify / convert / cancel / early_finish）跨 PL+Calendar+Experience 三表写入时，**合并为 1 行汇总日志**（target_table=`project_list`）；Calendar/Experience 用 `skip_log=True` 只写盘不记日志。
- **不合并**的操作：`draw` / `reject` / `unlock`（2 行）/ `suspected_swap`（2 行）/ `backfill` 明细 / `slot_pending` / `npt_add` / `npt_del` / `capacity_warning` / `opp_reuse`。
- **历史日志不回溯重写**——新规则仅适用于新写入的行。

### 1.5 关联字段

| 字段 | 规则 |
|------|------|
| `action_type` | 见 §2 |
| `target_table` | `project_list` / `staff_calendar` / `project_experience` |
| `opp_code` | 有项目则填；多 Opp 用英文逗号 `,` 连接（触发 Opp 在前） |
| `staff_no` | 涉及人员时填工号，多人用 `,` 连接 |
| `level` | **P0** = 需人工介入（进通知中心）；**P1** = 重要审计；**P2** = 明细审计 |
| `source` | UI 操作 `ui`；系统自动 `auto` |
| `operator` / `role` | 当前登录账号；自动任务用 `system` |

---

## 2. 动作类型（action_type）一览

| action_type | 场景 | level | 合并行数 |
|-------------|------|-------|---------|
| `create` | 新建项目（PL+Calendar+Experience） | P1 | **1** |
| `modify` | 修改项目（同上） | P1 | **1** |
| `convert` | tentative→confirmed | P1 | **1** |
| `cancel` | 撤销项目 | P1 | **1** |
| `early_finish` | 提前结束 | P1 | **1** |
| `opp_reuse` | 终局 Opp 复用后新建 confirmed | P1 | 1 |
| `opp_suffix` | Partner Opp 已占用 → 写入 `base_{n}`（不拦截） | P0 | 1 |
| `apply_success` | 新建/申请成功通知（通知中心） | P0 | 1 |
| `draw` | 抽签落盘占用 | P1 | 1 |
| `reject` | 抽签拒绝 | P1 / P0 | 1 |
| `unlock` | 管理员解锁 | P1 | **2** |
| `suspected_swap` | 疑似换人 | P0 | **2** |
| `backfill` | 自动补位成功 | P1 | 1（每 Opp 一条明细 + 1 汇总） |
| `slot_pending` | 补位失败 | P0 | 1 |
| `npt_add` | 新增非项目时间 | P2 | 1 |
| `npt_del` | 删除非项目时间 | P2 | 1 |
| `capacity_warning` | 产能告警 | P0 | 1 |
| `ensure_calendar` | 补全日历 | P2 | 1 |

---

## 3. 现行 summary 模板

### 3.1 新建项目 · `create`（合并 1 行）

| 模板 | 示例 |
|------|------|
| `新建 · {项目名} · {occ} · EM {人(工号)}[ · {Member 人(工号)、…}]` | `新建 · Galaxy · confirmed · EM Alice(S001) · Bob(S002)、Carol(S003)` |
| `复用 · {项目名} · {occ} · EM {人(工号)}[ · …]` | `复用 · Phoenix · confirmed · EM Carol(S003)` |

- **必须显式写出所选 EM**（前缀 `EM `），与 Member 用 ` · ` 分隔；Member 之间仍用 `、`
- Calendar / Experience 用 `skip_log=True` 只写盘
- 含拒绝锁死坑位时追加 ` · 含拒绝锁死坑位`

### 3.2 修改项目 · `modify`（合并 1 行）

| 模板 | 示例 |
|------|------|
| `修改 · {项目名} · {occ} · 删除/新增/改期…` | `修改 · PJ D0001 · confirmed · 删除 Andrew Zhou · SHOFS15 · SH · A2 · 2026/10/20–2026/10/27@100%` |
| `修改 · {项目名} · {occ} · 改占用 …` | `修改 · PJ D0001 · tentative · 改占用 Andrew Zhou · SHOFS15 · SH · A2 · 50%→100% · 2026/10/20–2026/10/27` |
| `修改 · {项目名} · {occ} · 改预算 … · 改Sector …` | `修改 · PJ D0001 · tentative · 改预算 200,000→250,000 · 改Sector FS→C&R` |
| `修改 · {项目名} · confirmed · 改EM …` | `修改 · Galaxy · confirmed · 改EM Alice(S001)→Bob(S002)` |

- **人员文案与 Step3「人员变更摘要」对齐**：`删除/新增/改期/改占用 · 姓名 · 工号 · OFS · Grade · 区间@%`
- **日志只记变更**（不含确认页里的「改期/保留」未改动成员）
- **同时记录项目信息字段变更**：`改项目名/EP/预算/FRR/项目期/Sector/Client/Direction/占用类型 旧→新`
- **flags（疑似换人）**：有人事加减时写 `add=工号;release=工号`（多工号逗号分隔）；换 EM 另标 `em_change`。`swap_guard` 扫窗口认此标记（兼认旧 `add`/`release` action_type 与 summary「新增/删除」）
- **更换 EM**：主 summary 写 `改EM 旧→新`；partner 另写 `suspected_swap`（P0）；admin 另写一行 `修改 · 管理员更换 EM …（不锁）`
- EM 本人改期：前缀 `改EM `（与 Member 的 `改` 区分）
- **写库闸**：Step3 保存前拉最新日历，对在项全员整段 `check_capacity`（含改占比）；不通过则不写盘
- 无任何可检测变更：`修改 · {项目名} · {occ} · （无实质变更）`（例如未改字段仅重存）
- 原 `add` / `release` / `adjust_booking` 细日志已合并入此行，不再单独写

### 3.3 转化 · `convert`（合并 1 行）

| 模板 | 示例 |
|------|------|
| `转化为 confirmed · {项目名} · EM {人(工号)}[ · {Member…}]` | `转化为 confirmed · Galaxy · EM Alice(S001) · Bob(S002)` |

- **必须显式写出 EM**（前缀 `EM `）；若转化时更换 EM，另触发 `suspected_swap` / admin 审计（同 modify）
- Calendar / Experience 用 `skip_log=True`

### 3.4 撤销 · `cancel`（合并 1 行）

| 模板 | 示例 |
|------|------|
| `撤销 · {项目名} · status→cancelled · 释放 {N} 行` | `撤销 · Galaxy · status→cancelled · 释放 40 行` |

- Calendar 用 `skip_log=True`

### 3.5 提前结束 · `early_finish`（合并 1 行）

| 模板 | 示例 |
|------|------|
| `提前结束 · {项目名} · actual_end={YYYY/MM/DD} · status→finished · 释放 {N} 行` | `提前结束 · Galaxy · actual_end=2026/07/15 · status→finished · 释放 12 行` |

- Calendar 用 `skip_log=True`

### 3.6 Opp 复用 · `opp_reuse`

| 模板 | 示例 |
|------|------|
| `Opp 复用 · {项目名} · 终局后新建 confirmed` | `Opp 复用 · Phoenix · 终局后新建 confirmed` |

### 3.7 抽签 · `draw`

| 模板 | 示例 |
|------|------|
| `抽签 · Opp {Opp} · 坑位#{N} · {人名(工号)}` | `抽签 · Opp 652 · 坑位#1 · Alice(S001)` |

- 坑位号从 **1** 起（去除 1000 偏移）
- `target_key` = `{Opp}|slot{idx}`

### 3.8 拒绝抽签 · `reject`

| 模板 | 示例 |
|------|------|
| `拒绝抽签 · Opp {Opp} · 坑位#{N} · {人名(工号)}[ · 原因:…]` | `拒绝抽签 · Opp 652 · 坑位#1 · Alice(S001) · 原因:档期冲突` |

- 达 `MAX_REJECT` 锁死时追加 ` · 已锁死，待管理员解锁`，level→P0

### 3.9 解锁 · `unlock`（**2 行**）

| 行 | 模板 | 示例 |
|----|------|------|
| ① | `解锁 · status→active` | `解锁 · status→active` |
| ② | `解锁 · admin unlock · 清除抽签占用与拒绝锁死窗口` | `解锁 · admin unlock · 清除抽签占用与拒绝锁死窗口` |

- 第 ① 行写 PL 数据（status→active）+ 日志
- 第 ② 行只追加日志

### 3.10 疑似换人 · `suspected_swap`（**2 行**）

| 行 | 模板 | 示例 |
|----|------|------|
| ① | `疑似换人 · {Opp} · {N} 日内 +人 −人 → inactive，待解锁` | `疑似换人 · 652 · 7 日内 +人 −人 → inactive，待解锁` |
| ② | `疑似换人 · status→inactive · {Opp}` | `疑似换人 · status→inactive · 652` |

- 第 ① 行由 `swap_guard.detect_and_flag_swap` 写
- 第 ② 行由 `lottery.mark_project_inactive` 写（PL 数据 status→inactive）

### 3.11 自动补位 · `backfill` / `slot_pending`

| action_type | 模板 | 示例 |
|-------------|------|------|
| `backfill` 汇总 | `补位 · confirmed {Opp} 带走 · {人(工号)}: {Opp} 成功/失败 · …` | `补位 · confirmed 3291 带走 · Alice(S001): 510 成功(L1:Bob)；512 失败(slot_pending)` |
| `backfill` 明细 | `补位 {L1\|L1e\|L2} · {Opp} · {原人(工号)}→{新人(工号)} · {起–止}@{pct}%` | `补位 L1 · 510 · Alice(S001)→Bob(S009) · 2026/07/02–2026/07/10@100%` |
| `slot_pending` | `补位失败 · {Opp} · 缺 Grade {G} · 原 {人(工号)} · {起–止}@{pct}% · 无候选人` | `补位失败 · 512 · 缺 Grade B3 · 原 Alice(S001) · 2026/07/02–2026/07/10@50% · 无候选人` |

- 汇总行 `opp_code` = `触发confirmed,受影响意向…`（如 `3291,510,512`）；若有失败追加 ` · 待补 N 坑（B3×2、A2×1）`
- 明细行 `opp_code` = 单个意向 Opp；`flags` 含 `grade={G}`
- 日期格式统一 `YYYY/MM/DD`
- **触发条件**（2026-10-20）：其它 tentative 仅在与 confirmed **日期重叠**且重叠日 **confirmed%+tentative%>100** 时剔除并补位；重叠但合计≤100（如 50+50）保留，不写 backfill/slot_pending

### 3.11b 抽签 · `draw`

| 模板 | 示例 |
|------|------|
| `抽签 · Opp {Opp} · 坑位#{N} · {Grade} · {人(工号)}` | `抽签 · Opp 510 · 坑位#1 · B3 · Bob(S009)` |

### 3.11c Opp 后缀复用 · `opp_suffix`（P0）

| 模板 | 示例 |
|------|------|
| `Opp 复用 · 原 {base} → {base_n} · {项目名} · {occ}` | `Opp 复用 · 原 A0001 → A0001_1 · Galaxy · tentative` |

### 3.11d 申请/新建成功 · `apply_success`（P0）

| 模板 | 示例 |
|------|------|
| `{YYYY-MM-DD} * {User} * {Opp} 申请成功，凭 {Opp} 找管理员查看状态 · {项目名} · {occ} · 人选表：EM …；Member …` | `2026-10-22 * alice * A0001 申请成功，凭 A0001 找管理员查看状态 · Galaxy · confirmed · 人选表：EM Bob(S001/A2) · 坑位EM；Member Carol(S002/B3) · 坑位#1` |

- Admin「新建项目」与 Partner「人员预定申请」成功后均写
- Summary **一律真名**；成功页表格：confirmed 真名，tentative 姓名/工号为 `***`
- 实现：`src/create_success.py`

### 3.12 非项目时间 · `npt_add` / `npt_del`

| action_type | 模板 | 示例 |
|-------------|------|------|
| `npt_add` | `新增非项目时间 · {occ}/{ref} · {人名(工号)} · {pct}% · {YYYY/MM/DD} 或 {起–止}` | `新增非项目时间 · leave/AL · Alice(S001) · 50% · 2026/10/13–2026/10/15` |
| `npt_del` | `删除非项目时间 · {人名(工号)} · {YYYY/MM/DD} 或 {起–止}` | `删除非项目时间 · Alice(S001) · 2026/10/13–2026/10/14` |

- 单日只写一个日期；多日用 `–` 区间
- 不再写 `N天`

### 3.13 产能告警 · `capacity_warning`

| 模板 | 示例 |
|------|------|
| `产能告警 · {人名(工号)} · {YYYY/MM/DD} · {Opp} · {项目名} · remain={r} < need={n}` | `产能告警 · Ethan Li(S013) · 2026/07/06 · 512 · PJ Vega · remain=0 < need=50` |

- `level` = **P0**

### 3.14 系统补全日历 · `ensure_calendar`

| 模板 | 示例 |
|------|------|
| `补全 {N} 名 active 员工日历至期末` | `补全 3 名 active 员工日历至期末` |

### 3.15 追加上传 · `modify`（material）

| 模板 | 示例 |
|------|------|
| `追加上传 · {项目名} · {N} 个文件` | `追加上传 · Galaxy · 3 个文件` |

---

## 4. 新增操作时的检查清单

1. [ ] 在 §2 增加 `action_type` 行（level / 合并行数）
2. [ ] 在 §3 增加 summary 模板 + 示例
3. [ ] 代码经 `write_gateway`（或 `append_operation_log`），禁止 UI 裸调 `save_*`
4. [ ] 多表合并操作：主表写日志，其余表 `skip_log=True`
5. [ ] 人名用 `姓名(工号)` 格式
6. [ ] 日期用 `YYYY/MM/DD`，区间用 `–`
7. [ ] 有项目则填 `opp_code`
8. [ ] 需人工介入：level 用 **P0**

---

## 5. 变更记录

| 日期 | 说明 |
|------|------|
| 2026-10-13 | 初版：对齐阶段 A 现行 create / modify / npt / ensure |
| 2026-10-13 | 阶段 B：NPT summary 含姓名与 pct%；新增 `capacity_warning`（P0） |
| 2026-10-13 | 阶段 C：`reject` / `unlock` / `convert` / `backfill` / `slot_pending` |
| 2026-10-15 | 阶段 D：`add`/`release`/`adjust_booking`/`suspected_swap`/`cancel`/`early_finish`/`opp_reuse` |
| 2026-10-20 | `opp_code` 支持多 Opp 逗号连接 |
| 2026-10-20 | **V3 重大修改**：多表合并为 1 行汇总；人名含工号；日期统一 YYYY/MM/DD；modify 只记变更人（+/−/改）；unlock/suspected_swap 各 2 行；npt 去掉 N天；draw 坑位从 1 起；backfill/slot_pending 日期格式统一 |
| 2026-10-20 | **EM 审计**：create/convert summary 显式 `EM 姓名(工号)`；modify 换人写 `改EM 旧→新`，改期写 `改EM …` |
| 2026-10-20 | **补位剔除**：重叠日 confirmed%+tentative%>100 才踢意向；≤100 保留 |
| 2026-10-20 | **修改写库闸**：全员整段产能校验；summary 记「改占用%」；转化失败对 partner 用员工# |
| 2026-10-20 | **modify summary**：展开项目信息字段旧→新，不再笼统「仅项目信息变更」 |
| 2026-10-20 | **疑似换人**：modify 写 `flags=add=…;release=…`；swap_guard 按 flags 扫 7 日窗口 |

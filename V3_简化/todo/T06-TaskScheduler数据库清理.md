# T06 · Task Scheduler 数据库清理

| 项 | 值 |
|----|-----|
| ID | T06 |
| 状态 | `backlog`（Streamlit 侧已有临时手动入口；调度脚本待做） |
| 优先级 | P1（多人试用 / 日清前） |
| 依赖 | 写盘走 [T01](T01-写库并发与数据层.md) `write_gateway`；离职同步复用 T02 能力 |
| 相关代码 | `src/lifecycle.py`（`list_stale_tentative_projects` / `expire_stale_tentative_projects`）；`src/staff_roster.py`（`sync_staff_calendar_employment`）；Admin 侧栏「清理过期」（临时过渡） |
| 建档 | 2026-12-16 |

---

## 0. 目标

用 **Windows Task Scheduler**（或其它日更任务）每天跑一次清理，避免在每次用户点击时全库扫描导致卡顿。

本期 **Streamlit** 仅提供 Admin 侧栏「清理过期」按钮作零时过渡：弹窗列出将处理的项目 → 确认 → spinner 执行。正式环境改为调度任务调用同一套 `src` 函数。

清理分两类，互不混用状态语义：

1. **离职员工清理**（员工 `Status→inactive`）
2. **过期项目清理**（意向项目 `status→expired` + 释放占用）

---

## 1. 离职员工清理

### 规则（已有）

- 条件：`Plan_leave`（或等价离职日）**早于今天**，且离职日及之后**无项目占用**
- 动作：Staff List `Status → inactive`；花名册保留不删人；排班检索不再出现
- 有跨期占用则**跳过**，需先到「修改项目」释放

### 现状 / 落点

| 项 | 说明 |
|----|------|
| 手工入口 | 排班日历 → Admin「清理已离职」 |
| src | `staff_roster.sync_staff_calendar_employment`（及 preview） |
| 调度 | **待做**：CLI/`python -m …` 包装同一函数，`operator=system` |

### 验收（调度版）

- [ ] 日更幂等：已 inactive 不再重复写
- [ ] 有占用者跳过并记日志 / 输出
- [ ] 走 `write_gateway`，不直接 `to_csv`

---

## 2. 过期项目清理

### 规则（已确认）

| 项 | 约定 |
|----|------|
| 判断 | `occupancy_type = tentative` **且** `project_begin < 今天` |
| 排除 | 已是 `cancelled` / `finished` / `expired`；**不动 confirmed** |
| 写 Project List | `status → expired`（**不是** `inactive`；`inactive` 专用于拒绝锁死 / 疑似换人） |
| 日历 | 释放该 Opp **全部**项目占用（`confirmed`/`tentative` 行），空日补回可订模板 |
| 行保留 | Project List 不删行；同 Opp 不可新建复用，须 Admin「修改项目 → 恢复项目」→ `in_progress` 后再改人/转正 |
| 日志 | `action_type=expire`，建议调度时 `operator=system` |

### 现状 / 落点

| 项 | 说明 |
|----|------|
| 手工入口（零时过渡） | Admin 侧栏「刷新数据」旁「清理过期」→ 弹窗列 Opp → 确认 → spinner |
| src | `lifecycle.list_stale_tentative_projects` / `expire_stale_tentative_projects` |
| 调度 | **待做**：独立脚本每日调用 `expire_stale_tentative_projects(operator="system", role="system")` |

### 验收（调度版）

- [ ] 仅命中 tentative + begin&lt;今天
- [ ] status=expired 且占用已清；幂等再跑无误伤
- [ ] 与 `inactive` 锁死语义隔离
- [ ] 恢复路径：`restore_project` 仍可用

---

## 3. 调度落地备忘（待开发）

```
建议：每天凌晨 1 次
  1) sync_staff_calendar_employment（离职）
  2) expire_stale_tentative_projects（过期意向）
写库：write_gateway；失败退出码非 0 便于 Task Scheduler 告警
不要挂在 Streamlit 请求路径上自动全库扫
```

正式调度就绪后，可评估是否下线侧栏「清理过期」或改为只读预览 +「立即执行」。

---

## 4. 改造落点清单

- [x] `lifecycle`：list + batch expire（expired + 释放）
- [x] Admin 侧栏确认弹窗 + spinner（临时过渡）
- [ ] CLI / `tools/` 入口供 Task Scheduler
- [ ] 离职清理 CLI 包装（复用 `sync_staff_calendar_employment`）
- [ ] 运行说明：工作目录、Python、日志路径写入运维备忘

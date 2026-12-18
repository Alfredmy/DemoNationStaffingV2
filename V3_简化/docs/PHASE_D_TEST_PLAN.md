# 阶段 D · 测试方案

> National Staffing V3.02 · Booking diff / 疑似换人 / 终局 / Opp 复用  
> 日期：2026-10-15  
> 源码：`booking_diff` / `swap_guard` / `lifecycle` · `modify_steps` · `modify_project` · `create_steps`

---

## 0. 测试准备

| 项 | 说明 |
|----|------|
| 账号 | `admin01` / `Admin123456`；`partner01` / `Partner123456` |
| 数据 | 准备 1 个 confirmed、1 个 tentative（各 ≥2 人）；另备可撞额员工 |
| 入口 | Series → National Staffing → 修改项目 / 新建 / 通知中心 / 操作日志 |
| 观察 | `operation_log.csv` + 通知中心；Staff Calendar / Project List |
| 常量 | `SWAP_WINDOW_DAYS=7`；`MAX_TENTATIVE_PER_DAY=2` |

**建议顺序：** D1 → D2 → D3 → D4 → D5

**通过标准：** D1–D4 核心用例全部通过；D5 回归无阻断缺陷。通知中心仅 P0；疑似换人 → inactive 整项目锁，unlock 后恢复；终局 Opp 复用有 `opp_reuse` 日志。

---

## D1 · Booking 区间 diff

| # | 步骤 | 角色 | 期望结果 | ☐ |
|---|------|------|----------|---|
| D1-1 | 改期落在项目期内 → 点「应用」 | admin / partner | 草稿更新，甘特刷新，无报错 | ☐ |
| D1-2 | Booking 开始早于项目开始 → 应用 | 任一 | 拦截：须落在项目期内 | ☐ |
| D1-3 | Booking 结束晚于项目结束 → 应用 | 任一 | 同上；提示先改项目日期 | ☐ |
| D1-4 | 仅延长且新增日产能不足 → 应用 | admin（confirmed） | 提示新增日产能不足；旧区间不变 | ☐ |
| D1-5 | 仅缩短（无新增日）→ 应用并保存 | 任一 | 日志 `adjust_booking`；日历少日后段 | ☐ |
| D1-6 | 保存后查 operation_log | admin | 有 `adjust_booking`，summary 含旧→新与 pct% | ☐ |

---

## D2 · 人员 add / release

| # | 步骤 | 角色 | 期望结果 | ☐ |
|---|------|------|----------|---|
| D2-1 | 修改页抽签新增一人并保存 | admin | 日历有人；日志 `add`（P2） | ☐ |
| D2-2 | 删除在项人员并保存 | admin | 占用释放；日志 `release` | ☐ |
| D2-3 | tentative 项目保存 | admin | **不写** Project Experience；历史误写则清除 | ☐ |
| D2-4 | confirmed 项目保存 | admin | Experience 与当前在项成员一致 | ☐ |

---

## D3 · 疑似换人锁

| # | 步骤 | 角色 | 期望结果 | ☐ |
|---|------|------|----------|---|
| D3-1 | 同一次保存：新增 A 且释放 B | admin | `suspected_swap` P1；`status→inactive` 整项目锁定 | ☐ |
| D3-2 | 7 日内先 add 再 release（分两次保存） | admin | 第二次后锁定；通知中心可见 P1；**改期/增删/改信息均不可** | ☐ |
| D3-3 | 锁定后尝试进入 Step 2/3 或保存 | partner/admin | 拦截；只读锁定页，待管理员解锁 | ☐ |
| D3-4 | 管理员点「解锁本项目」后再操作 | admin | `unlock` + `status→active`；编辑恢复 | ☐ |
| D3-5 | 仅改期（无 add/release）保存 | admin | **不**触发 `suspected_swap` | ☐ |

---

## D4 · 项目终局与 Opp 复用

| # | 步骤 | 角色 | 期望结果 | ☐ |
|---|------|------|----------|---|
| D4-1 | 撤销项目 | admin | `status=cancelled`；日历占用清空；`cancel` 日志 | ☐ |
| D4-2 | 提前结束（填 actual_end） | admin | `finished` + actual_end；**该日之后**占用释放；之前保留 | ☐ |
| D4-3 | 打开终局项目 | 任一 | 只读终局页；不可改 Booking | ☐ |
| D4-4 | `project_end` 已过且仍 in_progress | admin | 列表显示「已到期」（派生，未自动 finish） | ☐ |
| D4-5 | 复用已 cancelled 的 Opp，选 tentative 创建 | partner | 拦截：仅允许 confirmed | ☐ |
| D4-6 | 同 Opp 用 confirmed 创建 | admin | 成功；日志 `opp_reuse` P1；PL 为新项目 | ☐ |

---

## D5 · 通知与回归（C 主路径）

| # | 步骤 | 角色 | 期望结果 | ☐ |
|---|------|------|----------|---|
| D5-1 | 打开通知中心 | admin | 仅 P0；可见 `suspected_swap` / `slot_pending` / `capacity_warning` / 锁死 `reject`；可按类型/Opp/日期筛 | ☐ |
| D5-2 | partner 看通知中心 | partner01 | 仅见自己相关 Opp / operator | ☐ |
| D5-3 | tentative 创建 → 转 confirmed | admin | 创建**不写**经历；转化后**写入**经历 | ☐ |
| D5-4 | 转化带走人，他项补位 | admin | 补位成功或 `slot_pending`；**不**抽同 Opp 已有成员 | ☐ |

---

## 快速冒烟（30 分钟）

若时间紧，至少跑这 8 条：

1. D1-2（越界拦截）  
2. D1-5（缩短 + adjust_booking）  
3. D2-1 / D2-2（add + release）  
4. D3-1 / D3-4（换人锁 + unlock）  
5. D4-1 或 D4-2（终局其一）  
6. D4-5 / D4-6（Opp 复用）  
7. D5-3（经历延期）  
8. D5-1（通知中心）

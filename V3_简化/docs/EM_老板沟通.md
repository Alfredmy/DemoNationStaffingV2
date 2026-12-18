# EM（项目经理）规则 · 已拍板

## 1. 现行规则

| 项 | 做法 |
|----|------|
| 职级 | EM 仅限 **D / C / B1 / B2 / B3** |
| 本质 | EM = 特殊员工：占产能、进预算、抽签 exclude；**独立于 Member 坑位表** |
| 产能 | **EM 的 tentative 按 % 实扣真实产能**（与 confirmed 同级）；Member tentative 仍不扣、仅条数上限 |
| UI 落点 | 新建 Step1：在「共享要求」与「个人要求·坑位表」之间，独立节「EM 指定」 |
| 新建（tentative / confirmed） | 均可按可用性**指定** EM（筛职级 + 产能） |
| tentative 修改 | **锁定 EM**，不可换；须转化后才能改 |
| confirmed 修改 | 可换 EM → **硬锁 inactive**（P0 suspected_swap），须 admin unlock |
| 转 confirmed | 可确认/更换 EM；若更换 → 同上硬锁 |
| Project List | 创建即写入 EM / EM_StaffNo |
| 脱敏 | tentative 下 EM **不脱敏**（Member 仍按现规则） |
| Admin | 换 EM 写审计日志，**不**锁 inactive |
| 操作日志 | create/convert：`EM 姓名(工号)`；modify 换人：`改EM 旧→新`（另 suspected_swap / admin 行） |

## 2. 双轨口径

> Member 坑：仍抽签（tentative 脱敏，tentative **不扣**真实产能）。  
> EM：创建时指定；**tentative/confirmed 均按 % 实占产能**；tentative 创建后锁定至转化；confirmed（及转化时）换 EM → 硬锁。

## 2.1 排班日历（Partner）

- **露出所有 EM 的 tentative**（青色 **`ET:Opp`**，与 tentative 同色块），便于选 EM 时看见产能占用  
- Member 的 tentative 仍隐藏（管理员可见为 `T:Opp`）  
- confirmed EM 格内前缀 **`E:Opp`**；Member 仍为 `Opp`  
- 同格多占用：有 confirmed 用绿底；仅 tentative 用青底；最多显示 2 行文案

## 3. 与旧稿差异

- 原：tentative EM 抽签、禁止手选 → **现：创建即可指定**  
- 原：换 EM 本轮不管 → **现：硬锁 inactive**

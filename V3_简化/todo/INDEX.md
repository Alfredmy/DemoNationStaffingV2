# V3_简化 · 后期开发 Todo 索引

> 本目录集中存放「已确认、待开发」的执行说明。  
> 开发时按优先级认领；状态在本表更新。  
> 建档日期：2026-11-05；T01/T04 合并：2026-11-05

---

## 状态约定

| 状态 | 含义 |
|------|------|
| `backlog` | 已定需求，未开工 |
| `ready` | 规则写清，可直接开发 |
| `doing` | 开发中 |
| `done` | 已合并 / 已验收 |
| `blocked` | 依赖未满足 |
| `merged` | 内容并入其它 Todo，本编号不再独立开发 |

---

## 索引

| ID | 标题 | 文件 | 优先级 | 状态 | 依赖 |
|----|------|------|--------|------|------|
| T01 | 写库并发与数据层（Excel → SQLite → 可选 PG） | [T01-写库并发与数据层.md](T01-写库并发与数据层.md) | 多人试用前 **P0**；**默认 sqlite 已切 → 试用前补点备份；可选删 excel writer** | `ready` | 默认 sqlite；逃生 `STAFFING_DB_BACKEND=excel`；备份 `backup_point.py` |
| T02 | 员工管理（入职 / 离职） | [T02-员工管理.md](T02-员工管理.md) | P1 | `ready` | 写盘与 T01 同入口；入职依赖 T03 假日模板 |
| T03 | 日历管理（上传排班日历扩展） | [T03-日历管理.md](T03-日历管理.md) | P1 | `ready` | 与 T02 同属数据维护；假日主表供 T02；表设计对齐 T01 可迁库 |
| T04 | （已合并）原 Postgres 迁移 | [T04-Postgres迁移.md](T04-Postgres迁移.md) | — | `merged` → T01 | — |
| T05 | 收入预测（Revenue Forecast 看板） | [T05-收入预测.md](T05-收入预测.md) | P1 | `ready`（口径已确认，模板已出） | 只读；复用 budget 费率/FRR；[HTML 模板](../docs/prototypes/收入预测-dashboard.html) |
| T06 | Task Scheduler 数据库清理（离职员工 / 过期项目） | [T06-TaskScheduler数据库清理.md](T06-TaskScheduler数据库清理.md) | P1 | `backlog`（侧栏手动清理为临时过渡） | 复用 T02 离职同步 + lifecycle expire；调度 CLI 待做 |

旧文件名跳转：[T01-多人操作防错误.md](T01-多人操作防错误.md) → 同上合并稿。

### 建议实施顺序

```
T01 阶段 A 约定继续（禁手改主库、定期备份）
跳过 T01 阶段 B（Excel 文件锁）
→ T01 D0 schema/row_version → D1 ETL → D2 事务写 → D3 备份切库
T02/T03 与 T01 同一 write_gateway（可并行，写路径对齐迁库后事务）
仅多机/IT：阶段 E Postgres
公司统一登录就绪后：废 app_user 本地密码列
```

T02/T03 写盘与 T01 同一 `write_gateway`；迁库后走 DB 事务。
---

## 新增 Todo 约定

1. 文件名：`Txx-短标题.md`（两位序号，勿复用已关闭编号）  
2. 文首写明：`状态 / 优先级 / 依赖 / 相关代码`  
3. 在本 INDEX 表追加一行  
4. 结构：结论 → 规则 → 改造落点 → 验收清单  

---

## 相关已有文档（非本目录）

| 文档 | 说明 |
|------|------|
| `../docs/` | 测试计划、规则说明等 |
| `../../question.md` | 原型确认项（含 Q15 并发） |
| Cursor Plan: Staff Calendar Maintenance | 员工/日历需求讨论原稿 |

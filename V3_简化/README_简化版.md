# National Staffing · V3 简化发布版（方案 1）

以完整 `app_v3` 为底：**Admin 功能保持完整**；**Partner 仅简化申请体验**。

## 角色差异

| | Admin | Partner |
|---|---|---|
| 侧栏 | 日历、新建、修改、NPT、通知、操作日志、账号、数据 | 日历、**人员预定申请** |
| 新建/申请 | 原 4 步（EM 仅 confirmed 必填、抽签可见、拒绝锁等） | 2 步：信息 → 脱敏抽签 → 提交申请；**confirmed 时同样必须指定 EM** |
| EM 规则 | **跟 Occupancy 走**：confirmed 必填（Admin 新建 / Partner 申请 / 转化一致）；tentative 完全不填（转化时再补） | 同左 |
| Opp 冲突 | 原规则（在跑拦截 / 终局 confirmed 复用） | 不拦；新建行 + `原码_{n}` |
| EM | **跟 Occupancy 走：confirmed 必填、tentative 完全不填**（两角色一致） |
| 预算 | 校验**保留但 Admin 始终通过**（成本表仅参考） | 界面隐藏、不校验 |
| 产能 | 保留 | 抽签筛选 + 写库再验（竞态则重抽） |
| tentative→confirmed / NPT | 有（修改 + NPT 模块） | 无入口（由 Admin 处理） |

## 启动

```powershell
cd "D:\KPMQ\PJ National Staffing\Project\V3_简化"
python -m streamlit run main.py
```

完整未裁剪源码仍在 `../app_v3`。

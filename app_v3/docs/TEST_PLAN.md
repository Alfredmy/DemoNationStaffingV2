# National Staffing V3 · 测试方案（admin / partner 分轨）

> 适用：app_v3/staffing_utils，2026-10-19 起
> 状态标记：[ ] 待测 · [~] 测试中 · [x] 通过 · [!] 失败

---

## 0. 测试准备


| 项   | admin                     | partner                       |
| --- | ------------------------- | ----------------------------- |
| 账号  | `admin01` / `Admin123456` | `partner01` / `Partner123456` |
| 工号  | 无                         | `SHOFS17`（Ryan Deng）          |
| 数据  | 全量 30 项目                  | 仅本人 7 项目                      |


环境：本地 Streamlit；数据库 `staffing_utils/0 Database/`。

---

## 1. 登录与可见性

### admin

- [ ] 登录后侧栏可见全部 8 个模块
- [ ] 修改页筛选结果 = 全部 30 项目（confirmed + tentative）
- [ ] 排班日历可见 tentative（右上角 `T×n` 角标）



### partner

- [ ] 登录后侧栏不见「操作日志 / 账号管理 / 数据管理」
- [ ] 修改页筛选结果 = 仅 7 个本人项目（EP/EM 工号或 created_by 命中）
- [ ] 排班日历 tentative 已隐藏（无角标）
- [ ] 通知中心只看到本人相关 P0

---



## 2. 新建项目（模块一）



### 两角色共用

- [ ] Step 1 必填校验：12 项缺一不可
- [ ] Opp 重复：在跑项目 → block；终局项目 → 仅允许 confirmed 复用
- [ ] Step 2 预算超 → 禁止下一步
- [ ] Step 3 confirmed 抽签：接受 / 拒绝；拒绝满 `MAX_REJECT=1` 锁死
- [ ] Step 4 重复 StaffNo → 阻止创建



### admin 专属

- [ ] tentative 自动匹配：可见真实姓名/工号
- [ ] 创建后 status = `in_progress`（无拒绝锁死时）



### partner 专属

- [ ] tentative 自动匹配：仅显示「员工匹配成功」，姓名/工号脱敏 `***`
- [ ] 拒绝锁死后项目 status = `inactive`，需 admin 解锁

---



## 3. 修改项目（模块二）—— 重点



### admin

- [ ] inactive / 疑似换人锁定的项目：**可直接编辑**（绝对权）
- [ ] 增删人员**不触发**疑似换人锁
- [ ] 「按 Opp 解锁」面板可用（含未创建 Opp）
- [ ] 解锁后 status → active，partner 恢复编辑
- [ ] tentative 项目：可见真实姓名/工号



### partner

- [ ] inactive / 疑似换人锁定：**只读**，提示联系管理员
- [ ] 改 office 后 rerun **office 不被清空**（#17 回归）
- [ ] tentative 项目：姓名/工号脱敏
- [ ] 生命周期筛选默认「进行中」；切换「已到期 / finished / cancelled / inactive / 全部」结果正确
- [ ] 改期 / 新增 / 删除写入草稿，**不落库**；Step 3 预算通过后才写



### 两角色共用

- [ ] 保存后 `load_project_list` 立即读到新 PL（#1/#2 回归）
- [ ] 半年期 + 5 人项目 `do_save` 耗时 < 3s（#3 回归）
- [ ] 改期仅校验 added 工作日产能（#4 回归）

---



## 4. 排班日历（模块三）



### admin

- [ ] tentative 格显示角标 `T×n`
- [ ] confirmed 100% 不写占比，50% 写 `(50)`



### partner

- [ ] tentative 完全隐藏
- [ ] 其余颜色/标签同 admin

---



## 5. 非项目时间（模块四）



### 两角色共用

- [ ] 新增 leave/training：产能校验通过才写入
- [ ] 同日多占用可共存（leave + confirmed）
- [ ] 写入后触发 tentative 产能告警（P0，见通知中心）
- [ ] 删除 leave/training 释放为空闲，不动周末/假日

---



## 6. 通知中心 + 操作日志



### admin

- [ ] 通知中心：全部 P0；按 action/Opp/日期筛选
- [ ] 操作日志：全部级别；按 level/source/action/operator 筛选



### partner

- [ ] 通知中心：仅本人相关 P0（#6 回归：用 staff_no 而非姓名）
- [ ] 操作日志：侧栏不可见

---



## 7. 账号管理 / 数据管理（admin 专属）

- [ ] 新增 partner 必填 staff_no
- [ ] 不能删除当前登录账号
- [ ] 枚举值增删立即写 enums.json，其它模块下拉同步

---



## 8. 回归专项（本周改动）


| 改动          | 验证点                         | 结果  |
| ----------- | --------------------------- | --- |
| #17 office  | partner 改 office 后 rerun 保留 | [ ] |
| #1/#2 缓存    | 保存后立即读到新 PL；rerun 不重读 Excel | [ ] |
| #6 通知       | partner 同名场景仍只看本人           | [ ] |
| #3 do_save  | 大项目保存耗时                     | [ ] |
| #4 capacity | exclude_opp 下产能判定正确         | [ ] |
| #11/#12 日志  | 修改页/解锁面板打开流畅                | [ ] |
| #9 体验表      | Excel 打开时写入 → 友好报错 + 另存     | [ ] |
| #7/#8/#16   | 创建项目日历 dtype 一致；occ 大小写统一   | [ ] |


---



## 9. 边界 / 异常

- [ ] Excel 打开时写 PL / 体验表 / 日历 → PermissionError 友好提示
- [ ] 跨天 rerun：草稿不丢
- [ ] 同秒 unlock + 后续 draw：抽签闸门正确判定
- [ ] 终局项目（cancelled/finished）不可再改人员

---



## 10. 缺陷记录


| ID  | 模块  | 角色  | 描述  | 复现步骤 | 状态  |
| --- | --- | --- | --- | ---- | --- |
|     |     |     |     |      |     |


---



## 验收口径

- P0 项全部通过 → 可发版
- P1 项允许带条件通过（注明 workaround）
- 失败项回到 `docs/CODE_REVIEW_TODO.md` 跟踪


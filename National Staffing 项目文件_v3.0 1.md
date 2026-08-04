# National Staffing 智能员工调度系统 — 项目需求文档

> **文档对象**：数据科学（DS）团队 & 业务部门（HR/项目合伙人/EM）
> **文档目的**：作为 Streamlit 原型开发的唯一需求基准，明确数据模型、功能逻辑与业务规则
> **版本**：v3.0（New Module & Logic Refinement）

---

## 一、项目概述

### 1.1 背景

本所是一家会计师事务所，目前通过**全国共用一张共享 Excel 表**来 booking 员工——各办公室、各合伙人手动在表中为项目分配团队成员。

**现有痛点：**

|  #  | 痛点      | 说明                       |
| :-: | ------- | ------------------------ |
|  1  | 分配不透明   | 依赖合伙人个人关系与习惯，无统一规则       |
|  2  | 无法追溯历史  | 谁预订、谁取消、何时变更——全无记录       |
|  3  | 缺乏智能匹配  | 无法基于员工背景/技能/经验推荐合适人选     |
|  4  | 成本管控薄弱  | 缺乏项目成本预估与实际对比能力          |
|  5  | 利用率报告缺失 | 无法生成跨所、跨团队的人员利用率报告       |
|  6  | 独立性管控缺失 | Independence（独立性）管理无法系统化 |

### 1.2 项目目标

构建一个 **National Staffing（全国项目人员调度）管理系统**原型，实现：
- **智能推荐**：基于项目需求与员工背景，自动推荐可用员工
- **统一 Booking**：统一的预订/分配入口，全程可追溯
- **成本预估**：项目预算与预估成本的校验与对比
- **可视化调度**：日历视图展示全员排班状态

### 1.3 技术选型（暂定）

| 项目 | 选型 | 备注 |
|------|------|------|
| 前端框架 | Streamlit | 原型快速开发 |
| 数据存储 | Excel + CSV | 原型阶段；后期迁移至 SQL |
| 数据处理 | Pandas | 表格数据清洗与计算 |

### 1.4 系统功能架构

系统包含 5 大功能模块**，其关系如下：

```
┌──────────────────────────────────────────────────────────┐
│                   National Staffing 系统                   │
├──────────┬──────────┬──────────┬──────────┬──────────┤
│ 1.新建项目 │ 2.修改项目 │ 3.排班日历 │ 4.非项目管理 │ 5.数据管理 │
│          │          │          │ 时间管理  │          │
│ 输入项目  │ 修改项目  │ 全员排班  │ 请假/培训  │ 枚举值   │
│ 信息     │ 信息与人员 │ 甘特图    │ 增删管理  │ 集中管理  │
│ 智能推荐  │ 预算校验  │ 颜色编码  │          │ 勾稽校验  │
│ 预算校验  │ 数据更新  │          │          │          │
│ 数据写入  │ 数据更新  │          │          │          │
└──────────┴──────────┴──────────┴──────────┴──────────┘
         │              │               │
         ▼              ▼               ▼
   ┌──────────┐   ┌──────────┐   ┌──────────┐
   │Staff List│   │Project   │   │Staff     │
   │(员工主表) │   │Experience│   │Calendar  │
   │          │   │(项目经历) │   │(排班日历) │
   ├──────────┤   ├──────────┤   ├──────────┤
   │Charge    │   │Project   │   │          │
   │Rate(费率) │   │List      │   │          │
   │          │   │(项目主表) │   │          │
   └──────────┘   └──────────┘   └──────────┘
```

---

## 二、数据模型

系统共涉及 **5 张数据表**，来源于两个 Excel 文件。

### 数据来源映射

| Excel 文件             | 包含的工作表        | 对应数据表                    |
| -------------------- | ------------- | ------------------------ |
| `Staff List updated` | `Staff list`  | Staff List（员工主表）         |
| `Staff List updated` | `Project`     | Project Experience（项目经历） |
| `Staff List updated` | `Charge rate` | Charge Rate（费率表）         |
| `Staff Calendar`     | —             | Staff Calendar（排班日历）     |
| `Staff Project Plan` | —             | Project List（项目主表）       |

### 表间关系（勾稽关系）

```
Staff List (员工主表)
  │  StaffNo ──(唯一标识)──→ 贯穿所有表
  │  CN_HK ──(映射)──→ Charge Rate.CN_HK
  │  Grade ────(关联)──→ Charge Rate.Grade
  │
  ├──→ Project Experience (项目经历)
  │      StaffNo ──(关联)──→ Staff List.StaffNo
  │      Opp_code ──(关联)──→ Project List.OPP_code──→ Staff Calendar.OPP_code
  │
  ├──→ Staff Calendar (排班日历)
  │      StaffNo ──(关联)──→ Staff List.StaffNo
  │      Opp_code ──(关联)──→ Project List.OPP_code
  │ 
  ├──→ Project List (项目列表)
  │      OPP_code ──(唯一标识)──→ Staff Calendar.OPP_code
  │     
  │
  └──→ Charge Rate (费率表)
         Grade + CN_HK ──(复合主键)──→ 费率查找
```

> **勾稽校验规则**：后续每次数据更新时，系统需校验各表间的关联关系是否满足。例如：Staff Calendar 中的 `StaffNo` 必须能在 Staff List 中找到；

---

### 2.1 Staff List（员工主表）

> **来源**：Excel `Staff List updated` → 工作表 `Staff list`
> **用途**：全所员工的基础信息主表，作为人员选择、推荐筛选的数据基础

**字段定义：**

| 字段名        | 数据类型      | 约束       | 可空  |    唯一     | 业务含义            | 示例值                  |
| ---------- | --------- | -------- | :-: | :-------: | --------------- | -------------------- |
| `Location` | `str`（枚举） | 最多 10 字符 |  否  |     —     | 办公地点代码          | `"SH"`               |
| `Staff`    | `str`     | 最多 50 字符 |  否  |     —     | 员工英文全名          | `"Michael Johnson"`  |
| `Chinese`  | `str`     | 最多 50 字符 |  否  |     —     | 员工中文姓名          | `"张伟"`               |
| `Grade`    | `str`（枚举） | 最多 5 字符  |  否  |     —     | 职级/等级           | `"D"`                |
| `StaffNo`  | `str`     | 最多 10 字符 |  否  | **是（主键）** | 员工编号，系统唯一标识     | `"SHOFS1"`           |
| `Region`   | `str`（枚举） | 最多 30 字符 |  否  |     —     | 区域代码            | `"ECN - SH & HZ TS"` |
| `Status`   | `str`（枚举） | 最多 10字符  |  否  |     —     | active/inactive | `"active"`           |
| `CN_HK`    | `str`（枚举） | 最多 10字符  |  否  |     —     | 大陆/香港           | `"HK"`               |



**示例数据：**

| Location | Staff           | Chinese | Grade | StaffNo | Region           | Status | CN_HK |
| -------- | --------------- | ------- | ----- | ------- | ---------------- | ------ | ----- |
| SH       | Michael Johnson | 张伟      | D     | SHOFS1  | ECN - SH & HZ TS | active | CN    |
| SH       | Sarah Thompson  | 李娜      | D     | SHOFS2  | ECN - SH & HZ TS | active | CN    |
| SH       | David Lee       | 王强      | C     | SHOFS3  | ECN - SH & HZ TS | active | CN    |
| SH       | Emily Chen      | 刘婷      | D     | SHOFS4  | ECN - SH & HZ TS | active | CN    |

---

### 2.2 Project Experience（项目经历表）

> **来源**：Excel `Staff List updated` → 工作表 `Project`
> **用途**：记录每位员工参与过的项目，是**智能推荐算法**的核心数据源（通过 Sector + Project_direction + Client_type匹配）
> **粒度**：每行 = 一位员工在一个项目中的一段经历

**字段定义：**

| 字段名                 | 数据类型      | 约束       | 可空    | 唯一      | 业务含义                                    | 示例值                        |
| ------------------- | --------- | -------- | ----- | ------- | --------------------------------------- | -------------------------- |
| `Staff`             | `str`     | 最多 50 字符 | 否     | —       | 员工英文全名（关联 Staff List）                   | `"Christopher Wang"`       |
| **`StaffNo`**       | **`str`** | 最多 10 字符 | **否** | 是       | 员工编号，系统唯一标识（关联 Staff List）              | **`"SHOFS1"`**             |
| `Project_Role`      | `str`（枚举） | 最多 20 字符 | 否     | —       | 员工在项目中的角色 EM/Member                     | `"EM"`                     |
| `Opp_code`          | `str`     | —        | 否     | 是（唯一主键） | 项目唯一标识（关联 Project List, Staff Calendar） | `"29"`                     |
| `Engagement_name`   | `str`     | 最多 50 字符 | 否     | —       | 项目名称/业务代号                               | `"Hunt"`                   |
| `EP`                | `str`     | 最多 50 字符 | 否     | —       | 项目合伙人（Engagement Partner）               | `"Ryan Deng"`              |
| `EM`                | `str`     | 最多 50 字符 | 否     | —       | 项目经办经理（Engagement Manager）              | `"Jessica Zhang"`          |
| `Project_direction` | `str`（枚举） | 最多 20 字符 | 是     | —       | Inbound/Outbound                        | `"Outbound"`               |
| `Client_type`       | `str`（枚举） | 最多 20 字符 | 是     | —       | 客户类型                                    | `"PEVC"`                   |
| `Sector`            | `str`（枚举） | 最多 50 字符 | 是     | —       | 所属行业领域                                  | `"Real Estate & Building"` |


**示例数据：**

| Staff            | StaffNo  | Project_Role | Engagement name | Opp_code | EP          | EM               | Project_direction | Client_type | Sector                 |
| ---------------- | -------- | ------------ | --------------- | -------- | ----------- | ---------------- | ----------------- | ----------- | ---------------------- |
| Jessica Zhang    | `E10086` | EM           | Hunt            | 29       | Ryan Deng   | Jessica Zhang    | Inbound           | PEVC        | Real Estate & Building |
| Christopher Wang | `E10023` | EM           | TB              | 56       | Murray Duan | Christopher Wang | Outbound          | MNC         | Mining                 |
| Christopher Wang | `E10023` | EM           | Koi             | 661      | Murray Duan | Christopher Wang | Outbound          | Other       | ENR                    |

---

### 2.3 Charge Rate（费率表）

> **来源**：Excel `Staff List updated` → 工作表 `Charge rate`
> **用途**：项目预算校验时计算人工成本。**同一职级的费率相同**（不区分个人），但需区分 CN（大陆）和 HK（香港）
> **粒度**：每行 = 一个职级在一个区域的费率

**字段定义：**

| 字段名               | 数据类型      | 约束      | 可空  |      唯一       | 业务含义                | 示例值     |
| ----------------- | --------- | ------- | :-: | :-----------: | ------------------- | ------- |
| `Grade`           | `str`（枚举） | 最多 5 字符 |  否  | **是（复合主键之一）** | 职级/等级               | `"C"`   |
| `Hourly_standard` | `float`   | —       |  否  |       —       | 每小时标准费率（数值型，无千位分隔符） | `44395` |
| `CN_HK`           | `str`（枚举） | 最多 2 字符 |  否  | **是（复合主键之一）** | 区域代码：CN=大陆，HK=香港    | `"CN"`  |
| `Currency`        | `str`（枚举） | 固定 3 字符 |  否  |       —       | 货币单位：CNY/HKD        | `"CNY"` |

**示例数据：**

| Grade | Hourly standard | CN_HK | Currency |
| ----- | --------------- | ----- | -------- |
| C     | 4439            | CN    | CNY      |
| B1    | 2216            | CN    | CNY      |
| A1    | 923             | CN    | CNY      |
| C     | 4387            | HK    | HKD      |
| B1    | 2541            | HK    | HKD      |
| A1    | 949             | HK    | HKD      |
> 项目统一按照CNY计价， book 香港的员工时，按照 1HKD =0.92CNY 换算

---

### 2.4 Staff Calendar（排班日历表）

> **来源**：CSV `Staff Calendar
> **用途**：记录每位员工每天的状态，是 booking 的核心数据表。系统通过 `is_bookable` 判断员工当日是否可被预订，booking 后即时更新
> **粒度**：每行 = 一位员工一天的状态（每位员工每天只有一条记录）

**字段定义：**

| 字段名              | 数据类型               | 约束       | 可空    | 唯一            | 业务含义                                        | 示例值                   |
| ---------------- | ------------------ | -------- | ----- | ------------- | ------------------------------------------- | --------------------- |
| `staff_name`     | `str`              | 最多 50 字符 | 否     | —             | 员工姓名                                        | `"Lily Ma"`           |
| **`staffNo`**    | **`str`**          | 最多 10 字符 | **否** | 是             | 员工编号，系统唯一标识（关联 Staff List）                  | **`"SHOFS1"`**        |
| `work_date`      | `date`（YYYY-MM-DD） | 最多 10 字符 | 否     | **是（复合主键之一）** | 工作日期                                        | `2026-07-01`          |
| `day_type`       | `str`（枚举）          | 最多 10 字符 | 否     | —             | 日期类型：workday/weekend/holiday                | `"workday"`           |
| `occupancy_type` | `str`（枚举）或 `None`  | 最多 20 字符 | 是     | —             | 占用类型                                        | `"engagement"`        |
| `occupancy_ref`  | `str` 或 `None`     | 最多 50 字符 | 是     | —             | 占用关联引用（项目名称，休假 etc.）                        | `"PJ Energy"`         |
| `Opp_code`       | `str`              | —        | 是     | —             | 项目唯一标识（关联 Project List, Project Experience） | `65`                  |
| `is_bookable`    | `bool`             | —        | 否     | —             | 是否可预订                                       | `False`               |
| `last_updated`   | `datetime`         | —        | 否     | —             | 最后更新时间戳                                     | `2026-07-24 07:16:00` |




**示例数据：**


| staff_name  | staffNo  | work_date  | day_type | occupancy_type | occupancy_ref | Opp_code | is_bookable | last_updated        |
| ----------- | -------- | ---------- | -------- | -------------- | ------------- | -------- | ----------- | ------------------- |
| Joseph Zhao | `E10088` | 2026-07-01 | weekend  | weekend        | None          | None     | False       | 2026-07-24 07:16:00 |
| Joseph Zhao | `E10088` | 2026-07-02 | workday  | engagement     | PJ Energy     | 689      | False       | 2026-07-24 07:16:00 |
| Joseph Zhao | `E10088` | 2026-07-13 | workday  | leave          | AL            | None     | False       | 2026-07-24 07:16:00 |


---

### 2.5 Project List（项目主表）

> **来源**：Excel Project List
> **用途**：记录所有项目的基本信息，是新建/修改项目操作的数据写入目标
> **粒度**：每行 = 一个项目
> **注意**：当前给定的 Project List 不是全量项目，无需校验完整性；但后续更新时需校验勾稽关系

**字段定义：**

| 字段名                 | 数据类型      | 约束            | 可空  | 唯一  | 业务含义                                                             | 示例值                 |
| ------------------- | --------- | ------------- | :-: | :-: | ---------------------------------------------------------------- | ------------------- |
| `Opp_code`          | `str`     | —             |  否  |  是  | 项目 Opportunity 编号，主键，唯一标识（关联 Staff Calendar, Project Experience） | `"652"`             |
| `FRR`               | `float`   | 保留 2 位小数      |  否  |  —  | 项目折扣率（Fee Realization Rate）                                      | `0.2`               |
| `Engagement_Name`   | `str`     | 最多 100 字符     |  否  |  —  | 项目名称                                                             | `"PJ Galaxy"`       |
| `EP`                | `str`     | 最多 200 字符     |  否  |  —  | 项目合伙人（Engagement Partner），单选                                     | `"Michael Johnson"` |
| `EM`                | `str`     | 最多 500 字符     |  否  |  —  | 项目 EM ，单选                                                        | `"Michael Johnson"` |
| `Project_direction` | `str`（枚举） | 最多 20 字符      |  是  |  —  | Inbound/Outbound                                                 | `"Outbound"`        |
| `Client_type`       | `str`（枚举） | 最多 20 字符      |  是  |  —  | 客户类型                                                             | `"PEVC"`            |
| `Sector`            | `str`（枚举） | 最多 50 字符      |  否  |  —  | 项目所属行业                                                           | `"IM - Auto"`       |
| `project_begin`     | `date`    | 格式 DD/MM/YYYY |  否  |  —  | 项目开始日期                                                           | `"02/07/2026"`      |
| `project_end`       | `date`    | 格式 DD/MM/YYYY |  否  |  —  | 项目结束日期（须 ≥ project_begin）                                        | `"31/07/2026"`      |
| `budget`            | `float`   | —             |  否  |  —  | 项目预算（CNY），数值型                                                    | `20000`             |
| occupancy_type      | str（枚举）   | 最多 20 字符      |  否  |  —  | 项目占用类型：engagement / opportunity / opportunity_tentative          | "engagement"        |


> ⚠️ 说明：
>1. Project List 中的`EP`、 `EM` 字段存储经办合伙人 和 经理姓名，项目组成员信息通过 Staff Calendar 的 booking 记录体现。
>2. 中途发生EP和EM变更，使用“、”将新的EP或EM添加到原来的负责人员之后

**示例数据：**

| Opp_code | FRR | Engagement Name | EP              | EM              | Project_direction | Client_type | Sector                   | project_begin | project_end | budget | Office | occupancy_type |
| :------: | :-: | --------------- | --------------- | --------------- | ----------------- | ----------- | ------------------------ | :-----------: | :---------: | :----: | :----: | :------------: |
|    1     | 0.2 | PJ Galaxy       | Michael Johnson | Michael Johnson | Outbound          | Other       | IM - Auto                |  02/07/2026   | 31/07/2026  | 20000  |   SH   |   engagement   |
|    2     | 0.2 | PJ Energy       | David Lee       | David Lee       | Outbound          | PEVC        | Life Sciences            |  02/07/2026   | 10/07/2026  | 20000  |   SH   |   engagement   |
|    3     | 0.3 | PJ Peak         | David Lee       | David Lee       | Outbound          | MNC         | Infrastructure & Utility |  06/07/2026   | 10/07/2026  | 20000  |   SH   |  opportunity   |

---

## 三、枚举值汇总表

> 以下为系统中所有枚举型字段的取值列表，集中管理，便于后期维护和调整。

### 3.1 Staff List中的Location 映射表

| 代码  | 含义  | CN_HK | Region           |
| --- | --- | ----- | ---------------- |
| BJ  | 北京  | CN    | NCN TS           |
| CD  | 成都  | CN    | CD TS            |
| CQ  | 重庆  | CN    | CD TS            |
| GZ  | 广州  | CN    | SCN              |
| HK  | 香港  | HK    | HK               |
| HZ  | 杭州  | CN    | ECN - SH & HZ TS |
| NJ  | 南京  | CN    | ECN - Nanjing TS |
| QD  | 青岛  | CN    | NCN TS           |
| SH  | 上海  | CN    | ECN - SH & HZ TS |
| SZ  | 深圳  | CN    | SCN              |
| ZZ  | 郑州  | CN    | NCN TS           |

### 3.2 Grade（职级）

| 代码  | 说明                    |
| --- | --------------------- |
| P   | Partner               |
| E   | Director              |
| D   | Senior Manager        |
| C   | Manager               |
| B3  | Senior Associate 3    |
| B2  | Senior Associate 2    |
| B1  | Senior Associate 1    |
| A2  | Associate 2           |
| A1  | Associate 1           |
| S   | Intern / Junior Staff |

### 3.3 Region（区域）

**Staff List 中的 Region：**

| 代码               | 含义        |
| ---------------- | --------- |
| NCN TS           | 北方区域      |
| ECN - SH & HZ TS | 华东-上海杭州区域 |
| ECN - Nanjing TS | 华东-南京区域   |
| CD TS            | 成都区域      |
| SCN              | 华南区域      |
| HK               | 香港        |

**Charge Rate 中的 Region：**

| 区域  | 含义   |
| --- | ---- |
| CN  | 中国大陆 |
| HK  | 香港   |


### 3.4 Project_direction（项目方向）

| 取值       | 含义         |
| -------- | ---------- |
| Domestic | 国内项目       |
| Outbound | 出海项目       |

### 3.5 Client_type（客户类型）

| 取值    | 含义         |
| ----- | ---------- |
| MNC   | 跨国企业项目     |
| PEVC  | PE/VC 投资项目 |
| SOE   | 国企         |
| Other | 其他         |


### 3.6 Sector（行业领域）

| 取值 | 说明 |
|------|------|
| Agriculture | 农业 |
| AI | 人工智能 |
| Business service | 商业服务 |
| Consumer & Retail | 消费与零售 |
| ENR | 能源与自然资源 |
| Food and beverage | 食品饮料 |
| Healthcare | 医疗健康 |
| IDC | 互联网数据中心 |
| IM | 工业制造 |
| IM - Auto | 工业制造-汽车 |
| IM - Chemicals | 工业制造-化工 |
| Infrastructure & Utility | 基础设施与公用事业 |
| Life Sciences | 生命科学 |
| Mining | 采矿 |
| Real Estate & Building | 房地产与建筑 |
| TMT | 科技、媒体与通信 |
| Transport / Logistics | 交通运输与物流 |

### 3.7 Project_Role（项目角色）

| 取值     | 含义                 |
| ------ | ------------------ |
| EP     | Engagement Parter  |
| EM     | Engagement Manager |
| Member | 项目成员               |

### 3.8 Staff Calendar 枚举值

**day_type（日期类型）：**

| 取值      | 含义  |
| ------- | --- |
| workday | 工作日 |
| weekend | 周末  |
| holiday | 假期  |

**occupancy_type（占用类型）：**

| 取值                    | 含义        | is_bookable |
| --------------------- | --------- | :---------: |
| engagement            | 已确认项目     |    False    |
| opportunity           | 意向项目（未确认） |    False    |
| opportunity_tentative | 暂定项目      |    False    |
| leave                 | 请假        |    False    |
| training              | 培训        |    False    |
| holiday               | 公共假日      |    False    |
| weekend               | 周末        |    False    |
| None                  | 无占用（空闲）   |    True     |

### 3.9 Currency（货币）

| 取值 | 含义 |
|------|------|
| CNY | 人民币 |
| HKD | 港币 |


---

## 四、功能模块详解

### 4.1 模块一：新建项目

#### 4.1.1 输入字段

* 项目基本信息

| 序号  | 字段名称                  | 必选/可选 | 字段类型与交互说明                                                        |
| --- | --------------------- | ----- | ---------------------------------------------------------------- |
| 1   | 项目名称（Engagement Name） | 必选    | 文本输入框                                                            |
| 2   | Opp. code             | 必选    | 文本输入框                                                            |
| 3   | EP                    | 必选    | 人员选择器（单选），从 Staff List 加载                                        |
| 4   | EM                    | 必选    | 人员选择器（单选），从 Staff List 加载                                        |
| 5   | 项目预算（CNY）             | 必选    | 数字输入框                                                            |
| 6   | FRR（折扣率，如 0.2）        | 必选    | 数字输入框，范围 0~1                                                     |
| 7   | 项目开始日期                | 必选    | 日期选择器，默认今天                                                       |
| 8   | 项目结束日期                | 必选    | 日期选择器（校验：结束 ≥ 开始），默认今天往后两周                                       |
| 9   | 所属行业（Sector）          | 必选    | 下拉选择框（单选），从 Sector 列表加载                                          |
| 10  | Client Type           | 必选    | 下拉选择框（单选），从 Client_type 列表加载                                     |
| 11  | Project Direction     | 必选    | 下拉选择框（单选），从 Project_direction 列表加载                               |
| 12  | occupancy_type        | 必选    | 下拉选择框（单选）：`engagement` / `opportunity` / `opportunity_tentative` |
* 项目组成员要求

> **逻辑说明**：以下两块共同构成推荐算法的输入条件。「共享要求」是硬性门槛——所有推荐出来的候选人**必须同时满足**；「个人要求」是逐坑位的差异化条件——每个坑位录入一行，算法根据该行条件匹配候选集。

**1) 共享要求（所有坑位候选人均需满足）**

| 序号  | 字段名称              | 必选/可选 | 字段类型与交互说明                          |
| --- | ----------------- | ----- | ---------------------------------- |
| 1   | 所属行业（Sector）      | 可选    | 下拉选择框（多选），从 Sector 列表加载            |
| 2   | Client Type       | 可选    | 下拉选择框（多选），从 Client_type 列表加载       |
| 3   | Project Direction | 可选    | 下拉选择框（多选），从 Project_direction 列表加载 |

**2) 个人要求——坑位表（逐行录入）**

> 每一行代表一个待填补的项目坑位。点击「+ 添加员工」逐个录入。下一步算法会根据该行条件 + 共享要求联合筛选，输出推荐候选人列表。

| 序号  | 字段名称          | 必选/可选 | 字段类型与交互说明                   |
| --- | ------------- | ----- | --------------------------- |
| 1   | 级别（Grade）     | 必选    | 下拉选择框，从 Grade 列表加载          |
| 2   | 办公室（Location） | 可选    | 下拉选择框，从 Location 列表加载       |
| 3   | Booking 起止日期  | 必选    | 日期选择器范围（开始 → 结束），默认今天开始往后两周 |

#### 4.1.2 工作流

```
Step 1: 项目基本信息+ 项目组成员要求 输入
    │
    ▼
Step 2: 预算初步校验（基于人员需求估算）
    │
    ├── 校验失败 → 提示调整，返回 Step 1
    │
    ▼
Step 3: 智能推荐可用员工 【核心算法】
    │
    ├── 用户从推荐列表中选择员工及 booking 时间段
    │
    ▼
Step 3b: 预算二次校验（基于实际 booking）
    │
    ├── 校验失败 → 提示调整 booking，返回 Step 3
    │
    ▼
Step 4: 确认创建 →写入数据库，更新关联表
```

**Step 1 — 项目基本情况输入**

用户按上述输入字段表填写项目基本信息和人员需求。

**Step 2 — 预算初步校验**

基于用户输入的人员需求（各职级人数）估算总成本，校验预算是否充足：

```
计算公式： 
对每个坑位 i： 
	坑位工时_i = 该坑位 Booking 起止日期间的「工作日天数」× 8 小时 
	坑位费率_i = 由该坑位 Grade + 员工所属 CN_HK → Charge Rate 表查表获得 
	坑位成本_i = 坑位费率_i × 坑位工时_i × FRR 
	
	估算总成本 = ∑ 坑位成本_i （对所有坑位求和） 
	
	其中： 
	- 工作日天数 = Booking 起止日期间的总天数 - 周末 - 公共假日 
	- CN_HK 取自 Staff List（员工归属地决定费率档位：CN 用 CNY，HK 用 HKD） 
	- HK 员工费率按 1 HKD = 0.92 CNY 折算为 CNY 后参与计算 
	- FRR 取项目级输入值

校验规则：
    if 估算总成本 > 预算:
        输出 "预算不足，请调整 staffing 的数量"
        留在 Step 1 / Step 2
    else:
        输出 "预算校验通过"
        进入 Step 3
```


**Step 3 — 智能推荐可用员工【核心算法】**

**a. 前置过滤 — 离职员工剔除**

> 首先从 Staff List 中通过 [Status]字段为 “inactive” 排除所有离职的员工。此过滤在推荐流程开始前全局执行。

**b. 推荐筛选流程**

以下六步**依次**执行，每步在前一步结果上进一步缩小候选集。其中 b1\b5\b6 为坑位差异化层（按坑位逐一执行）。任一筛选为空，则跳过该次筛选。注意，每个坑位booking的起止日可能不同；

| 步骤  | 筛选维度              | 输入来源                         | 目标数据表 & 字段                               | 说明                                        |
| --- | ----------------- | ---------------------------- | ---------------------------------------- | ----------------------------------------- |
| b1  | 可用性               | 个人要求→ 项目开始日期 + 结束日期          | Staff Calendar → `is_bookable`           | 按每个坑位的时间要求筛选对应free的员工                     |
| b2  | Project Direction | 共享要求 → Project Direction（多选） | Project Experience → `Project_direction` | 在 b1 结果中，匹配**至少一个**勾选的 Project Direction  |
| b3  | Sector            | 共享要求 → Sector（多选）            | Project Experience → `Sector`            | 在 b2 结果中，匹配**至少一个**勾选的 Sector             |
| b4  | Client Type       | 共享要求 → Client Type（多选）       | Project Experience → `Client_type`       | 在 b3 结果中，匹配**至少一个**勾选的 Client Type        |
| b5  | Office            | 个人要求 → Office                | Staff List → `Location`                  | **逐坑位执行**；若本坑位 Office 为空则跳过，继承 b4 结果      |
| b6  | Grade             | 个人要求 → Grade                 | Staff List → `Grade`                     | **逐坑位执行**；在 b5 结果上按 Grade 筛选，输出本坑位最终候选人列表 |
**c. 推荐排序规则**

b2~b4 均为多选字段，计分逻辑：**统计该维度下员工匹配上的勾选项个数，三个维度等权重，匹配次数直接累加。**

|匹配维度|得分规则|
|---|---|
|Project Direction（b2）|计数：共享要求勾选的 `Project_direction` 中，员工 Project Experience 匹配上了**几个**|
|Sector（b3）|计数：共享要求勾选的 `Sector` 中，员工 Project Experience 匹配上了**几个**|
|Client Type（b4）|计数：共享要求勾选的 `Client_type` 中，员工 Project Experience 匹配上了**几个**|

**综合评分公式：**

```
综合匹配分 = Project Direction 匹配次数 + Sector 匹配次数 + Client Type 匹配次数
```

> **示例**：共享要求勾选 Sector = [IM - Auto, TMT]，员工 A 有 IM - Auto 和 TMT 经历 → Sector 匹配次数 = 2。勾选 Project Direction = [Inbound]，员工 A 无 Inbound 经历 → Project Direction 匹配次数 = 0。综合匹配分 = 0 + 2 + 0 = 2。

排序规则：

1. **综合匹配分**由高到低排列；


**d. 推荐结果输出**

```
Staff List (active only)
    │
    ▼
[b1] Staff Calendar 可用性过滤 ──────────→ 候选池 A（所有坑位共用）
    │
    ▼
[b2] Project Direction 匹配（多选，≥ 1 即通过）──→ 候选池 B
    │
    ▼
[b3] Sector 匹配（多选，≥ 1 即通过）──────────→ 候选池 C
    │
    ▼
[b4] Client Type 匹配（多选，≥ 1 即通过）─────→ 候选池 D（共享层终点）
    │
    ├─ 对坑位 #1 ──→ [b5] Office ──→ [b6] Grade ──→ 候选集₁ ──→ 评分排序
    ├─ 对坑位 #2 ──→ [b5] Office ──→ [b6] Grade ──→ 候选集₂ ──→ 评分排序
    └─ 对坑位 #n ──→ [b5] Office ──→ [b6] Grade ──→ 候选集ₙ ──→ 评分排序
```

- 按 **坑位** 分组输出推荐员工清单，每组内按综合匹配分降序排列；break down 综合得分到Project Direction、Sector 匹配次数 、Client Type维度展示
- 若某坑位的推荐列表为空 → 返回提示：「该坑位无合适员工，请尝试放宽 Office 限制或调整 Grade」

**e. 用户操作**

1. 用户从每个坑位的推荐列表中**确认**最终人选（单选）；
2. 用户确认每位选中员工设定 **Booking 起止日期**（须在项目起止日期范围内，直接从输入端继承，但可修改）；
3. 用户点击「创建」按钮提交，系统将坑位分配写入项目成员表并更新 Staff Calendar 对应日期的 `is_bookable = FALSE`。

**Step 3b — 预算二次校验**

基于用户实际选择的员工及其 booking 时间段，重新计算精确成本：

```
计算公式：
    精确总成本 = ∑ (每位已选员工的小时费率 × 该员工 booking 工作日天数 × 8 × FRR)

    其中：
    - 员工小时费率由 Staff List.Grade + Staff List.CN_HK → Charge Rate 查表获得
    - booking 工作日天数 = 该员工 booking 起止日期间的「工作日天数」

校验规则：
    if 精确总成本 > 预算:
        输出 "预算不足，请调整 staffing 的预定时间"
        返回 Step 3
    else:
        输出 "预算校验通过"
        显示 booking 汇总信息页面
        进入 Step 4
```



**Step 4 — 确认创建 & 数据写入**

用户在 booking 汇总页面确认后，点击"创建项目"，系统将数据写入以下三张表：

| 写入目标                   | 更新内容            | 说明                                                                                                                                                                                   |
| ---------------------- | --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Project List**       | 新增一行项目记录        | 写入 Step 1 输入的项目基本信息                                                                                                                                                                  |
| **Staff Calendar**     | 更新已选员工对应日期的记录   | 将 booking 时间段内每个工作日的 `occupancy_type` 设为项目 Project List 中记录的占用类型（engagement / opportunity / opportunity_tentative），`occupancy_ref` 设为项目名称，`is_bookable` 设为 `False`，更新 `last_updated` |
| **Project Experience** | 为每位已选员工新增项目经历记录 | 从**项目基本信息** 中直接添加 相关字段到本表；<br>project_role: 如果该员工为项目基础信息中的EM，则填写"EM", 否则填写"Member"                                                                                                   |


> 1. Opp_code需要查重：注意 Opp_code + occupancy_type 为唯一key
> 2. EP不写入Project Experience表格

---

### 4.2 模块二：查询及修改项目

#### 4.2.1 功能说明

用户可查询已有项目并修改项目信息及人员 booking。包括：
- **项目信息修改**：修改项目名称、预算、日期、行业等基本信息
- **人员修改**：新增员工、删除员工、调整员工 booking 起止日期

#### 4.2.2 工作流

```
Step 1: 筛选并选中项目 → 展示项目信息 & 人员 booking 甘特图
    │
    ├── 修改项目信息
    ├── 修改人员（新增 / 删除 / 调整 booking 日期）
    │   └── 新增员工时，调用推荐算法（同模块一 Step 3）
    │
    ▼
Step 2: 预算校验（基于修改后的完整人员配置）
    │
    ├── 校验失败 → 提示调整，返回 Step 1
    │
    ▼
Step 3: 确认修改 → 写入数据库，更新关联表
```

**Step 1 — 筛选与修改**

**a. 筛选模块**

- 通过筛选条件（如项目名称、Project_ID、EP、Office、Sector、Channel 2）筛选项目
- 默认选中筛选结果中的第一个项目

**b. 展示与修改**

选中项目后，展示两部分内容：

**b1. 项目信息修改区**

展示并可编辑项目的基本信息（同新建项目的输入字段）。修改后需重新校验逻辑（如结束日期 ≥ 开始日期）。

**b2. 人员修改区**

展示当前项目所有已 booking 员工的甘特图（横轴为日期，纵轴为员工），支持以下操作：

| 操作            | 说明                                                          |
| ------------- | ----------------------------------------------------------- |
| 新增员工          | 点击"新增"→ 调用推荐算法（同模块一 Step 3 的筛选逻辑）→ 从推荐列表选择员工并设定 booking 时间段 |
| 删除员工          | 选中员工后点击"删除"→ 释放该员工在项目剩余期间的 Calendar 占用                      |
| 调整 booking 日期 | 拖拽或输入新的起止日期 → 更新该员工的 Calendar 记录                            |
>**注意**: 甘特图的横轴时间范围为 本项目时间内 以及 项目前后各1周

**Step 2 — 预算校验**


**计算逻辑**

修改项目后，系统重新计算项目总成本，分两部分：

```
精确总成本 = 删除员工已发生成本 + 当前在项目员工的成本

**第一部分：删除员工已发生成本**

= ∑（每位被删除员工的小时费率 × 已工作工作日天数 × 8 × FRR）

- 已工作工作日天数：该员工原始 booking 起始日期至操作当日（取较小者）之间的工作日天数
    
- 若删除时项目尚未开始（员工从未实际上班），已工作工作日天数 = 0
    

**第二部分：当前在项目员工的成本**

= ∑（每位当前在项目上的员工的小时费率 × 修改后 booking 工作日天数 × 8 × FRR）

- 当前在项目上的员工：修改后仍保留的员工（含调整日期的）+ 本次新增的员工，不含已删除的员工
    
- booking 工作日天数：按每位员工修改后的 booking 起止日期计算
    
- 员工小时费率：由 Staff List.Grade + CN_HK → Charge Rate 表查表获得
    
- FRR：以项目当前 FRR 为准；若预算已修改，以修改后的预算值校验
    
```

**校验规则**

| 结果         | 系统行为            |
| ---------- | --------------- |
| 精确总成本 ≤ 预算 | 校验通过，进入确认修改     |
| 精确总成本 > 预算 | 输出警告，显示总成本与超出金额 |

> ⚠️ 预算不足不允许进入下一个阶段


**Step 3 — 确认修改 & 数据写入**

用户确认后，系统更新以下三张表：

| 更新目标                   | 更新内容                                                                                                                                                                                         |
| ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Project List**       | 更新项目基本信息字段                                                                                                                                                                                   |
| **Staff Calendar**     | 新增员工 → 写入 booking 记录；删除员工 → 释放 Calendar 占用（恢复 is_bookable=True）；调整日期 → 将新 booking 范围外的原有日期恢复为"None"（is_bookable=True），将新 booking 范围内的日期写入 booking 记录                                         |
| **Project Experience** | 新增员工 → 添加项目经历记录；删除员工 → 检查 Staff Calendar 中该员工 occupancy_type = 当前项目occupancy_type 且 Opp_code= 当前项目Opp_code的记录，取最小 work_date；若最小 work_date ≥ 当前日期（即尚未实际上班），则删除 Project Experience 中的对应记录；否则保留 |


---

### 4.3 模块四：项目排班日历

#### 4.4.1 功能说明

全员排班视图，默认展示全部员工当月的日历。

#### 4.4.2 工作流

**a. 筛选模块**

支持按以下维度筛选：年份、月份、办公室（Office）、职级（Grade）、名字、工号。

**b. 展示模块 — 员工 booking 日历**

| 维度    | 内容                                 |
| ----- | ---------------------------------- |
| 纵轴    | 员工姓名 + 办公室 + 员工号 + Grade           |
| 横轴    | 日期（DD/MM/YYYY）                     |
| 单元格文本 | Staff Calendar 的 `occupancy_ref` 值 |
| 单元格颜色 | 由 `occupancy_type` 决定，参考下方颜色对照表    |

**颜色对照表：**

| 颜色代码      | 对应色 | occupancy_type        | 单元格文本特征    | 说明                           |
| --------- | --- | --------------------- | ---------- | ---------------------------- |
| `#969696` | 灰色  | holiday               | "PH"       | Public holiday               |
| `#969696` | 灰色  | weekend               | 空/None     | Weekends                     |
| `#00FF00` | 绿色  | engagement            | 任意         | Confirmed job                |
| `#00FFFF` | 青色  | opportunity           | 任意         | Opportunity                  |
| `#FF9900` | 橙色  | opportunity_tentative | 任意         | Tentative job                |
| `#FF0000` | 红色  | leave                 | "S"        | Sick Leave                   |
| `#FFFF00` | 黄色  | leave                 | "E"        | Exam Leave                   |
| `#FFFF00` | 黄色  | leave                 | "S"        | Study Leave                  |
| `#FFFF00` | 黄色  | leave                 | "AL"       | Annual Leave                 |
| `#FFFF00` | 黄色  | leave                 | "LB"       | Leave Bank                   |
| `#FFFF00` | 黄色  | leave                 | "F"        | Flexible working             |
| `#FFFF00` | 黄色  | leave                 | "NP"/"NPL" | Non-paid Leave               |
| `#FFFF00` | 黄色  | leave                 | "M"        | Maternity Leave              |
| `#FFFF00` | 黄色  | leave                 | "P"        | Paternity Leave              |
| `#FFFF00` | 黄色  | leave                 | "ML"       | Marriage Leave               |
| `#FFFF00` | 黄色  | leave                 | "CL"       | Compassionate Leave          |
| `#FFFF00` | 黄色  | leave                 | "VL"       | Vaccine Leave                |
| `#FFFF00` | 黄色  | leave                 | -1         | Annual Leave (planned/taken) |
| `#F8CBAD` | 浅橙色 | training              | "T"        | Training/Seminar             |
| `#FFFFFF` | 白色  | None                  | 无          | No event                     |

---

### 4.4 模块四：非项目时间管理

#### 4.4.1 功能说明

用于管理 Staff Calendar 中 `occupancy_type ∈ [leave, training]` 的记录，支持新增和删除员工的非项目时间占用（请假、培训等）。与项目 booking 逻辑类似，但不涉及预算、Project Experience 和推荐算法。

#### 4.4.2 输入字段

| 序号  | 字段名称    | 必选/可选 | 字段类型与交互说明                         |
| :-: | ------- | :---: | --------------------------------- |
|  1  | 员工      |  必选   | 人员选择器（单选），从 Staff List 加载         |
|  2  | staffNo |  可选   | 员工的工号                             |
|  3  | 占用类型    |  可选   | 下拉选择框（单选），选项：leave / training     |
|  4  | 占用子类型   |  可选   | 下拉选择框（单选），根据占用类型联动加载对应子类型（见下方对照表） |
|  5  | 开始日期    |  必选   | 日期选择器                             |
|  6  | 结束日期    |  必选   | 日期选择器（逻辑校验：结束日期 ≥ 开始日期）           |


**占用子类型对照表：**

| 占用类型 | 子类型（occupancy_ref） | 说明 |
| ------- | -------------------- | --- |
| leave   | S                    | 病假 Sick Leave |
| leave   | E                    | 考试假 Exam Leave |
| leave   | S                    | 学习假 Study Leave |
| leave   | AL                   | 年假 Annual Leave |
| leave   | LB                   | Leave Bank |
| leave   | F                    | Flexible working |
| leave   | NP / NPL             | 无薪假 Non-paid Leave |
| leave   | M                    | 产假 Maternity Leave |
| leave   | P                    | 陪产假 Paternity Leave |
| leave   | ML                   | 婚假 Marriage Leave |
| leave   | CL                   | 丧假 Compassionate Leave |
| leave   | VL                   | 疫苗假 Vaccine Leave |
| leave   | -1                   | 年假（计划/已休）Annual Leave (planned/taken) |
| training | T                   | 培训/研讨会 Training/Seminar |

#### 4.4.3 工作流

**a. 新增非项目时间**

```
Step 1: 选择员工 → 选择占用类型 → 选择子类型 → 设定起止日期
    │
    ▼
Step 2: 冲突校验 — 检查所选日期范围内是否与已有 Calendar 记录冲突
    │
    ├── 若存在冲突（已有 engagement/leave/training 等占用）→ 提示冲突，确认后再写入
    │
    ▼
Step 3: 确认新增 → 写入 Staff Calendar
```

写入规则：
- 在起止日期范围内的每个工作日，为该员工创建/更新 Calendar 记录
- `occupancy_type` = 用户选择的类型（leave / training）
- `occupancy_ref` = 用户选择的子类型（如 AL / T 等）
- `is_bookable` = False
- `last_updated` = 当前时间戳

**b. 删除非项目时间**

```
Step 1: 选择员工 → 展示该员工所有 leave/training 记录（列表或日历视图）
    │
    ▼
Step 2: 选中要删除的记录 → 确认删除
    │
    ▼
Step 3: 释放 Calendar 占用
```

删除规则：
- 将选中日期范围内的 Calendar 记录恢复为空闲状态：`occupancy_type` = None，`occupancy_ref` = None，`is_bookable` = True
- `last_updated` = 当前时间戳
- 若删除的日期中包含周末或公共假日，不受影响（原本即非 bookable）

> ⚠️ 注意：非项目时间管理仅操作 Staff Calendar，不涉及 Project List 和 Project Experience 的读写。

---

### 4.5 模块五：数据管理

#### 4.5.1 枚举值管理

- 提供统一的枚举值管理界面，集中维护所有枚举型字段的取值列表（见第三章）
- 支持新增、修改、停用枚举值
- 修改后自动同步到各功能模块的下拉选项

#### 4.5.2 数据勾稽校验

在每次数据更新（新建项目、修改项目）后，系统自动执行勾稽校验：

| 校验项 | 校验规则 | 失败处理 |
|--------|---------|---------|
| 员工存在性 | Staff Calendar / Project Experience 中的员工姓名必须在 Staff List 中存在 | 警告并标记异常记录 |
| 项目存在性 | Project Experience / Staff Calendar 中的项目标识必须在 Project List 中存在 | 警告并标记异常记录 |
| 日期一致性 | 项目 booking 日期须在项目起止日期范围内 | 阻止写入 |
| 费率完整性 | 每位员工的 Grade + Region 必须能在 Charge Rate 表中查到费率 | 警告 |
| Calendar 唯一性 | 每位员工每天只有一条 Calendar 记录 | 阻止写入 |

---

## 五、Review 问题汇总与修正记录


### 5.1 待确认的问题

暂无

---

## 六、附录

### 6.1 术语表

| 术语 | 全称 | 含义 |
|------|------|------|
| EP | Engagement Partner | 项目合伙人，项目主要负责人 |
| EM | Engagement Manager | 项目经办经理，负责项目日常管理 |
| FRR | Fee Realization Rate | 费用折扣率/实现率，用于调整实际收费 |
| Booking | — | 预订/分配员工到项目 |
| Independence | 独立性 | 审计行业要求，确保审计人员与客户无利益冲突 |
| Opp. code | Opportunity code | 业务机会编号 |
| Grade | — | 职级体系（D/C/B3/B2/B1/A2/A1/P） |

### 6.2 工作日计算说明

项目总工时的计算基于「工作日」：

```
工作日 = 项目起止日期间的总天数 - 周末天数 - 公共假日天数

项目总工时 = 工作日天数 × 8 小时
```

> **实现建议**（供 DS 参考）：
> - 周末判断：`pandas.bdate_range()` 或自定义 `weekday() < 5`
> - 公共假日：可从 Staff Calendar 中 `occupancy_type = "holiday"` 的记录获取，或维护独立的假日表
> - 原型阶段可先仅排除周末，后续再纳入公共假日

### 6.3 文档变更记录

| 版本   | 日期         | 变更内容                                                                                                                                                                                                                                                           |
| ---- | ---------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| v1.0 | —          | 原始需求文档                                                                                                                                                                                                                                                         |
| v2.0 | 2026-07-28 | Review & 优化：修正字段矛盾、统一预算校验逻辑、补充推荐评分机制、新增数据管理模块、补充系统架构图和表间关系图、整理枚举值汇总、新增术语表和工作日计算说明                                                                                                                                                                              |
| v3.0 | 2026-07-29 | 新增模块六（非项目时间管理）；Project List 新增 occupancy_type 字段；4.1.1 输入字段新增项目占用类型；预算校验统一为警告不阻止；模块二 Step 2/3 修订；更新待确认问题状态                                                                                                                                                     |
| v3.1 | 2026-07-30 | -  删除模块三（员工查询）<br>-  拆分 project experience，project list中<br>    Channel 2 --> Project_direction+Client_type<br>-  替换  project experience中<br>    Project_ID --> Opp_code<br>-  增加 staff calendar中<br>    Opp_code 用于勾稽<br>-  删除project list中<br>    project_ID |






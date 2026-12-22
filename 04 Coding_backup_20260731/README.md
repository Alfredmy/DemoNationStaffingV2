# National Staffing · Streamlit Prototype

基于 `02 UI` 线框生成的 Streamlit 原型，数据以 `0 Input` 文件夹为数据库。

## 运行

```bash
pip install -r requirements.txt
python -m streamlit run app.py
```

## 目录结构

```
04 Coding/
├─ app.py                 # 入口：侧边栏导航 + 全局样式
├─ .streamlit/config.toml # 主题（主色 #364add）
├─ requirements.txt
├─ src/
│  ├─ config.py           # 路径与常量
│  ├─ enums.py            # 枚举值
│  ├─ data_loader.py      # 读取 0 Input（Excel/CSV）
│  ├─ data_writer.py      # 写回 0 Input
│  ├─ budget.py           # 工作日 / 费率 / 成本 / 预算校验
│  └─ recommend.py        # 智能推荐
└─ pages/
   ├─ create_project.py   # 模块一 新建项目（4 步向导，预算未通过禁止下一步）
   ├─ modify_project.py   # 模块二 修改项目（3 步，预算仅警告）
   ├─ calendar_view.py    # 模块三 排班日历
   ├─ non_project_time.py # 模块四 非项目时间管理
   └─ data_admin.py       # 模块五 数据管理
```

## 业务规则要点

- 预算校验：**未通过禁止下一步 / 禁止保存**（新建项目）。
- HK 费率折算：1 HKD = 0.92 CNY。
- 在职过滤：`Status != inactive`（大小写不敏感）。
- 日期格式：读写 `DD/MM/YYYY`，内部 `datetime`。
- 列名加载时 strip 规范化。
- 写回：直接覆盖 `0 Input` 内文件（原型，无并发锁）。

详见根目录 `question.md`。

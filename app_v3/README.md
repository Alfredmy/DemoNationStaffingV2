# National Staffing · app_v2（独立可运行副本）

数据与业务代码均在本目录树内，不依赖仓库根下的 `app/` 或 `0 Input/`。

## 目录

```
app_v2/
├─ pages/app.py                 # Streamlit 入口
├─ .streamlit/config.toml
├─ requirements.txt
└─ staffing_utils/
   ├─ 0 Database/               # 原 0 Input
   │  ├─ Staff List.xlsx
   │  ├─ Project List.xlsx
   │  ├─ Staff Calendar.csv
   │  └─ enums.json
   ├─ assets/logo.gif
   ├─ src/                      # 业务逻辑
   └─ pages/                    # 各模块 render()
```

## 本地启动

```powershell
cd "d:\KPMQ\PJ National Staffing\Project\app_v2"
python -m streamlit run pages/app.py --server.headless true --server.port 8502
```

建议用 **8502**，避免与旧版 `app/`（8501）冲突。

## Streamlit Cloud

| 设置 | 值 |
|------|-----|
| Main file path | `app_v2/pages/app.py` |
| Python | 3.12 |

## 相对旧版差异

- 数据目录：`0 Database`（不再用 `0 Input`）
- Staff List 文件名：`Staff List.xlsx`（固定名，不再 glob `Staff List updated*`）
- Logo：`staffing_utils/assets/logo.gif`

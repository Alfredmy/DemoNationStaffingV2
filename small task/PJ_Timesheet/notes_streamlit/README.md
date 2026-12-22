# TS 工时分析工具 — Streamlit Demo

多页面 Streamlit 应用：从 `main.py` 进入，工时分析逻辑在 `pages/app.py`。

## 目录结构

```
notes_streamlit/
  main.py                     # 导航首页（入口）
  pages/
    app.py                      # TS 工时分析工具页面
  staffing_utils/
    template.xlsx               # Excel 输出格式模板
  requirements.txt
  README.md
  _build_app.py               # 从 comments/ 重新合并 pages/app.py（可选）
```

## 运行

```bash
cd notes_streamlit
pip install -r requirements.txt
streamlit run main.py
```

核对时会显示进度（读取计划、Timesheet、AI 差异说明、写入 Excel）。

## AI 差异说明

在 `pages/app.py` **最上方**填写 `api_key` 和 `base_url`。留空则使用规则模板。

## 重新生成 pages/app.py

若 `comments/` 下逻辑有更新，可运行：

```bash
python _build_app.py
```

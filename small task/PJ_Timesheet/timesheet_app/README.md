# Timesheet 工时核对 — Streamlit 应用

## 运行

```bash
cd timesheet_app
pip install -r requirements.txt
streamlit run app.py
```

## 使用

1. 上传计划表 (Staffing `.xlsx`)
2. 上传实计表 (Timesheet `.xlsx`)
3. 点击「开始核对」
4. 查看周汇总 / 逐日对比（不一致单元格标黄）
5. 下载核对结果 Excel 或中间表 CSV

## 文件说明

| 文件 | 说明 |
|---|---|
| `app.py` | Streamlit 入口 |
| `timesheet_comparison.py` | 核对逻辑（调用入口 `run_comparison`） |
| `src/calendar_comparison.py` | 计划表 → 逐日 occupancy 转换 |
| `template.xlsx` | Excel 输出样式模板 |
| `.streamlit/config.toml` | 主题色 `#1E49E2` |
| `requirements.txt` | 依赖 |

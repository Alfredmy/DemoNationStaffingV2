# Timesheet Notes Generator (`comments`)

按 Staffing 计划表 vs 实际 Timesheet 自动生成单周差异分析（Notes + 逐日实际明细）。

## 快速开始

```bash
cd comments
pip install -r requirements.txt
python notes_generator.py
```

默认读取 `data/` 下的示例文件，输出到 `output/notes_result.xlsx`。  
修改 `notes_generator.py` 顶部的 `STAFFING` / `TIMESHEET` / `STAFFING_SHEET` 等变量即可切换周次。

## 主要文件

| 文件 | 说明 |
|------|------|
| `notes_generator.py` | 主入口：Pass A/B 规则 + Excel 输出 |
| `timesheet_comparison.py` | 计划解析、模板样式等共用工具 |
| `src/calendar_comparison.py` | Staffing 计划表颜色 occupancy 解析 |
| `notes ref.md` | 规则文档 |
| `template.xlsx` | 输出 Excel 格式模板 |
| `timesheet_app/` | Streamlit 版（可选部署） |

## 输出说明

- **Notes**：结论（完整性判定 + UT/OT + `. 更新Staffing`）
- **周一实际–周五实际**：逐日 C/G/T/L 明细；与计划不一致的单元格标蓝 `#1E49E2`
- **周一–周五**：从 Staffing 原表复制（值 + 填充色）

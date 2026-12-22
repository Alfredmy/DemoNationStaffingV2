# National Staffing Streamlit 原型

## 运行

```bash
cd "04 Coding"
pip install -r requirements.txt
streamlit run app.py
```

## 结构

- `app.py` — 入口与侧栏导航
- `src/` — 数据加载/写回、预算、推荐、枚举
- `pages/` — 各功能模块（新建已实现主流程；其余为骨架）

## 数据

读写 `../0 Input/`。预算未通过禁止下一步（见根目录 `question.md` Q4）。

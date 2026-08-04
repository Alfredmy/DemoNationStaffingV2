# 查询及修改项目 · UI 初稿

对应需求文档 **§4.2 模块二**。

## 如何预览

浏览器打开本目录 `index.html`。

## 品牌

与模块一相同：Logo `../../03 src/logo.gif`，主题色 `#364add`。

## 页面结构（3 步）

| 步骤 | 内容 |
|------|------|
| Step 1 | 筛选栏（含 Office）→ 项目列表 → 项目信息编辑 → Booking 甘特图 → 日期/Office 调整表单 →「新增员工」推荐抽屉 |
| Step 2 | 预算校验：已发生（删除）+ 在项成本；**超预算仅警告，不阻断** |
| Step 3 | 变更摘要确认 →「确认修改并保存」 |

## Streamlit 可实现性（结论）

**可落地。** 关键点在甘特图，已按 Streamlit 能力收敛：

| UI 区块 | Streamlit 实现 | 说明 |
|---------|----------------|------|
| 筛选 | `st.columns` + `text_input` / `selectbox` | 文档中 Channel 2 已拆为 Direction + Client Type |
| 项目列表 | `st.radio` 或 `st.dataframe` 行选择 | 默认选中筛选结果第一项 |
| 项目信息表单 | 同模块一表单控件 | Opp. code 建议 `disabled` |
| 甘特图 | **Plotly Timeline** 或着色 `dataframe` / HTML table | 仅展示；横轴 = 项目期 ± 1 周 |
| 调整 Booking | 选中员工 + 两个 `date_input` +「应用日期」 | **只更新 session 草稿并刷新甘特，不写库**；持久化在 Step 3 确认保存 |
| 新增员工 | `st.expander` 或 `st.dialog` | 内嵌与模块一相同的推荐表 + radio |
| 删除员工 | `st.button` | 标记删除，Step 2 计入已发生成本 |
| 预算警告 | `st.warning` + 仍显示「下一步」 | 与需求一致：不阻止写入 |
| 确认保存 | `st.button` | 底部普通按钮区，非 sticky |

### 刻意不做 / 实现时简化

1. 甘特格点拖拽改期 → 改为表单改日期；「应用日期」= 预览态更新，非落库。  
2. 左侧列表 + 右侧详情的像素级双栏 → 可用上下两段或 `st.columns([1,2])`。  
3. 新增推荐抽屉的动画 → `expander`/`dialog` 即可。
4. Step 1 内所有人员变更（新增/删除/改期）均先落在内存草稿；仅 Step 3「确认修改并保存」写入三表。

## 说明

- 仅 UI，示意数据，不接 `0 Input`、不写回。  
- 筛选字段对齐 v3.1：用 Opp. code / Direction / Client Type，不用已废弃的 Channel 2 / Project_ID。

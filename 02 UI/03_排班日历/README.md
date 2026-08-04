# 项目排班日历 · UI 初稿

对应需求文档 **§4.3**（文档内编号写作 4.4.x，内容为排班日历）。

## 如何预览

浏览器打开本目录 `index.html`。

## 品牌

与前序模块相同：Logo `../../03 src/logo.gif`，主题色 `#364add`。  
日历单元格颜色按需求对照表（绿/青/橙/灰/红/黄等），**不**用主题蓝覆盖业务色。

## 页面结构（单页，无向导）

1. **筛选**：年份、月份、Office、Grade、姓名、工号 +「应用筛选 / 重置」  
2. **日历矩阵**：纵轴员工（姓名 + Office + StaffNo + Grade），横轴当月日期  
3. **单元格**：文本 = `occupancy_ref`；底色 = `occupancy_type`（leave 再按子类型区分病假红 / 其他黄）  
4. **图例**：对照需求颜色表  

## Streamlit 可实现性（结论）

**可落地。** 本模块是只读大表，Streamlit 实现路径清晰：

| UI 区块 | Streamlit 实现 | 说明 |
|---------|----------------|------|
| 筛选 | `st.columns` + `selectbox` / `text_input` + button | 默认年/月 = 当天所在月 |
| 日历矩阵 | 着色 `st.dataframe`（Pandas Styler）或 HTML `st.markdown(unsafe_allow_html=True)` | 或 Plotly 热力/甘特；员工多时需横向滚动 |
| 冻结首列 | HTML sticky / 或拆成「员工列表 + 日期区」两列 | 原生 dataframe 冻结列能力有限 |
| 图例 | `st.columns` + 色块 markdown | 静态即可 |
| 交互 | 本页只读 | 改 booking → 修改项目；改 leave → 非项目时间 |

### 建议在实现时注意

1. 全所员工 × 31 天矩阵可能很大：先按 Office/Grade 筛选，或分页。  
2. 纯色 `#00FF00` / `#FFFF00` 对比度一般，业务色按文档保留；可用 tooltip 展示完整项目名。  
3. leave 同为 `"S"` 时病假与学习假撞字：需结合业务规则或子类型字段区分（示意中病假用红、考假用黄+字母 E）。

## 说明

- 仅 UI，示意数据，不接 `0 Input`、不写回。  
- 与模块二甘特不同：本页是**全员 × 整月**只读总览，不是单项目编辑。

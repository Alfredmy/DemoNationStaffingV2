# 新建项目 · UI 初稿

对应需求文档 **§4.1 模块一：新建项目**。

## 如何预览

用浏览器直接打开本目录下的 `index.html`。

## 品牌

- Logo：`../../03 src/logo.gif`
- 主题色：`#364add`（按钮、步骤条、匹配分、标签强调色统一）
- 文字深色：`#11233b`

## Streamlit 可实现性（结论）

**整体可落地。** 本线框按 Streamlit 能力收敛设计，无需自定义前端框架即可做出同等信息架构；部分布局会略「流式」而非像素级还原。

| UI 区块 | Streamlit 实现 | 说明 |
|---------|----------------|------|
| Logo + 标题 | `st.logo` / `st.image` + `st.title` | 主题色写入 `.streamlit/config.toml` 的 `primaryColor = "#364add"` |
| 四步向导 | `st.session_state["step"]` + 上一步/下一步 | 顶部步骤条用 `st.columns` + `st.button` 模拟；勿依赖 sticky 底栏 |
| 基本信息表单 | `st.text_input` / `selectbox` / `number_input` / `date_input` | 三列用 `st.columns(3)` |
| 共享要求多选 | `st.multiselect` | Chip 外观无法 1:1，功能等价 |
| 坑位表 | `st.data_editor` | 动态增删行最合适 |
| 预算指标卡 | `st.metric` + `st.success` / `st.error` | 与线框一致 |
| 按坑位推荐表 | `st.dataframe` 或表格 + `st.radio` | **行内单选 + 同行改日期** 需拆成「选人」与「日期」两块，勿强求 HTML 同行编辑 |
| 空推荐态 | `st.warning` | 文案可照抄需求 |
| 汇总确认 | `st.columns(2)` + 表格 | 「创建项目」用 `st.button` |
| 粘性底栏 | **不建议复刻** | 改为页面底部普通按钮区即可 |

### 建议在实现时刻意简化的点

1. 步骤条：可点击跳转保留；视觉用按钮/进度文字，不必做 HTML 卡片步进器。
2. 推荐表：每个坑位先 `radio` 选人，再单独两个 `date_input` 改 Booking（比表格嵌套控件稳）。
3. 不追求 sticky footer、自定义阴影卡片密度——用 Streamlit 原生间距即可。

## 说明

- 仅 UI：不接 `0 Input`，不写回数据。
- 点击「创建项目」仅演示提示。

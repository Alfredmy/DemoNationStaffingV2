# 非项目时间管理 · UI 初稿

对应需求文档 **§4.4**。

## 如何预览

浏览器打开本目录 `index.html`。

## 品牌

Logo `../../03 src/logo.gif`，主题色 `#364add`。leave/training 色块沿用日历对照表（黄 / 浅橙）。

## 页面结构

顶部两个 Tab（Streamlit：`st.tabs`）：

| Tab | 内容 |
|-----|------|
| 新增 | 员工、staffNo、占用类型、子类型（联动）、起止日期 → 冲突校验示意 → 确认新增 |
| 删除 | 选员工 → leave/training 列表多选 → 月历预览 → 确认删除释放 |

## Streamlit 可实现性（结论）

**可落地，且比排班/修改模块更轻。**

| UI 区块 | Streamlit 实现 | 说明 |
|---------|----------------|------|
| Tab 切换 | `st.tabs(["新增", "删除"])` | 天然对应 |
| 员工选择 | 姓名检索框（中英 OR）+ 结果点选 | 与排班日历一致；选中后隐藏 staffNo，内部用 StaffNo 关联 |
| 当月占用预览 | 选人后自动展示月历网格 | 与删除页同格式；黄 leave / 浅橙 training / 绿项目；可切月 |
| 类型 / 子类型 | 两个 `selectbox` | 子类型 options 随类型变化 |
| 日期 | `st.date_input` | 结束 ≥ 开始 |
| 冲突校验 | 查 Calendar 草稿/文件后 `st.warning` | 有冲突用 `st.confirm` 或二次 button |
| 删除列表 | `st.dataframe` 多选 / checkbox 列 | 只列 leave & training |
| 月历预览 | 可选；可用小表或省略 | 非必须 |
| 写入范围 | 只写 Staff Calendar | 明确不碰 Project List / Experience |

### 实现注意

1. 新增：仅更新起止范围内**工作日**；周末/假日不改。  
2. 冲突：提示后允许确认覆盖（按需求）。  
3. 删除：恢复 `None` + `is_bookable=True`；不删 engagement。  
4. 病假与学习假文档都用 `S`：子类型下拉用「S · 病假」「S · 学习假」展示，写入仍为 `S`（或后续规范字段）。

## 说明

- 仅 UI，示意数据，不接 Excel 写回。  
- 「确认新增 / 确认删除」仅弹演示提示。

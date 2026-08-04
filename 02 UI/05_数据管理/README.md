# 数据管理 · UI 初稿

对应需求文档 **§4.5**。

## 如何预览

浏览器打开本目录 `index.html`。

## 品牌

Logo `../../03 src/logo.gif`，主题色 `#364add`。

## 页面结构

| Tab | 内容 |
|-----|------|
| 枚举值管理 | 左侧枚举类别 → 右侧取值表（新增/编辑/停用） |
| 数据勾稽校验 | 手动运行 → 汇总指标 + 规则结果 + 异常明细（警告 vs 阻止） |

枚举类别覆盖第三章：Location、Grade、Region、CN_HK、Direction、Client Type、Sector、Project Role、day_type、occupancy_type、leave 子类型、Currency。

## Streamlit 可实现性（结论）

**可落地。**

| UI 区块 | Streamlit 实现 | 说明 |
|---------|----------------|------|
| Tab | `st.tabs` | 枚举 / 勾稽 |
| 枚举类别 | 左侧 `st.radio` 或 `selectbox` | `st.columns([1,3])` |
| 枚举表 | `st.data_editor` | 增删改；停用用状态列 |
| 保存枚举 | 写 Excel/CSV/json | 各模块启动时加载启用项 |
| 勾稽运行 | `st.button` + Pandas 校验 | 对 `0 Input` 五表做规则扫描 |
| 结果表 | `st.dataframe` + `st.metric` | 警告标黄、阻止标红 |
| 自动触发 | 新建/修改保存后调用同一校验函数 | 本页作手动入口 |

### 实现注意

1. **警告**（员工/项目存在性、费率）：标记异常，不强制阻断浏览。  
2. **阻止**（日期一致性、Calendar 唯一性）：写入路径上拦截保存。  
3. 停用枚举：下拉隐藏；历史已存值仍可读。  
4. Location 行可扩展 CN_HK / Region 映射列（与文档 3.1 一致）。

## 说明

- 仅 UI，示意数据，不写回 Excel。  
- 「保存 / 运行校验」仅演示交互。

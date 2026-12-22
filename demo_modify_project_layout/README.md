# 修改项目 · 排版 Demo

独立预览，不连接 `V3_简化`，不读写 `staffing.db`，也不改原始项目代码。

`app.py` 只预览 Admin「修改项目」。布局参考身份区、分页和底栏，业务规则按当前正式页：

- Step 1 改草稿；结束、取消、解锁、转化、恢复、资料上传是立即写库
- Engagement Status 只读，tentative 只能走「变为 confirmed」
- EM 先刷新、再预选、再「确认修改」才进草稿
- Member 与 EM 分开；退订和移除规则不同
- 项目状态默认「进行中」
- 预算在保存时拦截，不在进入 Step 2 时拦截

`app2.py` 是另一份界面稿，没有按上述规则实现，不要当作正式逻辑。

```powershell
cd "D:\KPMQ\PJ National Staffing\Project\demo_modify_project_layout"
python -m streamlit run app.py --server.port 8502
```

浏览器打开 http://localhost:8502

默认「进行中」会看到 Galaxy Valuation 和 Northwind Advisory。锁定、已到期、已结束请把「项目状态」改成对应项或「全部」。

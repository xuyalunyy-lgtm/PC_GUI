# 发布说明（M1–M3 候选）

本轮交付桌面保存生命周期、能力/问题面板与控件树/布局面板，默认生成器仍为 **v2**。

## 新增行为

### 保存与恢复
- 桌面端「打开 / 保存 / 另存为」走原生对话框，由 Python 原子写盘。
- `Ctrl+S` 保存，`Ctrl+Shift+S` 另存为。
- 浏览器调试下载 JSON 仅显示「已导出」，**不视为已确认写盘**。
- 异常退出草稿：`%LOCALAPPDATA%/LVGLGui/recovery/`；启动可恢复或删除，恢复后为未保存。
- 新建 / 打开 / 加载示例 / 关窗前：保存 / 放弃 / 取消。

### 能力与问题定位
- 属性面板按「WASM ∩ 当前生成器」约束可编辑项；不支持但已有值显示只读原因，不静默删除。
- 问题面板支持错误/警告/信息筛选与点击定位。
- 从 `initial_page` 静态可达性检查；不可达页为**警告**（不阻止生成）。
- 生成前预检：有**错误**则阻止生成成功；警告可生成并保留数量。
- CLI `generate` / `tune` 共用诊断；失败非零退出。

### 控件树与布局
- 可折叠控件树：搜索、Ctrl/Shift 多选、可见/锁定。
- Flex/Grid 属性面板；布局子项 X/Y 为计算位置只读。
- 缩减 Grid 轨道导致子项越界时阻止提交。

## 原先静默、现在会报告的情况

- 事件跳转/目标控件不存在 → **错误**
- 图片 `asset` 缺失 → **错误**
- 无法从初始页静态到达的页面 → **警告（可能不可达）**
- 目录未声明的额外字段 → **警告**（保留原值）

## 已知限制

- 正式桌面端必须使用 `CanvasWebViewHost.exe` SDK 宿主；SDK 宿主不可用会阻止启动，不再自动回退 Edge `--app`，从而避免未保存修改绕过关窗保护。
- `python ui_editor.py --browser-debug` 仅用于 HTTP 调试：可导入、编辑、下载 JSON，但禁止直接本地保存、另存为和写目录生成；状态栏会持续标记该模式。
- 500/1000 控件树性能：Python 侧基线见 `artifacts/perf/editor_scale_report.json`；拖动 10% 退化对比需同机 WebView2 手工测量。
- 控件树本轮不含树内拖拽换父级。
- 完整状态样式编辑器、工程资源打包、设备内存预算不在本轮。

## 发布验收（WebView2）

```powershell
python webview2_automation.py --out artifacts/webview2 --rounds 30 --stress-cycles 1000 --absolute
```

自动化仅在 SDK 宿主地址携带 `?automation=1` 时暴露测试接口。它装载固定 4×500 fixture，执行冷启动、拖动、八方向缩放、平移/缩放、属性编辑、搜索、多选、快速切页和 1000 次混合压力循环；会保存 JSON/Markdown 报告、最终截图、前后端遥测、消息字节、revision 连续性与宿主工作集。普通 `windows-latest` CI 运行烟测和相对退化检测；仅 `webview2-perf` 专用 Windows Runner 阻断绝对帧率目标。

## 建议验证

```powershell
python -m unittest test_document_lifecycle test_capability_diagnostics test_widget_tree_layout test_preview_fast_path test_professional_edit test_canvas_web
python bench_editor_scale.py
python ui_editor.py
```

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

- Edge `--app` 备用宿主无 `FormClosing` 拦截（仅 WebView2 SDK 宿主完整支持关窗保护）。
- 500/1000 控件树性能：Python 侧基线见 `artifacts/perf/editor_scale_report.json`；拖动 10% 退化对比需同机 WebView2 手工测量。
- 控件树本轮不含树内拖拽换父级与虚拟滚动。
- 完整状态样式编辑器、工程资源打包、设备内存预算不在本轮。

## 建议验证

```powershell
python -m unittest test_document_lifecycle test_capability_diagnostics test_widget_tree_layout test_preview_fast_path test_professional_edit test_canvas_web
python bench_editor_scale.py
python ui_editor.py
```

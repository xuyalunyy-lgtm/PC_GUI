# 数据绑定与三端场景调试

## 绑定工作流

Inspector 的“连接数据”统一使用两条命令：

- `preflight_data_binding` 是只读操作，返回标准化 `plan`、逐控件结果、全工程影响位置、警告、错误和模拟预览。
- `apply_data_binding_plan` 会按 `base_revision` 重新预检查。版本不一致或任一目标失败时不写文档；成功时只产生一个 revision 和一个撤销单元。

新增绑定始终写成对象格式：

```json
{"point":"device.temperature","mode":"two_way","transform":"identity"}
```

旧字符串绑定仍可读取。多选配置仅作用于当前选区；修改数据点归属策略时，预检查结果会列出该数据点在全工程中的绑定位置。

## 原生模拟器数据轮播

1. 选中控件，打开「连接数据」。LVGL 8.4 和组件定义中使用「连接数据 · 仅模拟」。也可以在命令搜索中选择「连接模拟数据」。
2. 选择文字、数值、选中状态、颜色等属性，然后选「模拟数据」。列表、表格和图表选「展示内容」会直接打开模拟设置。列表已有子控件时，请改用空列表或直接设置其中的子控件。
3. 从内置预设开始，修改内容即可转为自定义。每个属性可配 2 至 64 组，间隔为 0.2 至 3600 秒，支持毫秒精度。第三步可暂停轮播或单步查看下一组。
4. 确认应用后重新启动「原生验证」。再次打开同一属性可以更改或移除设置。移除后恢复默认行为，空白展示控件可能再次播放自动示例。要查看设计原值，可关闭「设计工具 → 原生模拟器数据轮播」再启动原生验证。

文字、整数、布尔或颜色每行一组。布尔值可填「开」「关」，颜色使用 `#RRGGBB`。图表每行一组曲线，用逗号分隔 2 至 64 个整数采样点。列表、表格和选项用空行分组，表格用 `|` 分列。下面两组表格数据可以直接粘贴到输入框。

```text
温度|24 °C
湿度|48 %

温度|32 °C
湿度|62 %
状态|需要通风
```

轮播配置保存在控件的 `simulator_data` 字段中。它沿用向导的预检查和撤销流程，不创建数据点，也不修改现有绑定。更改配置后，编辑画布和交互预览仍使用原有数据。导出的 C 代码、字库和固件同步清单均排除这些设置。

## 状态来源

选中已绑定控件后，画布选框和 Inspector 会显示最终来源。详情包含设计值、页面值、设备值、用户覆盖、在途/待办写入、失败输入和最终采用原因。“恢复数据控制”会在执行前显示即将恢复的设备值。

来源变化属于运行态，只通过 `ui_delta.selected_value_sources` 更新，不写入 DSL 或撤销栈。

## `.agscenario.json`

调试场景使用 `agent-gui-debug-scenario-v1`，独立于工程 DSL。场景记录语义目标（页面、组件实例路径、控件 ID），不记录鼠标坐标或编辑器面板操作。导入和重放默认严格校验工程结构与数据契约两个 SHA-256 指纹。

数据中心提供录制、暂停、停止、保存、打开、按原时序重放、单步和结束重放。按住 Shift 点击“重放”可立即执行。重放使用临时运行会话；结束后恢复用户原来的页面状态、设备数据、导航历史和焦点，不改变工程脏状态。

Python/WebView2 结果使用 `agent-gui-debug-result-v1`，按动作索引保存检查点。比较器在第一个不一致字段停止并报告预期值和实际值。

```powershell
python -m scripts.automation.scenario_compare webview-result.json device-result.json
```

## 设备测试接入

Generator API v3 在 `test_support` 生成：

- `ui_scenario_runner.h/.c`：无文件系统、JSON、WebView2、SDL 或 Mock 依赖的 `init / step / query_checkpoint / deinit` 运行器。
- `scenario_to_c.py`：将 `.agscenario.json` 转换为静态 `ui_scenario_action_t` 数组。

示例：

```powershell
python test_support/scenario_to_c.py smoke.agscenario.json smoke_actions.c
```

宿主实现 `ui_scenario_host_t.dispatch`、`query_checkpoint` 和可选的 `now_ms`，再逐步调用 `ui_scenario_step()`。这些文件不会进入生成包的生产 `CMakeLists.txt`，设备工程需要显式加入测试目标。

数据回调队列是单生产者/单消费者（SPSC）。多线程生产者必须在设备数据适配层串行化。LVGL 定时器每 10 ms 消费队列并检查默认 3 秒写入超时；可用 `ui_data_bindings_set_write_timeout()` 配置。队列满时通过 `ui_data_bindings_dropped_events()` 报告，不会静默覆盖旧事件。失败输入保存在独立缓存中，并可调用 `ui_data_bindings_retry_failed()` 显式重试。

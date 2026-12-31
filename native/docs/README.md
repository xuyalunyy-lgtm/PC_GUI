# LVGL Studio 开发指南

[工作台与构建](../README.md) · [固件接口](export.md) · [逐页画面对照](controls.md) · [测试及性能采集](validation.md) · [功能核对清单](PARITY.md)

## 从哪里开始修改

| 任务 | 入口 | 需要重点复测的内容 |
|---|---|---|
| 修改布局或缩放算法 | [场景解析](../model/scene.cpp) | 组件覆写、透明图片、序列帧、两版画面对照 |
| 编辑、撤销和恢复 | [工程模型](../model/document.cpp)、[编辑操作](../model/structure.cpp)、[草稿](../model/draft_store.cpp) | 当前页、选区、未保存标志、多个窗口的独立草稿 |
| 显示或估算工程内容 | [工程模型](../model/document.h)的 `shownProject()`、`resolvedProject()`、`hostProject()` | 查看导出目标时读到的是该目标，编辑、保存、草稿和导出只读 `project()`。目标视图只读、目标消失后回到工程本身、导出文件不变，见[目标视图测试](../tests/unit/target_view_tests.cpp) |
| 修改工作台 | [窗口](../ui/window/)、[主题](../ui/appearance.cpp)、[画布](../ui/canvas.cpp) | 浅深色、窄窗口、键盘焦点、停靠布局 |
| 修改模拟器或验证程序 | [编译与进程通信](../toolchain/)、[固件宿主](../firmware/hosts/) | 两个独立预览进程、模拟器、严格编译和打包离线自检 |
| 修改控件或生成器 | [导出器](../export/)、[固件](../firmware/) | 导出清单、页面栈、控件生命周期、两版实际 LVGL 运行 |
| 调整打包 | [构建与打包脚本](../tools/) | 私人影集不进入 ZIP，临时测试包不替换正式版 |

## 工作台分工

[Window](../ui/window/window.cpp) 负责组合面板、菜单、窗口状态和跨面板操作。各面板的控制器是窗口的成员，控件继续使用 Qt 的父子层级。设计变更通过 \`Document\` 提交，刷新字段时共用窗口的更新标志，避免刷新反过来触发编辑。

| 功能 | 修改入口 |
|---|---|
| 数据点和导出目标 | [数据表](../ui/window/data_table.cpp)、[目标表](../ui/window/target_table.cpp)各自负责表格和校验。[窗口回调](../ui/window/window_data.cpp)提交修改，失败时保留输入 |
| 页面和控件 | [页面属性](../ui/window/page_inspector.cpp)、[控件属性](../ui/window/widget_inspector.cpp)、[绑定草稿](../ui/window/binding_inspector.cpp)、[控件配置对话框](../ui/window/control_dialogs.cpp) |
| 控件库和组件 | [控件库](../ui/window/widget_library.cpp)、[列表和图层绘制](../ui/window/control_list.cpp)、[组件编辑窗口](../ui/window/window_components.cpp) |
| 仿真和交付 | [实时数据与监视](../ui/window/live_panel.cpp)、[核对及异步导出](../ui/window/delivery.cpp) |

修改工作台后运行 [控件树快照](../tests/unit/window_tree_tests.cpp) 和 [双目标操作测试](../tests/unit/window_flow_tests.cpp)。预期界面发生变化时，先核对 [快照文本](../tests/unit/window_tree.txt) 的差异，再更新对应行。

## 固件导出器

[导出入口](../export/exporter.cpp)负责协调模拟器和正式固件共用的生成步骤。[阶段接口](../export/pipeline.h)区分工程分析结果、页面生成结果和交付摘要。

1. [工程分析](../export/analysis.cpp)收集控件、数据点和媒体引用，按页面顺序分配 C 符号。页面注册表和接入示例使用同一组符号。
2. [页面生成](../export/pages.cpp)输出控件、绑定和状态表，收集字形并登记[图片](../export/image_export.cpp)。[像素格式](../export/firmware_assets.cpp)和[字形收集](../export/font_export.cpp)也供估算器使用。
3. [运行时](../export/runtime.cpp)按实际使用的功能生成接口和配置。字体检查通过后才把模拟器的像素写入磁盘。
4. [接入示例](../firmware/examples/)按模板生成。[模板展开](../export/templates.cpp)要求每个占位符都有值，每个值都在模板中使用，插入的文字不会再展开。新增模板时同步登记 [Qt 资源](../firmware/templates.qrc)。
5. [源文件列表](../export/source_list.cpp)排除接入示例。[交付清单](../export/notes.cpp)核对原目录的文件归属并生成摘要，最终由[发布模块](../export/publish.cpp)写入和回滚。

## 增加控件

1. 在 `model/scene.cpp` 的 `widgetTypes()` 添加类型及能力。范围、数值绑定、整段内容绑定、操作事件、多行编辑与序号选择互相独立。设置选中序号的控件必须同时给出行数上限。容器仍由 `isGroup()` 处理。
2. 在 `model/catalog.cpp` 添加控件库分组、默认值和控件示例。控件库按用途排序，`controlTypes()` 保留模型顺序。图层和控件库共用 `ui/window/control_list.cpp` 的图标。
3. 核对预览、固件创建、导出和资源估算。C 端不依赖 Qt 描述表，列表等控件的解析上限由 `firmware/shared/widget_advanced.h` 实施。
4. 用 `controlContracts`、`controlDiagnostics` 和 `inspectorContracts` 固定行为。两版 `gallery` 会核对示例是否覆盖全部描述项，检查图标、Flash、RAM，实际预览并编译核对生成代码。调整行数上限时，同时更新预览内核的 `row_limits` 边界测试。

## 依赖和测试

`studio_scene` 供 `studio_model` 和 `studio_export` 共用。媒体、资源估算、预览通信和编译任务各有独立目标。需要 QWidget 的独立模拟器窗口由 `studio_ui` 编译。两个 LVGL 版本各自在独立的 CMake 构建树和进程内运行，唯一的 [lv_conf.h](../firmware/lv_conf.h) 用于预览、固件测试和 SDK。变更它后须重新构建两版静态库。

以下命令在已经配置好 Qt、CMake、编译器和字体的开发环境中，从仓库根目录执行。

```sh
cmake --build build/native-studio --target studio_structure_tests studio_recovery_tests
ctest --test-dir build/native-studio -R 'studio_(structure|recovery)_tests' --output-on-failure
python -B -m unittest native.tools.test_validation native.tools.test_packaging
```

模型测试不依赖 Qt Widgets。单独验证导出库时，按[独立编译说明](export.md)配置 `native/export`。添加 Qt 用例时，在 [tests/unit/CMakeLists.txt](../tests/unit/CMakeLists.txt) 调用 `studio_test`，指定用例、被测模块与超时。性能采集程序 `studio_bench` 和基线在 [bench](../bench/) 中，不进入正式包。

## 存储和恢复

- `.lvgs` 是独立交付文件。读取支持第 1、2 版。第 2 版按原始 RGBA 的 SHA-256 摘要复用记录，序列帧仍按播放顺序恢复。MP4 保留原始文件内容。
- 分离式 JSON 将图片保存到 `<完整文件名>.assets/<摘要>.rgba`。读入时核对摘要和像素长度。存储时先完成图片、最后原子替换 JSON。不要单独重命名或移动 JSON 文件。若需单文件，请在编辑器中另存为 LVGS。
- 编辑器为每个工程会话单独加锁，在应用数据目录下的 `recovery/` 写入独立草稿。写失败后延时重试。当前进程或其他窗口仍占用的草稿不会列入恢复列表。恢复后请另存，删除草稿需要再次确认。
- “帮助 → 打开日志目录”打开本机 `logs/`，保留当前日志和两份旧日志，每份最多约 2 MiB。

## 代码检查

使用 [clang-format](../.clang-format) 格式化 C、C++ 与头文件。CMake 对项目代码默认开启严格警告。Linux [自动检查](../../.github/workflows/native-linux.yml) 使用 ASan 和 UBSan，视频解码由 Windows 实机验证。

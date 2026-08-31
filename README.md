# UI 生产力工具

零第三方依赖的 Qt/LVGL 原生 UI 代码生成与微调 CLI，需要 Python 3.10+。

桌面界面：

```powershell
python ui_productivity_gui.py
```

界面支持 JSON DSL 编辑、校验、LVGL 9 原生代码预览和选择目录生成文件。
点击“添加图片”可选择本地图片；图片会复制到项目 `images/` 目录，并自动插入一个 `image` widget 到 JSON。
选中渲染区中的图片后点击“重命名图片”，会同步重命名文件并更新 JSON 中的全部引用。
每次启动桌面工具都会清空并重新记录 [ui_productivity_gui.log](C:/Users/Administrator/Desktop/Agent_GUI/ui_productivity_gui.log)，界面底部也会显示本次运行日志。
导入时会自动将中文或特殊字符文件名改为 ASCII 安全名（如 `产品展示图.png` → `image_eea54064.png`），扩展名保留，并在状态栏显示原文件名。
GIF 在桌面预览中会按帧循环播放；模拟器会在添加图片或构建前自动把项目引用的图片转换为 `lvgl_assets/ui_img_*.c`。多帧 GIF 使用 LVGL 9 `lv_gif` 解码器播放；由于该解码器最大支持 480 px 宽度，超出时工具会保留动画、帧时长和循环设置并自动缩放到 480 px 宽。目标工程需启用 `LV_USE_GIF=1`。
顶部“屏幕”宽高会实时影响 Canvas 渲染比例；也可在 DSL 中设置 `"screen": {"width": 320, "height": 240}`。
顶部固定显示 `Framework: LVGL` 与 `LVGL 9`，保存、生成和模拟器使用同一目标版本。
“加载示例”包含全部支持的控件类型，适合直接观察每类控件的生成和渲染效果。
在 Canvas 中点击控件可选中；拖动控件可移动，拖动选中框右下角可调整宽高，修改结果会同步回左侧 DSL。
双击 Canvas 中的控件，会自动定位并高亮左侧 JSON 中对应的 widget 对象。
左侧“控件列表”可快速选择控件；选中后可在“选中控件属性”面板修改位置、尺寸、文字、图片和组件引用。
“页面”区域提供“添加控件”快捷按钮，可直接添加文本、按钮、滑块、容器和图片到当前页面；新控件会自动生成唯一 ID 并选中。
右侧“预览与代码”工具栏支持放大预览、放大代码和双窗口布局，并用状态徽标区分 `TK 编辑 / 等待 LVGL / LVGL 同步中 / LVGL 实时`。
左侧编辑区按“设计 / 工程 / 交付 / 资源 / 诊断”分组，每组再提供页面、控件和问题等二级页签。
顶部工具栏按“项目操作 / 目标与预览设置”分级；运行使用绿色、停止使用红色提示，减少误操作。
“生成结果”会显示本次输出文件、大小和静态校验状态，并可直接打开输出目录。真实构建统一在“模拟器”中通过“预检 → 构建 → 运行”完成，不需要单独配置 SDK。
“生成 Diff”会在写入前比较目标目录与计划生成文件；不会修改输出目录。左侧“交付 / 导航 / 资源 / 组件库 / 问题”页签分别用于审查生成结果、页面跳转和孤立页面、图片引用/尺寸/GIF 帧数、收藏组件和生成前问题。
Canvas 支持网格、拖动吸附、单控件对齐以及多控件等距分布；页面区提供主页、设置、列表和弹窗模板。
顶部“语言”下拉框支持中文和 English 界面切换；语言设置只影响工具界面，不会修改 DSL 内容、图片名称或生成代码。
多页面项目选中按钮后，可在同一属性面板的“点击动作”中选择“跳转页面”或“返回上一页”，选择目标页面后点击“应用属性”；对应的 `events.clicked` 会自动写入 DSL。
运行模式只执行控件事件：单击按钮触发导航，双击不会选中控件或定位 JSON；返回事件在没有运行历史时会回到项目初始页面。
支持 `Ctrl+Z` / `Ctrl+Y` 撤销和重做布局操作，`Ctrl+D` 复制选中控件，`Delete` 删除选中控件。
校验会拒绝重复 ID、未知组件类型、非法标识符和负尺寸；属性修改会更新编辑器中的 DSL，再由“保存 DSL”写入磁盘。

```powershell
python ui_productivity.py generate examples/dashboard.json -o build
python ui_productivity.py tune examples/dashboard.json --set save_button.width=180 -o build
python ui_productivity.py sync build/dashboard.cpp -o build/dashboard.synced.json
python ui_productivity.py compile-verify build/dashboard.cpp --compiler c++ -I path/to/qt/include -D QT_NO_DEBUG
python ui_productivity.py verify build/dashboard.cpp
python ui_productivity.py doctor
```

`tune` 更新 DSL 和生成代码，同时仅替换 `GUI GENERATED` 区域并保留已有 `USER SLOTS` / 自定义容器代码。`compile-verify` 使用本机 C/C++ 编译器的语法检查并输出 stderr。输入 DSL 示例见 `examples/dashboard.json`。
LVGL 示例见 `examples/lvgl_dashboard.json`。
`verify` 是不依赖编译器的静态门禁：检查生成区/用户防区标记配对及绝对路径。
`doctor` 只读检查本机 Python、Tkinter 和 C/C++ 编译器可用性。
所有页面和组件入口都带有跨平台 `UI_EXPORT` 标记，便于动态库预览内核加载符号。

页面还可声明独立组件：`components: [{"name":"meter","width":120,"height":40}]`。生成结果为 `comp_meter.h/.cpp` 或 `comp_meter.h/.c`，组件代码与页面隔离，子节点布局基于宿主 `w/h`。

图片控件使用 `{"type":"image","asset":"hero.png"}`：Qt 生成 `:/images/hero.png`；LVGL 8 生成 `LV_IMG_DECLARE(ui_img_hero)` / `lv_img_set_src`，LVGL 9 生成 `LV_IMAGE_DECLARE(ui_img_hero)` / `lv_image_set_src`。生成文件会保留资源元数据，因此 `sync` 能恢复图片类型、资产名和目标版本；禁止绝对路径、`..` 路径及会生成同一 `ui_img_*` 符号的重名图片。

多页面项目使用 `pages` 数组和 `initial_page`：`python ui_productivity.py generate examples/multi_page.json -o build` 会生成各页面文件以及 `ui_router.h/.cpp` 或 `ui_router.h/.c`。按钮可通过 `events.clicked` 配置 `{"action":"navigate","page":"settings"}` 或 `{"action":"back"}`。GUI 中可在“页面”列表新建、复制、重命名、删除页面，并在“运行模式”中点击按钮测试页面导航。
多页面项目使用 `PAGE.WIDGET.PROPERTY=VALUE` 形式执行 CLI 微调，例如 `python ui_productivity.py tune project.json --set home.settings_button.width=160 -o build`；对单页面 DSL 仍使用原来的 `WIDGET.PROPERTY=VALUE` 形式。

GUI 固定使用 LVGL 9：顶部会直接显示 `Framework: LVGL` 与 `LVGL 9`，不再提供 Qt 或 LVGL 8 选择。打开旧 Qt/LVGL 8 DSL 后，预览、生成和保存都会转换为 LVGL 9。CLI 仍保留多框架兼容能力，便于维护已有项目。

## 内置字体

应用内置 `fonts/SourceHanSansSC-Regular.otf`（Source Han Sans SC，SIL Open Font License 1.1）。GUI 以 Windows 私有字体方式加载它，不会安装或修改系统字体；完整许可证位于 `fonts/LICENSE-SourceHanSansSC.txt`。内置运行时同时包含 Node 与官方 `lv_font_conv`，模拟器构建时会扫描 DSL 文本并生成 `dependencies/fonts/ui_project_font.c`，因此项目中实际使用的中文不会受 LVGL 默认 CJK 子集限制。

LVGL 多页面路由器提供 `ui_router_destroy(router)`。应用退出或不再使用路由器时调用它，它会删除当前页面并释放路由器内存；不要在销毁后继续使用该指针。Qt 路由器由 Qt 父子对象机制自动清理，无需额外的 C 销毁函数。

发布前请在目标 SDK 中执行真实编译：`compile-verify` 只进行单个源文件的语法检查，Qt 项目还必须启用 CMake 的 `CMAKE_AUTOMOC`（或等效 MOC 流程）并完成链接；LVGL 项目必须使用所选的 LVGL 8/9 头文件、`lv_conf.h` 与已转换的图片资源进行完整构建。

## LVGL 真实模拟器（第一版）

“模拟器”页签现支持 `LVGL 9 + Windows Driver`：点击“下载 LVGL 9”可从官方 GitHub 拉取固定稳定版本 `v9.5.0`（优先 Git，失败时下载 ZIP），完成后自动填入 LVGL 根目录。

发布版本采用“应用内置运行环境”：发行目录的 `runtime/` 内包含 LVGL、CMake 4.4.3、Ninja 1.13.2 与 LLVM-MinGW clang（x64 UCRT）。GUI 会优先直接使用它，用户无需安装或下载任何编译工具，也不需要修改系统 `PATH`。发布前由构建人员执行 `python prepare_runtime.py`，然后将生成的 `runtime/` 与应用程序一同交付（该目录体积较大，因此不提交 Git）。工具链来自 [CMake 官方发布](https://github.com/Kitware/CMake/releases)、[Ninja 官方发布](https://github.com/ninja-build/ninja/releases) 和 [LLVM-MinGW 官方发布](https://github.com/mstorsjo/llvm-mingw/releases)。

开发版若没有随附 `runtime/`，应用会在后台自动准备本地缓存，仍不需要用户分别下载。模拟器页仅保留“检查内置环境”和“修复内置环境”；项目图片会自动转换，也可以在“资源 → 图片资源”点击“转换为 LVGL 资源”手动刷新。

完成后按“预检 → 构建 → 运行”即可启动真实 LVGL 窗口。多页面项目的交付目录会按职责分为 `pages/`、`components/`、`router/` 和 `dependencies/`；其中 `dependencies/images/` 保存原始图片，`dependencies/lvgl_assets/` 保存可直接编译的 LVGL C 资源。模拟器工程会写入所选输出目录下的 `.ui_simulator/`，并使用这份交付资源；SDK、工具链缓存、图片源文件、转换后的 `lvgl_assets/` 和模拟器工程均忽略 Git。“停止”会终止模拟器进程。SDL2 与 LVGL 8 将在后续版本加入。

实时预览使用带序号确认的本地 UDP IPC；位置、尺寸和样式命令只有收到模拟器 `ACK` 后才视为成功。画面通过 Windows 命名共享内存直接传输 ARGB8888 帧，窗口截图仅作为旧模拟器兼容回退。默认启用“自动重建”：文字、图片、页面结构等不能热更新的修改会关闭过期模拟器，在原输出目录增量构建并重新运行。

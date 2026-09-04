# UI 生产力工具

零第三方依赖的 LVGL 原生 UI 代码生成与微调 CLI，需要 Python 3.10+。

新设备（拉代码后只需做一次）：

```powershell
.\bootstrap_runtime.ps1
```

脚本会检测/恢复 `runtime/`（LVGL、CMake、Ninja、LLVM-MinGW、字体转换器、SDL2）、按 `preview_wasm/toolchain.lock.json` 安装 emsdk，并执行 `python preview_wasm/build.py`。仅准备工具链可加 `-SkipBuild`；强制重装 emsdk 用 `-ForceEmsdk`。

桌面界面：

```powershell
python ui_editor.py
# 或
python ui_productivity_gui.py
```

## 产品定位

主预览是**即时所见即所得的 UI 绘制画布**（Tk 场景渲染；WebView2 为可选增强）。DSL 或属性一变，画面立即绘制，**不依赖** CMake、Ninja、LVGL 或外部模拟器。

现有 LVGL 模拟器降级为用户主动执行的 **「验证 LVGL / 运行模拟器」** 工具，用于交付前确认生成 C 在真实 LVGL 中可编译、可运行。

生成端已为 slider/bar/arc 提供与即时画布更接近的默认样式（细轨道、浅色旋钮、圆弧中心数值）。主题级差异仍可能存在；可用 DSL `style` / `styles` 进一步对齐。

## 桌面界面职责

- **主预览：即时画布**（默认，`Ctrl+1`）。嵌入主界面中央；使用 DOM/CSS 绘制常规控件，SVG 绘制 arc / slider / switch / bar 等；支持选中、拖拽、缩放与布局辅助叠层。
- **布局辅助**（`Ctrl+2`）。在即时画布上显示网格、边界与选中框，不是伪设备预览。
- **LVGL 验证详情**（`Ctrl+3` / 高级 → 模拟器）。仅在用户点击「验证 LVGL / 运行模拟器」后显示真实帧、构建日志、差异与设备窗口入口。
- **编辑交互**：Tk 负责 DSL 编辑、控件树、属性面板、撤销/重做与快捷键。顶部「运行」模式下可在即时画布上点击按钮跳转、切换开关/复选框、拖动滑块（无需先开 LVGL 模拟器）。

界面支持 JSON DSL 编辑、校验、LVGL 9 原生代码预览和选择目录生成文件。
点击“添加图片”可选择本地图片；图片会复制到项目 `images/` 目录，并自动插入一个 `image` widget 到 JSON。
选中控件后点击“重命名图片”，会同步重命名文件并更新 JSON 中的全部引用。
每次启动桌面工具都会清空并重新记录 [ui_productivity_gui.log](ui_productivity_gui.log)，界面底部也会显示本次运行日志。
导入时会自动将中文或特殊字符文件名改为 ASCII 安全名（如 `产品展示图.png` → `image_eea54064.png`），扩展名保留，并在状态栏显示原文件名。
GIF 在即时画布按帧播放；LVGL 验证模拟器由 LVGL 9 `lv_gif` 解码器播放（最大宽度 480 px，超出自动缩放）。模拟器会在构建前把项目引用的图片转换为 `lvgl_assets/ui_img_*.c`。目标工程需启用 `LV_USE_GIF=1`。
顶部“屏幕”宽高会实时影响主预览与布局比例；也可在 DSL 中设置 `"screen": {"width": 320, "height": 240}`。
顶部固定显示 `Framework: LVGL` 与 `LVGL 9`，保存、生成和模拟器使用同一目标版本。
“加载示例”包含全部支持的控件类型，适合在即时画布中观察，并用「验证 LVGL」核对原生效果。

右侧状态徽标区分 `即时预览就绪 / 加载中 / 内核不可用`；LVGL 的 live/stale/rebuilding 仅出现在验证详情。
左侧编辑区按“设计 / 工程 / 交付 / 资源 / 诊断”分组。
顶部「验证 LVGL / 运行模拟器」为绿色、停止为红色。编辑停笔**不会**自动编译或关闭验证窗口。
设置中「自动重建」仅作用于已手动开启的 LVGL 验证会话，不影响即时画布。
「更多 ▾ → 修复 WebView2」可检测/准备 WebView2 运行时并重新初始化即时预览内核。

在即时画布中点击控件可选中；拖动可移动，拖动选中框右下角可调整宽高，修改结果会同步回左侧 DSL。
双击控件会自动定位并高亮左侧 JSON 中对应的 widget 对象。
左侧“控件列表”可快速选择控件；选中后可在“选中控件属性”面板修改位置、尺寸、文字、图片和组件引用；属性一改，即时画布立即更新。
“页面”区域提供“添加控件”快捷按钮。
Canvas 支持网格、拖动吸附、单控件对齐以及多控件等距分布。
顶部“语言”下拉框支持中文和 English 界面切换。
多页面项目选中按钮后，可在“点击动作”中配置跳转/返回。
运行模式只执行控件事件。
支持 `Ctrl+Z` / `Ctrl+Y` 撤销和重做，`Ctrl+D` 复制，`Delete` 删除。
校验会拒绝重复 ID、未知组件类型、非法标识符和负尺寸。

## 即时画布技术要点

- 本地 WebView2 / Edge 宿主 + 离线 `canvas_web/` 渲染包（不访问外网）。
- `ProjectDocument` 为唯一 DSL 数据源；`CanvasBridge` 以 revisioned `load` / `patch`（JSON Pointer `add`/`replace`/`remove`）同步到 Web。
- Web → Python 发送 `select` / `move` / `resize` / `reparent` 等意图，不直接改 DSL。
- 拖拽过程在 Web 侧每帧预览，松手后一次写入历史。
- 内核不可用时明确提示「即时预览内核不可用」并提供修复入口，**不会**静默回退为「等待 LVGL」或线框伪预览。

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

## LVGL 设计系统与业务接口

LVGL 9 DSL 现支持常用控件：`switch`、`checkbox`、`bar`、`arc`、`dropdown`、`roller`、`textarea`、`keyboard`、`list`、`table`、`tabview`、`tileview`、`chart`、`scale`、`meter`、`spinner` 和 `led`，以及既有基础控件。控件可声明 `layout: {"type":"flex", ...}` 或 `grid`，尺寸可使用像素、`"50%"` 和 `"content"`。

除兼容原有 `style` 外，可用 `styles` 为 LVGL part/state 声明状态样式，例如 `{"part":"main","state":"pressed","props":{"bg_color":"#112233"}}`。事件可使用 `clicked`、`pressed`、`released`、`value_changed`、`focused`、`scroll` 等，并支持导航、显示/隐藏、状态切换、属性设置及业务回调。

页面可通过 `binding` 将属性映射为业务 model key。**LVGL 9 默认生成 Generator API v2**：

- 入口：`ui_generated.h`、`ui_hooks.h`、`user/ui_user_hooks.c`（仅首次创建，再生不覆盖）
- 页面：`pages/ui_page_<name>.{h,c}`，上下文结构 `ui_page_<name>_t`，API：`init` / `deinit` / `set_text|value|checked` / `register_group`
- 组件：`components/ui_component_<name>.*`（兼容宏 `comp_<name>_create`）
- 路由：`ui_page_id_t` + `ui_router_create(parent, hooks, user_data)` / `navigate` / `back` / `replace`
- Manifest：`generator_api_version: 2`；覆盖前会把非空 USER SLOTS / LIFECYCLE / CUSTOM 导出到 `user/legacy_slots/` + `migration_report.json`

接入示例：

```c
#include "ui_generated.h"
#include "ui_user_hooks.h"

ui_project_hooks_t hooks;
memset(&hooks, 0, sizeof(hooks));
ui_user_hooks_configure(&hooks);  /* 在 user/ 中绑定回调 */
ui_router_t *router = ui_router_create(lv_screen_active(), &hooks, NULL);
ui_router_navigate(router, UI_PAGE_ID_SETTINGS);
```

Qt / LVGL 8 与显式 `generator_api_version=1` 仍输出 v1（`page_*_create`、静态控件指针）。CLI 命令名不变。

生成多页面项目时还会产出 `ui_manifest.json` 与硬件无关的 `CMakeLists.txt`：它们只依赖 LVGL，不包含显示、触摸、输入或板级代码。

布局由 `layout_engine.resolve_page_layout` 统一计算 Absolute / Flex / Grid，即时画布与属性面板共用同一 `LayoutSnapshot`。模拟器预览 IPC 支持 `SNAPSHOT_GEOMETRY`（写入 `geometry_snapshot.json`，不进入交付 CMake）。

通过 `focusable` 和 `focus_order` 可声明输入焦点顺序；生成代码的 `ui_page_*_register_group(page, group)` 只把控件注册到调用方提供的 `lv_group_t`，不会创建或绑定任何硬件输入设备。项目的 `translations` 对象会交付为 `ui_strings.json`，并在 `ui_manifest.json` 中列出语言代码。

工作区三栏支持拖拽分隔、折叠、窄屏抽屉，以及 25%–400% 缩放；布局写入 `ui_productivity_settings.json`（不进 undo/DSL）。属性面板按「基础 / 布局 / 外观 / 数据 / 事件」分组，宽高支持 `120` / `50%` / `content` / `auto`。

## 内置字体

应用内置 `fonts/SourceHanSansSC-Regular.otf`（Source Han Sans SC，SIL Open Font License 1.1）。GUI 以 Windows 私有字体方式加载它，不会安装或修改系统字体；完整许可证位于 `fonts/LICENSE-SourceHanSansSC.txt`。内置运行时同时包含 Node 与官方 `lv_font_conv`，模拟器构建时会扫描 DSL 文本，并按用到的 `style.font_size`（8–48，默认 14）分别生成 `dependencies/fonts/ui_project_font_<size>.c`。控件可写 `"style": {"font_size": 20}`；页面默认字号可用 `"screen": {"font_size": 16}`。项目中实际使用的中文不会受 LVGL 默认 CJK 子集限制。

LVGL 多页面路由器提供 `ui_router_destroy(router)`。应用退出或不再使用路由器时调用它，它会删除当前页面并释放路由器内存；不要在销毁后继续使用该指针。Qt 路由器由 Qt 父子对象机制自动清理，无需额外的 C 销毁函数。

发布前请在目标 SDK 中执行真实编译：`compile-verify` 只进行单个源文件的语法检查，Qt 项目还必须启用 CMake 的 `CMAKE_AUTOMOC`（或等效 MOC 流程）并完成链接；LVGL 项目必须使用所选的 LVGL 8/9 头文件、`lv_conf.h` 与已转换的图片资源进行完整构建。

## LVGL 验证（手动）

点击「验证 LVGL / 运行模拟器」后，工具在 **模拟器 / 验证详情** 中执行预检 → 构建 → 运行。默认后端是 [SDL2](https://docs.lvgl.io/master/integration/pc/sdl.html)（固定 `2.32.10`）；Windows Driver 仅作手动兼容诊断。

发布版本采用“应用内置运行环境”：发行目录的 `runtime/` 内包含 LVGL、CMake 4.4.3、Ninja 1.13.2 与 LLVM-MinGW clang（x64 UCRT）。GUI 会优先直接使用它。发布前由构建人员执行 `python prepare_runtime.py`。即时预览优先使用系统 Edge WebView2 Runtime；通过本地编译的 `CanvasWebViewHost.exe`（WebView2 WinForms 宿主）嵌入主界面，不要求安装完整 Edge 浏览器。首次启动或“修复 WebView2”会按需拉取 WebView2 SDK 并编译宿主到 `runtime/webview2/sdk/`。

开发版若没有随附 `runtime/`，验证流程会在后台自动准备本地缓存。模拟器页保留“检查内置环境”和“修复内置环境”。

验证成功后可在验证详情查看真实帧、打开设备窗口、构建日志与视觉差异；**即时画布始终保持可编辑**。失败时显示阶段、退出码、最后 IPC 与日志，不覆盖主画布，不自动重试。

正式“生成文件”不含预览后端、IPC 或 SDL 依赖。多页面项目的交付目录会按职责分为 `pages/`、`components/`、`router/` 和 `dependencies/`；模拟器工程写入 `.ui_simulator/`。

## 预览一致性与 CI

SSIM fixture 包：`preview_wasm/fixtures/pack.py`（深色/CJK、Flex-Grid、多组件、状态、GIF mask、失败路径）。

```powershell
python preview_wasm/verify_fixture_pack.py          # Native+WASM（需 runtime）
python preview_wasm/verify_fixture_pack.py --wasm-only
$env:RUN_SSIM_FIXTURES=1; python test_ssim_fixture_pack.py
```

产物写入已忽略的 `artifacts/preview_consistency/`。V3 生成（`generator_api_version=3`）额外写出 `ui_warnings.json` / `ui_budget_report.json` / `ui_source_map.json`。

GitHub Actions：`.github/workflows/release-gate.yml`（Windows）固定执行 bootstrap → 全量 unittest → Node 冒烟 → 两套基线 SSIM → fixture 包 → dist 五件白名单与哈希校验。

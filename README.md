# LVGL 可视化开发工具

**Qt 新编辑器 LVGLStudio 是本机默认正式版，后续只迭代 [native/](native/README.md)。** 支持 Windows x64 下的 LVGL 8.4.0 和 9.5.0 原生预览、C 代码导出和离线编译验证。

- 本机启动 [LVGLStudio.exe](release/LVGLStudio/LVGLStudio.exe)。
- 分享时只发 [LVGLStudio-windows-x64.zip](release/LVGLStudio-windows-x64.zip)。完整解压后双击 `LVGLStudio.exe`，无需另装 SDK。ZIP 不含个人影集素材。
- 在仓库根目录执行 `pwsh -NoProfile -File native/tools/package-windows.ps1` 重新打包。正式版发布在 `release/`，开发依赖保存在 `runtime/`，编译缓存和临时测试输出放在 `build/`。详见[构建与验证](native/README.md#从源码构建)。

## 旧版 LVGLGui 历史参考

以下章节仅适用于旧版 Python 和 WebView2 编辑器。旧版源码保留供查阅。部分旧版功能尚未迁移，详见 [Qt 版当前边界](native/README.md#当前边界)。

产品范围与优先级见[项目大纲与实施路线](docs/project_outline.md)。Windows 主线的改造顺序、验收和回退条件见 [Windows 编辑器重构实施方案](docs/windows_refactor.md)。

## 新设备上手

### 选择启动方式

旧版分发包为 `LVGLGui-windows-x64.zip`。完整解压后，双击 `LVGLGui.exe` 即可使用旧版编辑器和原生模拟器。保留 EXE 旁的 `_internal/` 和 `runtime/`，目标电脑需要 Windows x64、.NET Framework 4.6.2+ 和 Microsoft Edge WebView2 Runtime。

| 使用场景 | 操作 | 包含的能力 |
|---|---|---|
| 使用完整一体版（默认） | 启动后打开示例或工程，需要本机编译运行时点击「原生验证」 | 两版 WASM、中文字体、代码生成器和 Windows 原生模拟器工具链 |
| 已使用分开发行的基础版，需补装原生模拟器工具链 | 在「更多 → 安装 Native SDK 离线包」中选择配套的 `LVGLGui-native-sdk-windows-x64.zip`，将同名 `.sha256` 文件与 ZIP 放在一起 | 基础版可直接编辑、预览和导出 C，安装配套 SDK 后可做原生验证 |
| 从源码开发编辑器 | 在项目根目录执行 `.\bootstrap_runtime.ps1 -EditorOnly` 后运行 `python ui_editor.py` | 使用随仓库提供的两版 WASM，跳过原生工具链和 emsdk |

工程中的「设备 SDK」指目标 LVGL 版本。Native SDK 用于 Windows 原生验证，目标板固件仍需使用板卡自己的交叉编译器。

在属性面板打开「连接数据」，选中属性后切到「模拟数据」，即可选内置预设或填写多组值、设置轮播间隔。列表、表格和图表选「展示内容」。LVGL 8.4 和组件定义使用「连接数据 · 仅模拟」。先在向导中预览，确认后点击「原生验证」。[分组示例与使用说明](docs/data_binding_scenarios.md#原生模拟器数据轮播)

未配置的空列表、空白或使用初始示例数据的表格、图表、进度条、圆弧、仪表、刻度和指示灯，默认每 3 秒轮播「平稳运行」「高负载」「异常告警」。自动示例会跳过已有子项、绑定、外部控制或事件驱动的控件。取消勾选「设计工具 → 原生模拟器数据轮播」并重新启动原生验证即可对照原值。手动设置随工程保存，轮播仅用于原生模拟器，正式导出不包含模拟数据。

旧版 Python 打包流程仅供[历史参考](docs/packaging.md)。

### 第一次从示例生成 C

1. 在欢迎页点击「打开示例，开始引导」。已关闭欢迎页时，可在「更多 → 欢迎页与新手引导」重新打开，也可按 Ctrl+K 搜索「新手引导」。
2. 在 `basic` 页拖动选中的「保存参数」按钮，或按方向键移动。它是自由布局控件。若未移动，确认已退出交互预览、按钮未锁定，拖动距离超过一格网格。
3. 点引导中的「保存工程」，选一个可写目录保存 JSON。内置示例保留原样。
4. 点「导出 C」，选择输出目录并确认生成。打开 `pages/ui_page_basic.c` 和 `ui_manifest.json` 查看结果。结束引导会保留当前修改。

### 从源码启动

首次准备环境需要 Python 3.10+、Git 和网络。Windows 桌面宿主还需要 WebView2 Runtime 及 .NET Framework。

```powershell
git clone https://gitee.com/yydmm/lvgl-development-tool.git
cd lvgl-development-tool
.\bootstrap_runtime.ps1 -EditorOnly
python ui_editor.py
```

| 步骤 | 说明 |
|------|------|
| `-EditorOnly` | 安装 Python 依赖和字体工具，检查随仓库提供的两版 WASM |
| `bootstrap_runtime.ps1` | 准备 `runtime/`（LVGL、CMake、Ninja、LLVM-MinGW、字体工具、SDL2）、按锁文件安装 emsdk，并构建/校验 `preview_wasm/dist/` |
| `-SkipBuild` | 准备工具链、不编译 WASM；默认仍安装 emsdk |
| `-SkipEmsdk` | 必须与 `-SkipBuild` 联用；校验仓库内的 `preview_wasm/dist/` 后跳过 emsdk 安装 |
| `-ForceEmsdk` | 强制重装 emsdk |

源码版需要原生模拟器但沿用已有 WASM 时，运行 `.\bootstrap_runtime.ps1 -SkipBuild -SkipEmsdk`。仅开发编辑器可继续使用 `-EditorOnly`。

启动后若提示内核不可用，用工具栏「修复 WebView2」。

## 产品架构

```text
真实视觉：LVGL 8.4.0 与 9.5.0 各自的 WASM 帧缓冲和同版原生验证
编辑交互：SVG/DOM Overlay（选中框、手柄、辅助线、吸附）
即时反馈：Web 本地 Fast Path（手柄缩放/热属性不经 Python 往返）
数据真值：Python ProjectDocument + Typed IR
最终交付：Generator v2 默认 C 代码；V3 为 opt-in
```

- **编辑与运行**　按工程选择 8.4.0 或 9.5.0 的离线 WASM 内核。切换工程会清空旧输入，核对内核版本和色深，再等待首帧。设计态由画布覆盖层接管输入，运行态由 LVGL 输入设备处理。
- **颜色与透明图片**　两版 WASM 和本机模拟器均用 16 位 RGB565 绘制。颜色会按红、绿、蓝各 5、6、5 位取值。比如工程里的 `#2468AE` 在纯色色块中心读回为 `#2169AD`，工程保存值保持不变。9.5 的 `auto` 模式按图片实际透明度选择 RGB565 或 RGB565A8。指定 RGB565 会丢弃透明度。旧工程没有设置图片格式时仍使用 ARGB8888 图片。
- **上板核对**　导出的 C 仍可用于 16 位和 32 位固件。画布以 16 位为参考。屏幕色序、字节交换、面板校准和板级绘制选项都可能影响实机。特殊图片格式 A8、L8、I4 的预览仍按原图解码。详见[真实渲染对照方法](docs/testing.md#画布与独立固件对照)。
- **近似预览**　等待首帧或内核加载失败时会显示近似布局。加载失败可重试，也可使用同版本原生模拟器核对。
- **Native 模拟器**：仅「验证 LVGL / 运行模拟器」时启动，编辑路径**不会**触发 CMake / Native 编译。

### 资源分析与固件同步

点击状态栏的 **资源分析**，按 Flash 或 RAM 排序，查看上次成功同步后的变化。可切换 16/32 位色深，定位图片、字库和页面，合并试算图片缩小、动图静态化、字体调整和移除组件装饰控件。确认后一次应用，Ctrl+Z 一次撤销。[资源估算口径与操作说明](docs/resource_workbench.md)

桌面版保存工程后，从 **更多 → 同步 LVGL 到固件** 选择独立的 UI 目录。先生成并预览差异，再确认备份和同步。编辑器提供相对路径的 C 文件变更清单，并支持回滚最近一次同步。[固件同步与回滚](docs/firmware_delivery.md#桌面同步与回滚)

### 日常改稿和手动接入

1. 选中控件后用方向键或拖动调整位置。父子同时选中只移动一次，锁定项及受布局控制的控件会跳过。辅助改稿先显示目标、属性与新旧值，确认后可以一次撤销。详见[画布移动与改稿](docs/editor_movement_and_drafts.md)。
2. 在当前工程的生成窗口确认目标板、输出目录和预检选项。工程间独立保存。预检结果会说明采用的 SDK 和配置来源，语法检查通过后仍须在固件工程里编译、链接和验证。
3. 例如将 LVGL v2–v4 工程生成到 `build/panel`，打开旁边的 `build/panel-delivery/更新清单.md`。把 `firmware/` 下的内容完整复制到固件 UI 目录，保留相对路径。首次按需补齐 `user_template/` 和 `board/`，后续保留自己的业务代码与板级定制。
4. 更新清单对比上一次成功生成的复制包。跳过中间版本时，按本版完整清单核对需要移出构建的旧源码。普通生成只更新导出目录与复制包。详见[固件目录与更新清单](docs/firmware_delivery.md)。

### 源码职责与依赖

```text
domain/                  DSL、数据契约、布局及生成版本规则
application/             编辑服务、文档生命周期、Canvas 场景与会话
infrastructure/          文件资源、LVGL 转换与 Native 模拟器
desktop/                 WebView2 宿主、HTTP 桥接与打包入口
codegen/                 IR、lower、C 输出与版本适配
canvas_web/              Web 界面、EditSession、CommandClient、传输桥接
preview_wasm/            LVGL 预览内核、运行时与发布物
scripts/                 测试、自动化、基准、运行时准备与发布检查
tests/python/            Python 单元、集成与端到端测试
tests/js/                前端行为测试；tests/golden/ 保存黄金基线
```

生成器和布局模块直接依赖 `domain`，不再通过 CLI 模块获取基础规则。
`ui_productivity.py` 保留已有公共函数的兼容导出及命令行入口；旧脚本的导入方式继续可用。
宿主通过公开接口连接编辑服务，场景会话通过明确回调读写运行态；见 [编辑会话与宿主边界](docs/editor_sessions.md)。
前端 `EditSession` 统一选择、切页、撤销和作用域切换前的编辑提交，`CommandClient` 管理请求关联与超时，传输桥接不依赖界面对象。

## 编辑体验（性能快路径）

- 八方向缩放：仅从选中框手柄调整自由布局控件；`requestAnimationFrame` 合并即时绘制，松手才提交一次 DSL。拖动画布只平移视图，不改控件坐标。
- 选中 / 悬停 / 辅助线：只更新 Overlay，不重建 PreviewProgram。
- 热属性（颜色、文字、圆角等）：本地乐观更新到 LVGL，安静期后再写文档。
- 设计态点击控件主体只选中，不拖动位置。自由布局控件通过检查器或键盘微调位置；Flex / Grid 子项的位置由父容器计算，检查器隐藏 X/Y。
- 双击组件实例进入定义编辑。画布工具栏显示修改会影响的页面数和实例数，点击可查看每个引用位置。嵌套实例显示完整路径，选择某一行可回到对应页面并选中外层实例。按 Esc 退出定义。只移动页面上的实例不会修改公共定义。
- 通信：WebView2 原生 WebMessage；浏览器调试可用 HTTP 长轮询。

## 日常使用

```powershell
python ui_editor.py
# 兼容入口
python ui_productivity_gui.py
```

## 发布候选启动与真实 WebView2 验收

- `python ui_editor.py` 是正式桌面模式：只能由 `CanvasWebViewHost.exe` SDK 宿主启动，以保证关闭窗口时能执行“保存 / 放弃 / 取消”保护。宿主缺失或编译失败会拒绝启动；请使用工具栏的“修复 WebView2”后重试。
- `python ui_editor.py --browser-debug` 是显式 HTTP 浏览器调试模式。它可导入 JSON、编辑和下载 JSON，但禁用直接本地保存、另存为和写入生成目录；状态栏会持续显示“浏览器调试模式”。它不应用于正式编辑。
- 源码版完整性能验收：`python -m scripts.automation.webview2_automation --out artifacts/webview2 --rounds 30 --stress-cycles 1000 --timeout 1800 --absolute`。冻结版用同一命令追加 `--exe <LVGLGui.exe>`，并另选输出目录。报告保留样本、最终 WASM 帧版本和截图。
- 通用 Windows CI 执行单轮功能烟测，不做单样本性能判定。带 `webview2-perf` 标签且设置 `ENABLE_WEBVIEW2_PERF=true` 的专用 Runner 执行绝对性能验收；同机对照和便携包放行步骤见[测试说明](docs/testing.md)与[打包说明](docs/packaging.md)。

常用能力：

- 顶栏左侧显示工程名称，圆点表示未保存。「更多」中可切换界面语言与侧栏；底栏可查看工程 SDK、设计尺寸和预览状态。
- **打开 / 保存 / 另存为**（桌面端原生对话框；`Ctrl+S` / `Ctrl+Shift+S`）；Python 原子写盘，成功后才更新路径与未保存状态
- 浏览器调试仍可下载 JSON，状态显示「已导出」，**不视为已确认写盘**
- 异常退出草稿：`%LOCALAPPDATA%/LVGLGui/recovery/`；启动时可恢复或删除
- 新建 / 打开 / 加载示例 / 关窗前统一「保存 / 放弃 / 取消」
- 打开 / 保存 DSL、加载示例、校验、生成文件；WebView2 入口默认输出到上次目录或 `build/generated`，避免在浏览器回调线程弹出阻塞式目录对话框（旧版桌面入口仍可选择目录）
- 页面管理、控件放置、多选、框选、网格吸附、八方向缩放
- **控件树**：可折叠、按 ID/类型/文字搜索、Ctrl/Shift 多选、可见/锁定快捷操作
- **Flex/Grid 面板**：在父容器设置排列方式和轨道，在 Grid 子项设置行列和跨度。
- 属性面板只显示当前控件、选区和 SDK 可用的编辑项；多选只编辑共同属性，交互预览时可直接返回编辑。
- 在「属性 → 外观」点颜色值旁的色块，可选常用色、自定义颜色或恢复主题默认；也可以直接输入 `#RRGGBB`。多选时点「应用颜色」才会统一改色。
- 色盘的「本工程用色」自动汇总所有页面和组件样式里的颜色，含按钮按下色等状态色；相同色值只列一次。本次打开工程后确认过的颜色排在前面，超过一行可点「全部」展开。
- **设计校对**（画布工具栏或在 `Ctrl+K` 功能搜索中输入「设计校对」打开）：按页叠加 1× PNG，开关和透明度不影响控件命中或导出。展开「查看像素与差异」可取色、量两点间距、定位控件。LVGL 9 可直接对比已就绪的 WASM 帧；两个 SDK 都可用同尺寸的原生截图对比。参考图和「记住当前工程作原稿」只在本次打开工程期间保留。
- **局部改稿与外观复用**：在设计校对中选择原稿和新稿的工程 JSON，或从同类型控件取用样式。核对每项的当前值和新值；原稿之后手动改过的冲突项默认不勾选。确认后一次应用、一次撤销。公共组件定义的改动作用于所有实例，普通外观复制只作用于选区。
- **问题面板**：错误/警告/信息筛选；点击定位页面、控件与属性；生成前预检有错误则阻止生成
- 页面可达性：从 `initial_page` 静态遍历跳转（含组件内 navigate）；不可达页为警告
- 运行模式测试 `navigate` / `back` 等事件
- `Ctrl+Z` 撤销；`Ctrl+Y` / `Ctrl+Shift+Z` 重做；输入框内保留文本自身的撤销重做，`Delete` 删除所选控件
- **功能搜索**在顶部工具栏，也可按 `Ctrl+K`。输入「自动排列」「按钮按下变色」「显示传感器数值」或命令名，上下键选结果、回车打开对应属性或向导。结果说明当前选区与设备 SDK 的限制；「添加控件」也可按用途查找，如搜「电量」添加进度条。
- `Ctrl+Shift+A` 添加控件；`Ctrl+O` 打开工程；`Ctrl+N` 新建；`Ctrl+Shift+G` 生成源文件
- `F5` 进入**交互预览**，`Shift+F5` 返回编辑；切换前等待属性提交及 DSL 校验，无效输入会定位到对应字段。输入法组字期间不触发快捷操作
- **原生验证**编译并打开独立 LVGL 模拟器；状态栏显示准备、编译、成功或失败，构建中可取消
- 左侧页面区支持折叠与拖动分隔条调整高度；聚焦分隔条后用上下键微调、Shift 加速、Home/End 调整到边界。折叠后仍可切换当前页，布局设置跨启动保存

### 工程图片与搬迁

工程文件 `project.json` 旁的 `images/` 是该工程的图片目录。例如，`asset: "仪表/logo.png"` 引用 `images/仪表/logo.png`。页面、组件、WASM 预览、CLI 生成和原生验证使用同一查找规则：先找工程图，再找随包清单中的内置图，不搜索启动目录。切换工程后，旧工程的预览图片 URL 失效。

- 未命名工程导入的原图暂存在该会话的恢复目录，首次保存时随 JSON 发布。导入文件名会规范为安全名；不会更改图片内容。
- **另存为**复制页面和组件实际引用的原图，保留相对子目录，不复制无关素材。目标已有相同字节可复用；不同字节则停止，不覆盖目标图，也不切换原工程路径。把新 JSON 和旁边的 `images/` 一起交给同事即可。
- 旧项目只在共享目录有图时，桌面「问题」面板列出来源；确认迁入才复制。CLI 可先运行 `python ui_productivity.py migrate-assets project.json` 查看来源，核对后追加 `--apply`。取消不写盘。Qt 工程继续在自己的 QRC 中将交付的 `dependencies/images/` 映射到 `:/images/`。
- PNG、GIF 原文件与转换后的 LVGL C 资源分开；宽 GIF 的预览转换不会覆盖原图。中文预览只需字体和字体转换工具，不依赖原生 C 编译器。

## CLI

```powershell
python ui_productivity.py generate examples/dashboard.json -o build
python ui_productivity.py tune examples/dashboard.json --set save_button.width=180 -o build
python ui_productivity.py sync build/dashboard.cpp -o build/dashboard.synced.json
python ui_productivity.py verify build/dashboard.cpp
python ui_productivity.py doctor
```

- 在「适配与组件 → 设备 SDK」选择 **8.4.0** 或 **9.5.0**，点击「应用目标」后随工程保存。工程的 `lvgl_release` 是设备 SDK，不是 `generator_api_version`。首次原生验证会查找 `runtime/lvgl-<版本>/`，缺少对应源码时再下载。
- 点击「生成」可先检查当前设计或未应用的 DSL 草稿与设备 SDK 是否兼容，再选择输出目录。错误会阻止继续，并标明相关页面和控件；仅有提醒时仍可生成。默认沿用工程版本，改选 SDK 只影响本次导出。
- 接入板级工程时，查看导出包 `ui_manifest.json`：`lvgl_release` 是目标 SDK，`design_screen` 是设计稿尺寸，`target_screen` 是生成坐标对应的设备尺寸（像素）。在板端 `lv_conf.h` 中启用 `required_lvgl_config` 列出的宏。8.4.0 和 9.5.0 的设备导出均默认保留 GIF 播放，需要 `LV_USE_GIF=1`。若 V8 设备希望节省解码内存，可在工程 JSON 顶层设置 `"lvgl8_gif_mode": "first_frame"`，重新生成后使用静态首帧，无需 GIF 解码器；该设置不影响 V9。
- 8.4.0 使用 Generator API v2 和 SDL2 原生验证。图片支持 `center`、`contain`、`cover`；不支持 V9 的 `scale` 控件、非等比 `stretch`、组件内部事件和需要生成器 v3/v4 的数据契约。
- `generator_api_version=3` 为 opt-in，额外产出 `ui_warnings.json` / `ui_budget_report.json` / `ui_source_map.json`。
- 生成版本由统一策略解析：显式 Python 调用参数优先于工程中的 `generator_api_version`，再使用默认版本；支持数字 `1`–`4` 及 `"v3"` 形式。数据契约要求至少 v3，契约 v2 要求至少 v4，且不会降低显式选择的较高版本。GUI、CLI 和诊断使用同一策略；v4 复用 v3 控件能力。
- `generate` / `tune` 与 GUI 共用诊断规则；存在错误时非零退出。
- `tune` 在副本上修改、诊断和生成，发布成功才写回输入 JSON；`generate` 不写输入。生成中发现工程或目标文件已变会报冲突。不要删除输出目录中的 `.agent-gui/export-ownership.json`：它记录可安全更新或清理的生成文件，不属于设备构建输入。
- 若 Windows 文件占用阻止回滚，保留报错指出的恢复记录和临时备份。解除文件占用后，用同一 Windows 用户重新打开工程或向同一目录发布；不要删日志后强行覆盖。详见[发布与恢复](docs/editor_sessions.md#project-publication)。
- 示例：`examples/lvgl_control_gallery.json`、`examples/lvgl_dashboard.json`、`examples/multi_page.json`。

多页面 DSL 使用 `pages` + `initial_page`；按钮事件示例：

```json
"events": { "clicked": { "action": "navigate", "page": "input" } }
```

布局支持 Absolute / Flex / Grid，尺寸可用像素、`"50%"`、`"content"` / `"auto"`。

## 代码生成（v2 默认）

- 入口：`ui_generated.h`、`ui_hooks.h`、`user/ui_user_hooks.c`（首次创建，再生不覆盖）
- 页面：`pages/ui_page_<name>.{h,c}`
- 组件：`components/ui_component_<name>.*`
- 路由：`ui_router_create` / `navigate` / `back` / `replace`
- 交付目录按 `pages/`、`components/`、`router/`、`dependencies/` 划分；不含预览后端或 SDL

```c
#include "ui_generated.h"
#include "ui_user_hooks.h"

ui_project_hooks_t hooks;
memset(&hooks, 0, sizeof(hooks));
ui_user_hooks_configure(&hooks);
ui_router_t *router = ui_router_create(lv_screen_active(), &hooks, NULL);
ui_router_navigate(router, UI_PAGE_ID_SETTINGS);
```

### 固件内存与升级

更新生成器后，请将同一次导出的头文件和源文件一起同步，并完整重编译 UI 及引用它的固件模块。页面快照和路由结构的布局会随工程变化。请用字段名访问页面状态，避免依赖旧的字段偏移或直接持久化结构体。

- LVGL 8.4 和 9.5 的 v2 路由仍保留 16 条历史记录。页数不超过 256 时，每条只用 1 字节。使用自备内存时，通过 `ui_router_storage_size()` 和 `ui_router_storage_alignment()` 获取大小和对齐要求。切页快照按需分配，需另计堆内存。
- v2 至 v4 的下拉框选项和复选框初始文案优先引用静态字符串。启用 `LV_USE_ARABIC_PERSIAN_CHARS` 时仍由 LVGL 复制并整形。动态更新接口仍复制传入的文本。
- LVGL 9.5 的 v3/v4 工程没有数据点和命令时，生成的 `ui_data_bindings.h` 定义 `UI_DATA_NO_RUNTIME_STORAGE`，省去内部缓存和队列数组。公开函数仍可调用。直接读取内部数组的诊断代码应使用 `#ifndef UI_DATA_NO_RUNTIME_STORAGE` 保护相关访问。

## LVGL 验证（手动）

点「验证 LVGL / 运行模拟器」后走预检 → 构建 → SDL2 运行。依赖 `bootstrap_runtime.ps1` / `python -m scripts.runtime.prepare_runtime` 准备的内置工具链。验证窗口与即时画布分离，失败不覆盖主预览。

## 预览一致性与 CI

日常开发可先运行快速测试，无需准备完整 Native/WASM 工具链：

```powershell
python -m pip install -r requirements.txt
python scripts/check_dist.py
python scripts/run_tests.py --suite fast
# 完成 bootstrap 后运行工具链集成测试
python scripts/run_tests.py --suite integration
```

CI 在任何重建前检查已提交发布物，再运行快速、集成与端到端验证。
Python 依赖由 `requirements.txt` 固定，bootstrap 与 CI 共用；分组规则及完整命令见 [测试与发布验证](docs/testing.md)。

```powershell
python preview_wasm/verify_fixture_pack.py          # 双版本布局、中文、焦点与 GIF 采样
python scripts/verify_generated_preview.py          # 两版复制包独立编译、交互、WASM 截图对照
python preview_wasm/verify_fixture_pack.py --wasm-only
$env:RUN_SSIM_FIXTURES=1; python -m unittest tests.python.test_ssim_fixture_pack
```

- 快路径 / 专业编辑：`python -m unittest tests.python.test_preview_fast_path tests.python.test_professional_edit`
- 编辑器操作验收：`python scripts/verify_editor_workflow.py`（真实 WebView2；覆盖命令面板、快捷键、页面区和预览提交保护，报告与截图位于 `artifacts/editor_workflow/`）
- 给上条命令追加 `--publication`，会用独立工程实际保存 JSON、生成 C，并核对可见编辑和手写 hook 的磁盘字节。
- 工程图片验收：`python scripts/verify_project_resources.py` 在同一窗口切换两份同名不同图的工程，核对真实像素、组件 GIF 帧、导出原图、旧 URL 失效和迁入确认；可追加 `--exe` 验证便携版。
- 原生验证完整操作：`python scripts/verify_editor_workflow.py --native-validation`；测试便携版可追加 `--exe build/windows/dist/LVGLGui/LVGLGui.exe`。
- 保存恢复 / 能力诊断 / 控件树布局：`python -m unittest tests.python.test_document_lifecycle tests.python.test_capability_diagnostics tests.python.test_widget_tree_layout`
- dist 白名单：`python -m unittest tests.python.test_dist_whitelist`
- 规模基线：`python -m scripts.benchmarks.bench_editor_scale`（写入已忽略的 `artifacts/perf/editor_scale_report.json`）
- 交互基线：`python -m scripts.benchmarks.bench_editor_interactions`（4×500 fixture，属性编辑/撤销重做/切页，写入 `artifacts/perf/editor_interaction_report.json`）
- GitHub Actions：`.github/workflows/release-gate.yml`（Windows）已提交 dist 检查 → 快速测试 → bootstrap → 集成/端到端测试 → WebView2 与基础 SSIM

编辑器桥接协议使用 v2 revision/base_revision 与增量 `ui_delta`；普通属性编辑不会同步生成完整 C 代码，控件树和画布交互使用增量索引/虚拟行。规模基准同时覆盖 4 页共 2000 控件（活动页 500 控件）。WebView2 端可通过 `window.CanvasApp.getPerformanceSnapshot()` 查看覆盖层、WASM 和预览编译 P50/P95。

发布候选说明见 [RELEASE_NOTES.md](RELEASE_NOTES.md)。

### 本轮已知限制

- 正式桌面编辑器不再回退到 Edge `--app`；该路径仅由显式 `--browser-debug` 保留，并受本地写盘限制。
- 控件树虚拟滚动覆盖固定行高与搜索和选中操作。资源分析提供 UI 开销估算，设备剩余空间需要结合固件链接结果和运行时数据核对。

## 仓库说明

| 路径 | 是否进 Git | 说明 |
|------|------------|------|
| `ui_editor.py` / `ui_productivity.py` / `desktop/` | 是 | 编辑器入口、命令行工具与 Windows 桌面宿主 |
| `domain/` / `application/` / `infrastructure/` | 是 | 共享领域规则、应用会话与外部资源适配 |
| `frontend/` / `canvas_web/` | 是 | TypeScript 源码与构建配置、编辑器加载的 HTML、CSS 和 JS |
| `codegen/` | 是 | C 代码生成器（v2、v3、v4） |
| `preview_wasm/` | 是（含 `dist/`） | 预览内核源码和编辑器离线加载的两版 WASM |
| `examples/` / `fonts/` / `images/` | 内置资源 | 示例工程、字体与图片 |
| `docs/` / `tests/` / `scripts/` | 是 | 项目文档、回归测试与基线、验证和打包脚本 |
| `runtime/` | 否 | 本机使用的 LVGL SDK、字体工具、WebView2 宿主和原生工具链 |
| `build/windows/` / `artifacts/` | 否 | 便携包与验收记录，按需生成。重复打包可[复用输出目录](docs/packaging.md) |
| `.ui_dependencies/` / `.ui_preview_cache/` | 否 | 依赖与预览缓存 |
| `%LOCALAPPDATA%/LVGLGui/recovery/` | 否 | 崩溃恢复草稿（不在仓库根目录） |

本地生成的 `build*/`、`verify_out/`、`artifacts/`、`__pycache__/`、日志等已由 `.gitignore` 排除，勿提交。源码启动直接加载 `canvas_web/`。修改 TypeScript 前可用 `npm ci --prefix frontend` 恢复开发依赖，构建与校验步骤见[测试说明](docs/testing.md)。

远程示例：

```powershell
git remote add origin https://gitee.com/yydmm/lvgl-development-tool.git
git push -u origin main
```

## 数据契约与设备接入

常规设备接入不需要在 UI 中配置数据点。选中控件，在 Inspector 的“外部控制”中直接勾选需要开放的属性；未勾选的属性不会生成 API。工程配置只接受显式属性列表：

```json
"external_control": {"properties": ["value", "visible"]}
```

应用层优先使用不依赖活动页面对象的 `ui_controls.h`：

```c
ui_control_main_level_set_value(router, 42);
ui_control_main_alarm_set_visible(router, true);
```

当目标页面未打开时，Setter 返回 `UI_CONTROL_DEFERRED` 并缓存值，进入页面后自动应用。设备协议和数据点名称不得写入页面或生成的 UI 控制层。

### 核对生成接口

- 导出后从 `ui_manifest.json` 的 `bindings` 查找页面、属性和绑定键对应的 C 枚举。下拉框和滚轮的 `options` 使用 `text` 枚举。以 v2 的 `main` 页为例，绑定键 `none` 对应 `UI_PAGE_MAIN_TEXT_NONE_`，`UI_PAGE_MAIN_TEXT_NONE` 仍表示未绑定。
- v2 至 v4 的选项更新会跳过相同内容。列表变化后，只要原索引仍然有效就会保留它。若重新排列选项，请在更新列表后按新顺序设置选中项。
- 控件 ID 与 C 或 C++17 关键字重名时，生成器为字段添加 `_widget` 后缀。页面名、回调名和组件属性名会直接写入接口，遇到关键字需按编辑器提示改名。检查实际字段名时以导出的头文件为准。
- v3 和 v4 工程若使用数据点或命令，请检查 `ui_project_init_with_data()` 的返回值。创建定时器或加载首页失败时，函数会释放本次分配的资源并返回 `false`，排除故障后可以重试。

### 批量更新

同一批设备数据更新多个属性时，使用批量边界统一应用，避免每个 Setter 都立即触碰 LVGL 对象：

```c
ui_controls_begin_update(router);
ui_control_main_level_set_value(router, 42);
ui_control_main_alarm_set_visible(router, true);
ui_control_result_t result = ui_controls_end_update(router);
```

批量期间 Setter 返回 `UI_CONTROL_QUEUED`。外层 `end_update` 只应用本批写到活动页的属性；同一属性多次写入保留最后的值，不重放未更新的缓存。进入页面时仍应用该页的外部控制缓存。`UI_CONTROL_DEFERRED` 表示批次含有写入时未打开的目标页，值已缓存。日志可使用 `ui_control_result_name(result)` 输出稳定的英文状态名。公开头文件带有 C++ 链接保护。

这些接口只使用页面、控件和属性名称；生成的页面/组件模块不保存数据点 ID，也不依赖串口、网络、Mock、WebView2 或具体业务模型。设备数据层负责把自己的数据转换后调用 setter，因此以后更换协议或重命名数据点无需重新设计页面。组件定义内部勾选后同样生成 `ui_component_<组件>_<控件>_set_<属性>()`。

### 数据点与命令

底部抽屉的数据中心及数据契约用于需要订阅、双向确认、超时和状态仲裁的高级场景，并继续兼容已有工程。其数据点由整个工程统一管理，重命名会同步引用；仍被组件使用的数据点不能删除。

```json
{
  "data_contract": {
    "version": 1,
    "points": [
      {"id": "sensor.temperature", "type": "string", "access": "read", "update": "push", "default": "21 C", "unit": "C"},
      {"id": "device.enabled", "type": "boolean", "access": "read_write", "default": true}
    ]
  },
  "binding": {
    "text": {"point": "sensor.temperature", "mode": "read"},
    "checked": {"point": "device.enabled", "mode": "two_way"}
  }
}
```

- 支持 `number`、`boolean`、`string`；绑定方向为 `read`（设备→控件）、`write`（控件→设备）或 `two_way`。
- 数据契约会校验类型、读写权限、多个写入控件冲突和不支持写回的控件；问题面板会定位到对应组件属性。
- 含声明数据点或对象式绑定的 LVGL 9 工程会自动使用 Generator API v3，避免旧生成器静默丢失设备接口；既有字符串式绑定仍可在同一工程中保留，并会以 `legacy` 数据点标记，方便逐项迁移。
- 生成目录包含 `data/ui_data_port.h`、`data/ui_data_bindings.c`、可保留修改的 `user/ui_device_data_port.c`、测试专用 `test_support/ui_mock_data_port.*` 与 `ui_data_test_vectors.json`。生产 CMake 只依赖 `lvgl`，不链接 WebView2、WASM、SDL 或 PC 模拟器。
- `preview/preview_program.json` 仅供编辑器诊断/预览使用；清单明确标记为非交付运行时依赖。设备侧将 `ui_device_data_port_init()` 填入实际总线、网络或应用模型回调，再通过 `ui_project_init_with_data()` 或 `ui_project_set_data_port()` 接入。
- 刷新策略有明确运行时语义：`push` 由端口订阅推送并缓存，端口注册后应主动发送当前快照；`on_page_show` 在进入页面时读取，`poll` 按数据点的 `interval_ms` 由生成的数据定时器读取，`manual` 则按需调用 `ui_data_bindings_refresh_point()`。含数据点或命令的工程在 `ui_project_init_with_data()` 中创建一个 LVGL 数据定时器，每 `UI_DATA_POLL_PERIOD_MS`（默认 10 ms，可在编译选项中重定义）调用一次 `ui_data_bindings_process_pending()`：取出端口回调排队的数据和确认、轮询到期的 `poll` 数据点并处理写入/命令超时；没有数据点和命令的工程不创建该定时器。端口的所有回调（变化推送、采样、写入确认和命令确认）都必须在 LVGL/UI 线程执行：生成的运行时不加锁，不能从其他线程或中断直接调用；来自 ISR、网络或工作线程的数据应先投递回应用的 UI 任务。`session` 订阅的数据点在切换页面时保持订阅（新页面直接显示缓存值，适配层无需重发快照），`active_page` 数据点随所在页面订阅和取消订阅；适配层若只提供整端口订阅（`subscribe_sample` 或 v1/v2 的 `subscribe`），进入含 `active_page` 数据点的页面时会重新订阅整端口以取得快照。订阅调用全部失败（例如链路尚未建立）时不会记为已订阅，下次切换页面时重试，也可调用 `ui_project_set_data_port()` 立即重新订阅。文本数据的指针需由设备适配层保持有效，直到该数据点的下一次更新或端口卸载。

### 运行态仲裁与 v2 端口

- 设计态（DSL）、页面态、会话态和数据态相互隔离：保存、撤销和生成只处理 DSL；数据注入、写入确认、断线与 Mock 操作只影响当前运行会话。刷新 WebView2、重建预览和切页都会恢复会话态；关闭工程或进程才创建新会话。
- `external`（设备优先）在设备确认前短暂显示用户输入，确认后采用最新设备值；`ui`（用户覆盖优先）会缓存设备新值，点击“恢复数据控制”后立即显示该缓存；`last_write_wins` 以会话操作序号裁决，迟到确认不会回写较新的值。当前页重置只清页面态，会话/全部重置会释放用户覆盖与导航/焦点，但都会保留最新设备数据。
- `ui_data_port_t` 仍兼容 v1 同步 `write()`：返回 `true` 即表示同步接受。新生成的 v2 端口可实现 `write_async()`，其 `ui_data_write_request_t` 携带 `session_id`、`point_sequence`、`request_id`；设备必须原样回传这些字段到确认回调，并在 LVGL/UI 线程中回调。每个数据点最多一个异步写入在途，后续输入合并为最后一个待发送值。
- 生成端的数据缓存自有字符串与值存储，默认字符串上限为 255 个 UTF-8 字节加终止符；超长值会显式失败，绝不保存 LVGL 或设备回调的临时文本指针。只有 `string` 类型的数据点保留文本缓冲区；排队的文本值共用少量文本槽，同一数据点较新的文本会替换仍在排队的旧文本（两者之间隔着该数据点的断线或写入确认时，旧文本被跳过，新文本排在最后），必要时还会占用写入确认所带确认文本的槽位，因此最新的文本不会因文本槽不足而丢失。
- 数据契约的 `runtime` 可设置 `string_capacity`（默认 256 字节）、`event_queue_capacity`（默认为 32 与数据点数 + 1 中的较大者，足以容纳订阅时的初始快照；设得更小会有警告）和 `command_queue_capacity`（默认 8），也可在数据中心的“运行时容量”中修改。生成的 `UI_DATA_*_CAPACITY` 宏都可在编译选项中为所有源文件统一重定义。
- 设置值、设置选中、切换以及文本框的设置文本动作会把目标控件的新值写入其写入/双向绑定的数据点。时间轴动画不写入设备：动画控件的数值绑定了数据点时，整个时间轴结束后控件重新显示该数据点的当前值，数据始终以设备为准。
- 设备送来的值必须与数据点类型一致，数值不能是 NaN 或无穷大；不合格的值被拒绝并计入 `ui_data_bindings_rejected_values()`，控件保留上一个有效值。
- 命令可声明 `result_type`：`text`（默认，与旧工程一致）、`none`、`number` 或 `boolean`，数据中心的命令列表中也可修改；只有可能返回文本的命令在设备上保留结果文本缓冲区。超长的文本结果在 UTF-8 字符边界截断，与声明不符的结果被舍弃，确认本身总会送达；超时后才到达的确认或上一会话的确认会被忽略，并计入 `ui_data_bindings_late_command_acks()`。
- `test_support/ui_mock_data_port.*` 提供断线、拒绝、延迟确认和手动确认控制，不进入生产 CMake。
- 生成的 `test_support/ui_data_test_vectors.json` 包含 external/UI/last-write-wins、拒绝写入和乱序确认的公共测试向量；可作为设备适配器、模拟器和预览集成的对照输入。

```c
ui_data_port_t port;
ui_device_data_port_init(&port, app_context);
ui_project_init_with_data(&project, lv_screen_active(), NULL, app_context, &port);

/* 之后只需照常调用 lv_timer_handler()：生成的数据定时器每 UI_DATA_POLL_PERIOD_MS 处理一次端口数据和 poll 数据点。 */
```

绑定向导、状态来源解释、`.agscenario.json` 录制/重放和设备侧场景运行器见 [数据绑定与三端场景调试](docs/data_binding_scenarios.md)。

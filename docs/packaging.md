# Windows 便携版打包

默认打包方式为完整一体版（`--bundle full`）。**对外只需发送 `build/windows/LVGLGui-windows-x64.zip`。** 完整解压后双击 `LVGLGui.exe`，保留旁边的 `_internal/` 和 `runtime/`。两版 LVGL 的原生模拟器工具链已随包提供，无需单独安装 Native SDK、Python 或 Node.js。

目标电脑需要 Windows x64、.NET Framework 4.6.2+ 和 Microsoft Edge WebView2 Runtime。应用目录可设为只读，用户数据默认写入 `%LOCALAPPDATA%\LVGLGui`，可通过环境变量 `AGENT_GUI_DATA_DIR` 指定其他可写目录。

## 重复构建

入口是 `desktop/launcher.py`，打包配置是 `desktop/windows-package.json`。构建机需要 Windows x64、64 位 Python 3.11 和 Git。首次打包时，在仓库根目录准备依赖和本机运行时。若已准备好完整的 `runtime/`，可跳过第一行。

```powershell
.\bootstrap_runtime.ps1 -SkipBuild -SkipEmsdk
python -m venv build/package-venv
.\build\package-venv\Scripts\python.exe -m pip install -r requirements-build.txt
```

如果缺少 `CanvasWebViewHost.exe` 或需要更新宿主，先运行下方命令按当前 C# 源码编译。若已有宿主被锁定且拒绝读取，打包脚本会用本机 .NET 编译器和三个已复制的 SDK DLL 在暂存区重编，保留开发目录中的原宿主。

```powershell
.\build\package-venv\Scripts\python.exe -c "from desktop.webview2_embed import ensure_webview2_host; host, status = ensure_webview2_host(); print(*status, sep='\n'); raise SystemExit(host is None)"
```

日常发布前关闭正在使用该目录的便携程序。打包脚本会校验已有的 `preview_wasm/dist/`，无需安装 emsdk。`--plan` 只检查本地输入，无参数命令执行正式打包。

一体版优先使用构建机 `PATH` 中的 `7z` 或 `7zz` 进行标准 ZIP Deflate 压缩。两者都未找到时，脚本使用 Python 的 `zipfile` 模块，以 9 级压缩生成 ZIP。用户可直接用 Windows 资源管理器解压，无需安装 7-Zip。

```powershell
$python = '.\build\package-venv\Scripts\python.exe'
& $python scripts/package_windows.py --plan
if ($LASTEXITCODE) { throw '请检查打包输入' }
& $python scripts/package_windows.py
if ($LASTEXITCODE) { throw '构建未完成，请检查错误信息' }
```

### 正式版输出与保留规则

日常构建省略 `--output`。即使从关联工作树打包，正式版也固定输出到 Git 主工作树的 `build/windows/`。源码、网页、SDK 和 `source_commit` 均来自执行打包的工作树。脚本打印最终的绝对路径。

| 文件或目录 | 用途 |
|---|---|
| `build/windows/dist/LVGLGui/` | 直接运行目录中的 `LVGLGui.exe` |
| `build/windows/LVGLGui-windows-x64.zip` | 完整一体版分发包 |
| `build/windows/LVGLGui-windows-x64.zip.sha256` | ZIP 校验值，启动时无需提供 |
| `build/windows/package-owner.json` | 标记脚本管理的输出目录，留在构建机供下次发布复用 |

**只保留最新一套正式版。** 构建和文件校验成功后，脚本一起替换应用目录、ZIP 和校验文件。默认构建和显式 `--bundle full` 还会核对同一输出目录中的旧独立 SDK ZIP 和校验文件。两者齐全、校验值匹配且包内清单确认是配套 SDK 时才一起清理。无法核实时保留文件并发出警告。其他文件和单独指定的候选包目录不在自动清理范围内。

遇到未认领的输出时，脚本会停止。替换失败时会回退至原包。发布进程异常退出后，`.publish-previous` 中可能保有上次发布，应先检查并恢复再重试。需要隔离验收时可显式指定当前工作树下的 `--output build/windows/<候选目录>`，重复测试复用同一目录。

应用目录的 `package-manifest.json` 中，完整一体版标记为 `"edition": "full"`。`source_commit` 和 `source_dirty` 记录源码提交及是否包含工作区改动。`preview_wasm_sha256_by_release` 记录两版内核哈希，`preview_wasm_sha256` 仍记录 9.5.0 的值。用户说明见 `README.txt`，随附许可证索引见 `licenses/INDEX.txt`。

可在主工作树根目录复核正式包的校验值。

```powershell
$zip = 'build/windows/LVGLGui-windows-x64.zip'
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256 -ErrorAction Stop).Hash
$expected = (Get-Content -LiteralPath ($zip + '.sha256') -Raw -ErrorAction Stop).Split(' ')[0]
if ($hash -ne $expected) { throw "校验和不符 $zip" }
```

## 包含内容

两个版本各有独立的 WASM、加载器、运行时脚本和 `build-info.json`。发布检查要求元数据包含 `color_depth=16` 和 `display_format=RGB565`，并验证实际文件散列。启动时还会向所加载内核读取版本和色深。升级时请完整解压到单独目录，避免混用旧内核和新脚本。

只读网页、示例、字体、WASM 发布物与运行时 JS、C# 宿主源码及项目许可证放在 `_internal/`。打包与编辑器使用同一内置图片清单：`examples/*.json` 中的工程图片引用，加上 `demo.gif` 和 `placeholder.png`。缺少内置素材阻止构建，不携带无关的本地导入图片。

启动编辑器不再把内置图片复制到旧共享目录；工程图片不放在程序安装位置。冻结包的自检分别验证随包原图、工程图片和字体转换。跨工程切换与共享图片确认迁入可用 `python scripts/verify_project_resources.py --exe build/windows/dist/LVGLGui/LVGLGui.exe` 实测。

完整一体版 EXE 旁的 `runtime/` 包含字体转换器及 Node、已编译的 WebView2 宿主和三个 SDK DLL，以及两版 LVGL 源码、CMake、Ninja、LLVM-MinGW 和 SDL2 x64。LLVM-MinGW 随包保留 Windows x64 模拟器所需的编译器、库和 sysroot。其他目标架构需使用板卡自己的交叉编译环境。

两个 SDK（8.4.0、9.5.0）均可离线编译。8.4.0 的上游 CMake 需要 examples 和 demos 源码才能配置；不打包演示用的截图 GIF。9.5.0 不打包 examples 和 demos。两个版本均排除重复的 CMSIS 包及内置字体制作素材，保留编译用的字体源和随附许可证。

仅完整一体版会进一步排除 LVGL 8.4 的部分示例媒体和字体素材、LVGL 9.5 的 Cortex 版 NemaGFX 库，以及桌面模拟器用不到的 LLVM 分析工具、其他平台库和重复 DLL。包内保留 C/C++ 离线编译和 MP4 原生播放所需的头文件、库及随附许可证。`runtime/` 目录布局不变，解压后即可直接使用随包工具链。

分发包还排除 emsdk、下载压缩包、构建中间件、缓存、LVGL 文档及测试、CMake 文档和 GUI／打包／测试工具、LLVM 调试器及其 Python、Clang 的 Linux 运行库、非 x64 sysroot、SDL2 测试和静态库，以及 Node 的 npm/corepack。SDL2 的 x64 导入库和 DLL 保留。裁剪不改本机 `runtime/`。

LVGL 9.5.0 和 8.4.0 工程都可直接点「添加控件 → 基础 → 视频（MP4）」选择本地原片。画布上可拖动和调整播放区域；选中后可在右侧属性中更换视频。点「原生验证」，进入该页即播放原片；有上一页时，片尾自动返回。每页支持一个视频。

工程仍以 `container` 的 `native_mp4` 相对路径引用原片。工程外选入的视频保存在 `videos/` 下，首次保存和另存为都会携带引用的视频；手动移动时请一起移动工程目录。Windows 使用 Media Foundation 解码视频轨，设备端生成的 C 不链接 Windows 解码器。

## 系统前置与验证

WebView2 宿主使用目标电脑上的 Evergreen 浏览器运行时。包内提供宿主和 SDK DLL。

构建脚本核对原生工具路径、主要资源和两套 WASM 的完整性。9.5.0 使用 `_internal/preview_wasm/dist/`，8.4.0 使用其中的 `lvgl8/` 子目录。可直接使用已通过校验的内核。交付前还需用冻结版程序测试启动、示例、中文预览和 C 代码生成，并在未安装 Python 的 Windows 环境验证启动。

对同一份 EXE 先跑自检和 200／2,000 控件功能烟测（各 1 轮、1 次混合操作），再跑保存/导出、资源迁移和 Native 启停工作流。最后在固定机器上单独跑完整性能门槛。验证分发包时，先将 ZIP 解压至空目录，将下方 `$exe` 改为解压后的 EXE 路径。

```powershell
$exe = "build/windows/dist/LVGLGui/LVGLGui.exe"
python scripts/verify_windows_package.py --exe $exe --require-native-sdk --verify-native-compile --timeout 360 --output artifacts/package_verify
python scripts/verify_windows_package.py --exe $exe --require-native-sdk --large-project --output artifacts/package_verify_large
python scripts/verify_editor_workflow.py --exe $exe --publication --output artifacts/package_publication
python scripts/verify_project_resources.py --exe $exe --output artifacts/package_resources
python scripts/verify_editor_workflow.py --exe $exe --native-validation --locked-sdl-cache --output artifacts/package_native
python -m scripts.automation.webview2_automation --exe $exe --out artifacts/package_performance --rounds 30 --stress-cycles 1000 --timeout 1800 --absolute
```

一体版验收时省略 `--native-sdk`，让程序直接使用随包工具链。在 `artifacts/package_verify/verification.json` 的 `self_test.report` 中，核对 `edition` 为 `full`，`checks.native_sdk.detail.root` 指向该 EXE 旁的 `runtime/`，`native_compile_verified` 为 `true`，`native_compiles` 同时列出 8.4.0 和 9.5.0。

`--skip-ui` 只跑自检。完整性能验收使用冻结版程序单独跑 30 轮／1,000 次，性能报告同时记录所测 EXE 的路径和 SHA-256。

各项验证使用隔离的数据目录，报告和截图保存在各自的输出目录。随包 README 说明完整解压、WebView2 前置和数据位置；`licenses/` 还包含 Python、Pillow、PyInstaller、Ninja 和 WebView2 SDK 的许可通知。

应用资源位置与可写数据位置由冻结启动入口和路径适配器处理。`runtime/` 必须随 EXE 保留；字体和网页等只读内容位于 `_internal/`。分发包应保留所有随附许可证。

## 可选分包发行（基础编辑器 + 配套 Native SDK）

需要分别分发基础编辑器和 Native SDK 时，显式选择 `--bundle split`。基础版与一体版的应用 ZIP 同名，下例将分包放在独立目录，避免覆盖正式版。也可使用 `--bundle base` 或 `--bundle sdk` 只构建其中一项。

```powershell
.\build\package-venv\Scripts\python.exe scripts/package_windows.py --bundle split --output build/windows/split
```

下列路径均相对于 `build/windows/split/`，每个 ZIP 附带同名 `.sha256`。

1. **基础编辑器包**（`LVGLGui-windows-x64.zip` + `dist/LVGLGui/`，目标体积 **≤ 100 MiB**）
   - 包含冻结 Python、预编译 C# WebView2 宿主及 SDK DLL、Web 前端（含 R3 模块）、LVGL WASM、全系列生成器、图片/GIF 转换、中文字体及 Node + `lv_font_conv`。
   - `package-manifest.json` 标记 `"edition": "base"` 与 `"expected_sdk_compat_id"`。
   - 在断网、无系统 Python/Node 且应用目录只读的 Windows 机器上即可离线编辑、中文预览、保存、迁出工程和导出 C 代码；启动不下载任何工具链，点「原生验证」时若未安装 SDK 会给出明确提示。
2. **配套 Windows Native SDK**（`LVGLGui-native-sdk-windows-x64.zip`）
   - 包含 LVGL 8.4.0 / 9.5.0 源码、LLVM-MinGW x64、CMake、Ninja、SDL2 x64、`runtime/native-sdk-manifest.json`（含 `sdk_compat_id`、全量文件大小清单与关键二进制/头文件 SHA-256）及 `licenses/SDK-INDEX.txt`。
   - 把 SDK ZIP 和校验文件放在同一目录。在基础版所在目录运行以下命令，按实际位置调整 SDK 路径。安装器写入可写用户目录，保留只读应用目录。

```powershell
.\LVGLGui.exe install-sdk ..\..\LVGLGui-native-sdk-windows-x64.zip
.\LVGLGui.exe sdk-status
```

- 安装器自动校验同目录 `.sha256`、`sdk_compat_id` 兼容标识与文件完整性；版本不匹配或缺文件直接拒绝并保持已有状态不变，绝不混用旧缓存拼出工具链。
- 命令行安装要求有压缩包校验值：把同名 `.sha256` 放在压缩包旁边，或用 `--sha256 <值>` 传入；确实没有时加 `--allow-unverified`（包内文件仍按清单逐一校验）。
- 可在欢迎页、「更多」或 Ctrl+K 功能搜索打开「安装 Native SDK 离线包」。基础版点「原生验证」缺少工具链时也会打开同一安装流程。按欢迎页的新手引导移动示例按钮、保存工程并导出 C 时无需 Native SDK。
- 同一目录同一时间只允许一个安装进程；安装被中途结束时，下一次安装会先恢复原有 SDK 并清理残留的临时目录。

### 分包自检与离线安装验收

基础版的 `--skip-ui` 自检使用包内 Node 和两套真实内核。每版均会核对资源地址与内容，生成中文字库，模拟首次加载失败后重试，读取内核自报版本并检查首帧像素和一次点击。报告中查看 `checks.preview_8.4.0`、`checks.preview_9.5.0` 及 `checks.generators`。安装配套 SDK 后，`--verify-native-compile` 会逐版编译并链接 Windows 模拟器，结果在 `native_compiles`。这项验证不涉及硬件。

回到工作树根目录运行下方的基础版工作流，查看 `preview_kernels` 中 8.4.0 → 9.5.0 → 8.4.0 的记录，验证实际 WebView2 窗口中的跨工程切换。

```powershell
# 1. 仅验证基础包（不装 SDK 时 native_sdk_state=not_installed，基础功能与中文字体全量实测）
$base = "build/windows/split/dist/LVGLGui/LVGLGui.exe"
python scripts/verify_windows_package.py --exe $base --skip-ui --output artifacts/package_verify_base
python scripts/verify_editor_workflow.py --exe $base --output artifacts/package_preview --timeout 180

# 2. 在隔离数据目录离线叠加 Native SDK 并实测原生编译
python scripts/verify_windows_package.py --exe $base --native-sdk build/windows/split/LVGLGui-native-sdk-windows-x64.zip --verify-native-compile --skip-ui --output artifacts/package_verify_sdk
```

### 轻量开发引导与镜像/续传环境变量

- 仅从源码开发编辑器时，执行 `.\bootstrap_runtime.ps1 -EditorOnly` 和 `python ui_editor.py`。此模式准备 Python 依赖与字体工具，校验仓库内两版 WASM，跳过原生工具链和 emsdk。已有 Python 依赖且只需补充字体工具时，可运行 `python -m scripts.runtime.prepare_runtime --profile editor`。
- 工具链下载支持断点续传（HTTP `Range` + `.part`）、SHA-256 校验及镜像环境变量：`AGENT_GUI_GITHUB_MIRROR`、`AGENT_GUI_NODE_MIRROR`、`AGENT_GUI_NPM_REGISTRY`。
- 新下载的 LVGL 8.4.0 和 9.5.0 统一使用官方 GitHub 标签 ZIP，在临时目录校验 SHA-256、解压完成后再移入缓存。WebView2 SDK 按固定 NuGet 包的 SHA-256 验证后才提取 DLL。镜像需原样提供发布包。
- 构建 WASM 时，`bootstrap_runtime.ps1` 按 `preview_wasm/toolchain.lock.json` 中的 `emsdk_revision` 获取指定提交，再安装 `emsdk_version`。手动设置 `EMSDK` 时也要指向该提交的 Git 工作目录。如有本地源码修改，请先另行保存。

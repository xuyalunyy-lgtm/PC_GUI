# Windows 便携版打包

入口是 `desktop/launcher.py`，打包配置是 `desktop/windows-package.json`。产物为带资源目录的 Windows x64 应用，运行者不需要安装 Python。请完整解压后启动 `LVGLGui.exe`；不要只复制 EXE。应用目录不需要可写，用户数据默认写入 `%LOCALAPPDATA%\LVGLGui`，可通过环境变量 `AGENT_GUI_DATA_DIR` 指定其他可写目录。

## 重复构建

在仓库根目录使用 Windows x64 Python 3.11 和 Git（实际打包需要能读取源码提交）：

```powershell
python -m venv build/package-venv
.\build\package-venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\build\package-venv\Scripts\python.exe -c "from desktop.webview2_embed import ensure_webview2_host; host, status = ensure_webview2_host(); print(*status, sep='\n'); raise SystemExit(host is None)"
.\build\package-venv\Scripts\python.exe scripts/package_windows.py --plan
.\build\package-venv\Scripts\python.exe scripts/package_windows.py
```

按 `bootstrap_runtime.ps1 -SkipBuild -SkipEmsdk` 准备本机运行时即可打包。无需安装 emsdk，已有的 `preview_wasm/dist/` 必须通过校验。宿主准备命令会按当前 C# 源码编译 `CanvasWebViewHost.exe`。打包时若现有宿主拒绝读取，脚本会使用本机 .NET 编译器和三个已复制的 SDK DLL 在暂存目录重新编译，保留原宿主。`--plan` 只检查本地输入。打包脚本不下载工具链或 WebView2 依赖。

默认输出在 Git 主工作树的 `build/windows/`，即使从关联工作树打包也使用同一个出口。源码、网页、SDK 和 `source_commit` 均来自执行打包的工作树。脚本打印最终的绝对路径：

- `build/windows/dist/LVGLGui/`：可直接运行的完整目录。
- `build/windows/LVGLGui-windows-x64.zip`：便携分发包。
- `build/windows/LVGLGui-windows-x64.zip.sha256`：压缩包 SHA-256。
- `build/windows/dist/LVGLGui/package-manifest.json` 包括 `source_commit`、`source_dirty`、图片和运行环境文件清单。`preview_wasm_sha256_by_release` 分别记录 8.4.0 和 9.5.0 的内核哈希，`preview_wasm_sha256` 仍记录 9.5.0 的值。`source_dirty: true` 表示包含工作区改动，复现时请保留这些改动。
- `build/windows/dist/LVGLGui/README.txt`：Windows 用户使用说明；`licenses/INDEX.txt` 索引随附许可证。

PyInstaller、中间文件和待发布的包在输出目录内的临时目录构建。构建和文件校验成功后才一起替换应用、ZIP 和校验和；遇到未认领的输出会停止，替换失败则恢复原包。发布前请关闭正在运行的便携程序。若发布进程异常退出，`.publish-previous` 中可能保有上次发布，检查并恢复后再重试。
日常打包无需 `--output`。只有需要隔离验收时才指定当前工作树下的 `--output build/windows/<候选目录>`。

### 复用候选包目录

反复验收同一份候选包时，可固定使用 `build/windows/candidate-a`。需要对比两个构建时，保留第一份，将下方的 `$output` 改为 `build/windows/candidate-b` 再构建第二份。后续复测复用对应目录，避免每轮都留下一份完整包。

首次构建选择未使用过的目录。复用时保留脚本写入的 `package-owner.json`，关闭正在使用该目录的便携程序。确认两版 WASM 和前端已更新后，在工作树根目录运行以下命令。

```powershell
$python = '.\build\package-venv\Scripts\python.exe'
$output = 'build/windows/candidate-a'
& $python scripts/check_dist.py
if ($LASTEXITCODE) { throw '请检查两套 WASM 发布物' }
& $python scripts/package_windows.py --bundle split --output $output --plan
if ($LASTEXITCODE) { throw '请检查打包输入' }
& $python scripts/package_windows.py --bundle split --output $output
if ($LASTEXITCODE) { throw '构建未完成，请保留现场检查' }
Get-ChildItem -LiteralPath $output -Filter '*.zip' -File | ForEach-Object {
    $hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $expected = (Get-Content -LiteralPath ($_.FullName + '.sha256') -Raw).Split(' ')[0]
    if ($hash -ne $expected) { throw "校验和不符 $($_.Name)" }
    [PSCustomObject]@{ Name = $_.Name; Bytes = $_.Length; SHA256 = $hash }
}
```

`--plan` 不写入候选目录。构建环境需要读取 `runtime/` 里的 SDK、SDL2 和字体工具，能写入指定候选目录，并在开发用宿主被锁定时能调用 .NET Framework 编译器。可直接用 `$output/dist/LVGLGui/LVGLGui.exe` 执行下文的包内验证。

## 包含内容

两个版本各有独立的 WASM、加载器、运行时脚本和 `build-info.json`。发布检查要求元数据包含 `color_depth=16` 和 `display_format=RGB565`，并验证实际文件散列。启动时还会向所加载内核读取版本和色深。升级时请完整解压到单独目录，避免混用旧内核和新脚本。

只读网页、示例、字体、WASM 发布物与运行时 JS、C# 宿主源码及项目许可证放在 `_internal/`。打包与编辑器使用同一内置图片清单：`examples/*.json` 中的工程图片引用，加上 `demo.gif` 和 `placeholder.png`。缺少内置素材阻止构建，不携带无关的本地导入图片。

启动编辑器不再把内置图片复制到旧共享目录；工程图片不放在程序安装位置。冻结包的自检分别验证随包原图、工程图片和字体转换。跨工程切换与共享图片确认迁入可用 `python scripts/verify_project_resources.py --exe build/windows/dist/LVGLGui/LVGLGui.exe` 实测。

基础包 EXE 旁的 `runtime/` 包含字体转换器及 Node、已编译的 WebView2 宿主和三个 SDK DLL。配套 Native SDK 提供 LVGL 源码、CMake、Ninja、LLVM-MinGW 和 SDL2 x64。LLVM-MinGW 随包保留 Windows x64 模拟器所需的编译器、库和 sysroot。其他目标架构需使用板卡自己的交叉编译环境。

两个 SDK（8.4.0、9.5.0）均可离线编译。8.4.0 的上游 CMake 需要 examples 和 demos 源码才能配置；不打包演示用的截图 GIF。9.5.0 不打包 examples 和 demos。两个版本均排除重复的 CMSIS 包及内置字体制作素材，保留编译用的字体源和随附许可证。

分发包还排除 emsdk、下载压缩包、构建中间件、缓存、LVGL 文档及测试、CMake 文档和 GUI／打包／测试工具、LLVM 调试器及其 Python、Clang 的 Linux 运行库、非 x64 sysroot、SDL2 测试和静态库，以及 Node 的 npm/corepack。SDL2 的 x64 导入库和 DLL 保留。裁剪不改本机 `runtime/`。

LVGL 9.5.0 和 8.4.0 工程都可直接点「添加控件 → 基础 → 视频（MP4）」选择本地原片。画布上可拖动和调整播放区域；选中后可在右侧属性中更换视频。点「原生验证」，进入该页即播放原片；有上一页时，片尾自动返回。每页支持一个视频。

工程仍以 `container` 的 `native_mp4` 相对路径引用原片。工程外选入的视频保存在 `videos/` 下，首次保存和另存为都会携带引用的视频；手动移动时请一起移动工程目录。Windows 使用 Media Foundation 解码视频轨，设备端生成的 C 不链接 Windows 解码器。

## 系统前置与验证

目标机器仍需 .NET Framework 4.6.2+ 和 Microsoft Edge WebView2 Runtime。包内的 SDK DLL 不是浏览器运行时；当前包使用系统 Evergreen，不复制开发机的已安装浏览器目录。

构建脚本核对原生工具路径、主要资源和两套 WASM 的完整性。9.5.0 使用 `_internal/preview_wasm/dist/`，8.4.0 使用其中的 `lvgl8/` 子目录。打包前应先完成两套内核的构建。交付前还需用冻结版程序测试启动、示例、中文预览和 C 代码生成，并在未安装 Python 的 Windows 环境验证启动。

对解压后的同一份 EXE 先跑自检和 200／2,000 控件功能烟测（各 1 轮、1 次混合操作），再跑保存/导出、资源迁移和 Native 启停工作流。最后在固定机器上单独跑完整性能门槛：

```powershell
$exe = "build/windows/dist/LVGLGui/LVGLGui.exe"  # 使用 --output 时改为该候选包中的 EXE
python scripts/verify_windows_package.py --exe $exe --output artifacts/package_verify
python scripts/verify_windows_package.py --exe $exe --large-project --output artifacts/package_verify_large
python scripts/verify_editor_workflow.py --exe $exe --publication --output artifacts/package_publication
python scripts/verify_project_resources.py --exe $exe --output artifacts/package_resources
python scripts/verify_editor_workflow.py --exe $exe --native-validation --locked-sdl-cache --output artifacts/package_native
python -m scripts.automation.webview2_automation --exe $exe --out artifacts/package_performance --rounds 30 --stress-cycles 1000 --timeout 1800 --absolute
```

两个烟测都不代表 30 轮／1,000 次性能验收；`--skip-ui` 只跑自检。源码版报告不能替代冻结版报告。发布时分别保留结果和失败证据；性能报告同时记录所测 EXE 的路径和 SHA-256。

各项验证使用隔离的数据目录，报告和截图保存在各自的输出目录。随包 README 说明完整解压、WebView2 前置和数据位置；`licenses/` 还包含 Python、Pillow、PyInstaller、Ninja 和 WebView2 SDK 的许可通知。

应用资源位置与可写数据位置由冻结启动入口和路径适配器处理。`runtime/` 必须随 EXE 保留；字体和网页等只读内容位于 `_internal/`。分发包应保留所有随附许可证。

## R5 双产物发行链（基础编辑器 + 配套 Native SDK）

`scripts/package_windows.py` 默认使用 `--bundle split`，从同一条构建链原子产出两份发行物及其校验和：

1. **基础编辑器包**（`build/windows/LVGLGui-windows-x64.zip` + `dist/LVGLGui/`，目标体积 **≤ 100 MiB**）：
   - 包含冻结 Python、预编译 C# WebView2 宿主及 SDK DLL、Web 前端（含 R3 模块）、LVGL WASM、全系列生成器、图片/GIF 转换、中文字体及 Node + `lv_font_conv`。
   - `package-manifest.json` 标记 `"edition": "base"` 与 `"expected_sdk_compat_id"`。
   - 在断网、无系统 Python/Node 且应用目录只读的 Windows 机器上即可离线编辑、中文预览、保存、迁出工程和导出 C 代码；启动不下载任何工具链，点「原生验证」时若未安装 SDK 会给出明确提示。
2. **配套 Windows Native SDK**（`build/windows/LVGLGui-native-sdk-windows-x64.zip`）：
   - 包含 LVGL 8.4.0 / 9.5.0 源码、LLVM-MinGW x64、CMake、Ninja、SDL2 x64、`runtime/native-sdk-manifest.json`（含 `sdk_compat_id`、全量文件大小清单与关键二进制/头文件 SHA-256）及 `licenses/SDK-INDEX.txt`。
   - 离线安装到可写用户目录（不改只读应用目录）：

```powershell
LVGLGui.exe install-sdk LVGLGui-native-sdk-windows-x64.zip
LVGLGui.exe sdk-status
```

- 安装器自动校验同目录 `.sha256`、`sdk_compat_id` 兼容标识与文件完整性；版本不匹配或缺文件直接拒绝并保持已有状态不变，绝不混用旧缓存拼出工具链。
- 命令行安装要求有压缩包校验值：把同名 `.sha256` 放在压缩包旁边，或用 `--sha256 <值>` 传入；确实没有时加 `--allow-unverified`（包内文件仍按清单逐一校验）。
- 可在欢迎页、「更多」或 Ctrl+K 功能搜索打开「安装 Native SDK 离线包」。基础版点「原生验证」缺少工具链时也会打开同一安装流程。按欢迎页的新手引导移动示例按钮、保存工程并导出 C 时无需 Native SDK。
- 同一目录同一时间只允许一个安装进程；安装被中途结束时，下一次安装会先恢复原有 SDK 并清理残留的临时目录。
- 仍支持 `--bundle base` / `--bundle sdk` / `--bundle full`（旧版单包兼容）。

### R5 分层自检与离线叠加验收

基础版的 `--skip-ui` 自检使用包内 Node 和两套真实内核。每版均会核对资源地址与内容，生成中文字库，模拟首次加载失败后重试，读取内核自报版本并检查首帧像素和一次点击。报告中查看 `checks.preview_8.4.0`、`checks.preview_9.5.0` 及 `checks.generators`。安装配套 SDK 后，`--verify-native-compile` 会逐版编译并链接 Windows 模拟器，结果在 `native_compiles`。这项验证不涉及硬件。

要验证实际 WebView2 窗口中的跨工程切换，运行下方的基础版工作流，查看 `preview_kernels` 中 8.4.0 → 9.5.0 → 8.4.0 的记录。

```powershell
# 1. 仅验证基础包（不装 SDK 时 native_sdk_state=not_installed，基础功能与中文字体全量实测）
python scripts/verify_windows_package.py --exe build/windows/dist/LVGLGui/LVGLGui.exe --skip-ui --output artifacts/package_verify_base
python scripts/verify_editor_workflow.py --exe build/windows/dist/LVGLGui/LVGLGui.exe --output artifacts/package_preview --timeout 180

# 2. 在隔离数据目录离线叠加 Native SDK 并实测原生编译
python scripts/verify_windows_package.py --exe build/windows/dist/LVGLGui/LVGLGui.exe --native-sdk build/windows/LVGLGui-native-sdk-windows-x64.zip --verify-native-compile --skip-ui --output artifacts/package_verify_sdk
```

### 轻量开发引导与镜像/续传环境变量

- 仅从源码开发编辑器时，执行 `.\bootstrap_runtime.ps1 -EditorOnly` 和 `python ui_editor.py`。此模式准备 Python 依赖与字体工具，校验仓库内两版 WASM，跳过原生工具链和 emsdk。已有 Python 依赖且只需补充字体工具时，可运行 `python -m scripts.runtime.prepare_runtime --profile editor`。
- 工具链下载支持断点续传（HTTP `Range` + `.part`）、SHA-256 校验及镜像环境变量：`AGENT_GUI_GITHUB_MIRROR`、`AGENT_GUI_NODE_MIRROR`、`AGENT_GUI_NPM_REGISTRY`。

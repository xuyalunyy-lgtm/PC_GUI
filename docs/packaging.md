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

按 `bootstrap_runtime.ps1 -SkipBuild -SkipEmsdk` 准备本机运行时即可打包；不必安装 emsdk，但 `preview_wasm/dist/` 必须通过校验。上面的宿主准备命令按当前 C# 源码编译 `CanvasWebViewHost.exe`；若旧宿主正被窗口使用，请先保存、关闭该窗口再重试，不要强制结束进程。`--plan` 只检查本地输入，不安装依赖、不重编宿主；打包脚本不会下载工具链。

输出位置：

- `build/windows/dist/LVGLGui/`：可直接运行的完整目录。
- `build/windows/LVGLGui-windows-x64.zip`：便携分发包。
- `build/windows/LVGLGui-windows-x64.zip.sha256`：压缩包 SHA-256。
- `build/windows/dist/LVGLGui/package-manifest.json`：包括 `source_commit`、`source_dirty`、`preview_wasm_sha256`、图片和运行环境文件清单。`source_dirty: true` 表示打的是该提交之上的工作区，不是该提交的原样产物；保留工作区改动以便复现。
- `build/windows/dist/LVGLGui/README.txt`：Windows 用户使用说明；`licenses/INDEX.txt` 索引随附许可证。

脚本将 PyInstaller 中间文件、spec 和缓存都限制在 `build/windows/`。仅当所有者记录匹配本仓库时，才允许 PyInstaller 替换它之前产生的应用目录；遇到未知的已有应用目录或 ZIP 会停止，不递归清理未知目录。重复构建会覆盖此脚本管理的便携包，运行前应关闭其中的程序。
使用 `--output build/windows/<候选目录>` 可另打一个候选包，保留已有目录和 ZIP。

## 包含内容

只读网页、示例、字体、WASM 发布物与运行时 JS、C# 宿主源码及项目许可证放在 `_internal/`。打包与编辑器使用同一内置图片清单：`examples/*.json` 中的工程图片引用，加上 `demo.gif` 和 `placeholder.png`。缺少内置素材阻止构建，不携带无关的本地导入图片。

启动编辑器不再把内置图片复制到旧共享目录；工程图片不放在程序安装位置。冻结包的自检分别验证随包原图、工程图片和字体转换。跨工程切换与共享图片确认迁入可用 `python scripts/verify_project_resources.py --exe build/windows/dist/LVGLGui/LVGLGui.exe` 实测。

`runtime/` 保持在 EXE 旁，包含 LVGL Native 源码、CMake、Ninja、LLVM-MinGW、SDL2 x64、字体转换器及 Node、已编译的 WebView2 宿主和三个 SDK DLL。LLVM-MinGW 随包保留 Windows x64 模拟器所需的编译器、库和 sysroot；不提供其他目标架构的交叉编译环境，不影响导出源码供板卡工具链使用。

打包时排除 emsdk、旧预览构建、缓存、LVGL 文档/测试/示例/演示和 CMSIS 安装包、内置字体生成输入（保留编译后的字体源和许可证）、CMake GUI/打包/测试工具、LLVM 调试器及其 Python、外部架构 sysroot、SDL2 测试和静态库、Node 的 npm/corepack。SDL2 的 x64 导入库和 DLL 保留。裁剪仅作用于分发包，不改本机 `runtime/`。

## 系统前置与验证

目标机器仍需 .NET Framework 4.6.2+ 和 Microsoft Edge WebView2 Runtime。包内的 SDK DLL 不是浏览器运行时；当前包使用系统 Evergreen，不复制开发机的已安装浏览器目录。

构建脚本检查 Native 工具路径、主要资源存在性及打包后的 WASM 哈希/源 JS 一致性。它不自动启动 GUI，也不重新编译 LVGL/WASM；交付前应从产物目录验证启动、示例、中文预览、生成 C 代码和一次 Native 编译，并至少在未安装 Python 的 Windows 环境验证启动。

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

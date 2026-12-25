# 测试与发布验证

使用 Python 3.10+。在仓库根目录安装固定的 Python 依赖：

```powershell
python -m pip install -r requirements.txt
```

`bootstrap_runtime.ps1` 也会执行这一步，然后准备 Native/WASM 工具链。只改 Python 逻辑时不需要运行 bootstrap。

## 测试入口

```powershell
python scripts/check_dist.py
python scripts/run_tests.py --suite dist
python scripts/run_tests.py --suite fast
python scripts/run_tests.py --suite integration
python scripts/run_tests.py --suite e2e
```

| 分组 | 范围 | 前置条件 |
| --- | --- | --- |
| `dist` | 已提交发布物的完整性、哈希和源 JS 同步 | 完整 checkout；不要先重建 |
| `fast` | Python 逻辑、生成器、文档、内存编辑会话、模拟 HTTP 桥接和交付检查自身 | Python 和 requirements；无需 Native/WASM 构建 |
| `integration` | CLI 子进程、Node 运行时分类/资源缓存、字体转换、WebView2 宿主维护 | Windows；先 bootstrap 工具链 |
| `e2e` | Native 编译、WASM 字体/控件库、全部控件与 fixture 包截图一致性 | 完整 bootstrap（含 WASM 构建） |

`--suite all` 顺序运行全部 unittest。`--suite all --list` 只列出分组与用例，不执行测试。所有入口自动发现 `tests/python/test_*.py`（同时遵循 unittest 对可导入测试包的递归发现规则），不维护文件白名单。`tests/golden/` 保留现有黄金基线。

编译验收报告写入已忽略的 `artifacts/golden/gallery_compile_report.json`，临时工程使用 `tempfile`，不会覆盖受 Git 跟踪的黄金基线。入口为子 Python 进程启用 UTF-8，使 Windows 中文 CLI 输出可稳定解码。

Node 中的浏览器沙箱应提供被测代码使用的 `location.hash` 等接口；WebView2 命令传输测试通过 `chrome.webview.postMessage` 观察消息，不替换桥接内部状态。CLI 生成测试使用独立临时目录，包含所有权元数据也可自动清理。

`python -m unittest tests.python.test_generator_api_v2.GeneratorApiV2NativeTests` 生成默认 v2 工程并链接真实 LVGL。无窗口测试分别注入快照分配、页面根节点、容器外框和内容对象创建失败，检查失败回退、残留节点和重试；同时覆盖回页状态、UTF-8 截断、内存释放、实例隔离和外部控制批次。需要 bootstrap 的 Windows Native 工具链。

新增测试默认进入 `fast`，因此不会因为忘记更新清单而漏测。需要外部工具的模块或测试类应声明 `TEST_SUITE = "integration"` 或 `"e2e"`。混合类可以只给少数方法分组：

```python
class PreviewTests(unittest.TestCase):
    TEST_SUITES = {"test_native_capture": "e2e"}
```

方法设置优先于类设置，类设置优先于模块设置。未知组名与导入失败会使入口失败。`e2e` 自动开启完整 fixture SSIM；其他组关闭该可选开关。直接运行旧的 unittest 命令仍可用，但不提供这套依赖分组。

前端行为、资源缓存与增量分类的 Node 测试在缺少 Node 时会失败，避免 CI 因跳过测试而误报通过。

真实 WebView2 自动化与基础 Native/WASM SSIM 保留独立入口：

```powershell
python preview_wasm/verify_ssim.py
python -m scripts.automation.webview2_automation --out artifacts/webview2 --rounds 1 --stress-cycles 20 --timeout 300
```

`python scripts/verify_editor_workflow.py --publication` 包含「改颜色 → 撤销 → 重做」短复现：要求文档 revision、场景 revision、已绘制程序的 revision 一致，并读取真实 WASM canvas 像素。`python scripts/verify_project_resources.py` 则从第三个工作目录启动真实窗口，验证同名不同 PNG、宽 GIF 的两帧、工程切换后的 404、旧素材的取消/确认及导出文件哈希。两种工作流都可用 `--exe` 指定冻结程序；成功报告和失败截图保存在隔离的运行目录。

同一工作流还连续执行 5 轮「交互 → 设计 → 交互」快速点击，核对同一轮同步点击只发送最后的交互意图，最终显示的是当前真实 WASM 帧；随后检查开关的 6 次逐次点击、7 次不等待回执的连点和指针取消。开关状态同时核对真实 LVGL 读数与后端运行态回执，不能以设计 DSL 或 DOM 状态代替。

完整性能验收使用 `--rounds 30 --stress-cycles 1000 --timeout 1800 --absolute`，固定 4 页 × 500 控件。加 `--exe <LVGLGui.exe>` 对冻结版应用同一组 10 项绝对门槛。需核对实际载入控件数、完成轮数、每项计时样本（每轮 8 个缩放样本）、完成的混合操作数、无浏览器异常、最终截图和 WASM 帧与当前页、revision、generation、运行版本及资源范围的一致性。失败报告保留，不作为通过证据。

切页 Overlay 包括目标页上的后续选中确认；切页 WASM 还要等实际绘制的新 generation，不能用命令响应或 DOM 近似帧代替。缩放手柄以画布坐标计算位移并等待文档几何提交；画布平移不移动控件。属性内核确认和缩放耗时随报告记录，不新增绝对门槛。

`--baseline <webview2_report.json>` 只用于同一台机器、相同运行环境、同一启动方式和相同工作量的完整报告；输入必须通过验收，输出用不同目录。普通 CI 不读取或更新性能基线。

## 画布与独立固件对照

在安装两套 SDK 和字体工具的 Windows 环境中执行以下命令。

```powershell
python scripts/check_dist.py
python scripts/verify_generated_preview.py
python -m preview_wasm.verify_fixture_pack
python -m unittest tests.python.test_phase3_stability tests.python.test_dual_preview
```

`verify_generated_preview.py` 将独立导出的 v2 工程按交付清单复制到临时固件目录，使用各自的 LVGL 源码编译并运行。8.4 和 9.5 各测 16 位及 32 位，9.5 额外覆盖新工程的 `auto` 图片配置。结果保存在 `artifacts/rgb565-firmware/`。加 `--auto-only` 可单独重测新工程配置。

- **16 位外观**　检查首页、按下、切页和返回，核对圆角、中文、深浅底色的半透明条带和不透明色块。检查 31 像素宽的局部刷新，区分有效行宽与行跨度。对照整图相似度和局部采样，防止大面积背景掩盖小图标偏色。
- **32 位兼容性**　编译并运行同一份导出代码，核对回调和局部采样。32 位结果单独记录。不能用 16 位预览推断 32 位设备逐像素相同。
- **补充回归**　`verify_fixture_pack` 检查两版原生预览内核与 WASM，包含焦点框、状态和 GIF 时间点。两者使用相同的预览实现，仍需运行上面的独立 C 对照。两套验证均未覆盖实际显示驱动和面板。

日常工程、连续编辑、大型工程相对比较和带绑定工程绝对门槛各有独立报告。见[双版本性能与稳定性验证](../scripts/automation/SCALE_MATRIX.md)。只通过日常组时，分发说明应标注试用范围和未通过的压力指标。

## Windows R0：归档与同机对照

基线目录必须独立于当前工程和每次测试输出。`scripts/capture_windows_baseline.py preserve --archive <目录>` 读取其中的旧版 `source/`、`LVGLGui-windows-x64.zip` 及同名 `.zip.sha256`；先核对 ZIP，再用**归档源码**生成 Qt/v1、LVGL v2（中文/GIF/hooks）、数据契约 v3/v4 的样本和文件哈希。已发布版本可用对应提交的 `git archive` 解出 `source/`；若测工作区版本，先复制实际参与发布的源码，不用 HEAD 代替未提交修改。

使用同一真实 Windows 桌面、运行时和四页测试工程。下面的 `$B` 是归档目录，`$SDK` 是旧版便携包的 `runtime` 目录，`$scenario` 是 `scripts.automation.webview2_automation` 输出的带 `project` 的完整场景 JSON。每个 `--out` 使用新目录：

```powershell
python scripts/capture_windows_baseline.py preserve --archive $B
python scripts/capture_windows_baseline.py trace --source "$B/source" --runtime-root $SDK --scenario $scenario --out "$B/source-trace" --rounds 30 --stress-cycles 1000 --timeout 1800
python scripts/capture_windows_baseline.py compare --archive $B --source . --out artifacts/r1-compatibility
# 需要测量行为改动对性能的影响时，在同一机器顺序运行；不要与构建或另一个基准并行。
python scripts/capture_windows_baseline.py trace --source . --runtime-root $SDK --scenario $scenario --overlay "$B/source-trace/canvas_web/automation.js" --out artifacts/r1-trace --rounds 30 --stress-cycles 1000 --timeout 1800
python scripts/capture_windows_baseline.py compare-trace --baseline "$B/source-trace" --current artifacts/r1-trace --out artifacts/r1-perf-comparison
```

保存原版 EXE 的成功或失败报告可用 `record` 子命令，不能用带观测代码的源码报告冒充原 EXE 通过。`host-result.json` 含可见反馈和权威文档确认的分项计时；`command-trace.json` 按请求关联消息与后端派发，无法归因的异步消息单独统计。字节数是消息 JSON 大小，不是整机网络流量。`run.json` 记录运行时、实测与请求的环境、缓存口径；操作系统文件缓存不强制清空。样本完整只表示取得基线，不等于通过所有绝对性能门槛。

## CI 顺序与发布物

`python-fast` 在 checkout 后、任何 runtime 恢复或 WASM 构建之前运行标准库脚本 `check_dist.py`。发布目录缺失、缺文件、多文件、哈希/长度不符、源 JS 与发布 JS 不一致都会失败，不会跳过或自动修复。这保证 `-SkipBuild` 使用的仓库发布物也受检查。

`.gitattributes` 保留发布物原始字节，并将源运行时 JS 固定为 LF，避免 Windows checkout 的换行转换破坏文件哈希。

修改 `frontend/src/` 后运行 `npm ci --prefix frontend`、`npm run --prefix frontend build`，一起提交 `canvas_web/command_client.js` 与 `canvas_web/edit_session.js` 的更新。CI 用 `npm run --prefix frontend check` 在临时目录重新编译并逐字节比对，不覆盖已提交产物。Node/npm 仅在修改 TypeScript 或执行检查时需要；源码启动和冻结包直接加载已编译脚本。

快速组通过后，`windows-gate` 准备工具链并运行 `integration`、`e2e`、基础 SSIM、真实 WebView2 功能烟测及工程保存和资源工作流。烟测为 1 轮、20 次混合操作，只校验证据和功能，不比较 P95。绝对性能验收在固定的 `webview2-perf` Runner 或同等实机上单独跑；`e2e` 不替代它。

修改 `preview_wasm/js/lvgl_preview_runtime.js` 后，需要正常构建并提交对应的 `preview_wasm/dist/` 发布物；CI 不会用重建覆盖来掩盖已提交内容过期。修改 kernel/CMake 后仍应执行完整 WASM 构建与重验证；源 JS 同步检查并不能证明 C/WASM 二进制与任意源码改动等价。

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

`--suite all` 顺序运行全部 unittest。`--suite all --list` 只列出分组与用例，不执行测试。所有入口自动发现根目录 `test_*.py`（同时遵循 unittest 对可导入测试包的递归发现规则），不维护文件白名单。`tests/golden/` 保留现有黄金基线。

编译验收报告写入已忽略的 `artifacts/golden/gallery_compile_report.json`，临时工程使用 `tempfile`，不会覆盖受 Git 跟踪的黄金基线。入口为子 Python 进程启用 UTF-8，使 Windows 中文 CLI 输出可稳定解码。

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
python webview2_automation.py --out artifacts/webview2 --rounds 1 --stress-cycles 20 --timeout 300
```

## CI 顺序与发布物

`python-fast` 在 checkout 后、任何 runtime 恢复或 WASM 构建之前运行标准库脚本 `check_dist.py`。发布目录缺失、缺文件、多文件、哈希/长度不符、源 JS 与发布 JS 不一致都会失败，不会跳过或自动修复。这保证 `-SkipBuild` 使用的仓库发布物也受检查。

`.gitattributes` 保留发布物原始字节，并将源运行时 JS 固定为 LF，避免 Windows checkout 的换行转换破坏文件哈希。

快速组通过后，`windows-gate` 才准备工具链并运行 `integration`、`e2e`、基础 SSIM 与真实 WebView2 验收。Node 测试、全部控件 SSIM 和 fixture SSIM 都只由所属测试组执行一次。`e2e` 不替代专用 Runner 上的 WebView2 绝对性能验收。

修改 `preview_wasm/js/lvgl_preview_runtime.js` 后，需要正常构建并提交对应的 `preview_wasm/dist/` 发布物；CI 不会用重建覆盖来掩盖已提交内容过期。修改 kernel/CMake 后仍应执行完整 WASM 构建与重验证；源 JS 同步检查并不能证明 C/WASM 二进制与任意源码改动等价。

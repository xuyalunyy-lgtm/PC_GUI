# 原生版验收

阶段 0 固定对照包、工作量和测量方法。阶段 6 对候选便携包逐项复测，另按[功能核对清单](PARITY.md)检查完整工作流。这里的 Python 3.11+ 工具只在开发机运行，不进入正式版。下列命令均从仓库根目录执行。

## 资源分析窗口

常规构建会检查编辑与撤销、切页与父页保留、视频显隐、切换 LVGL 版本、资源去重、估算和编译读数的有效期。若本机有 38 页高清影集样例，可在仓库根目录的 PowerShell 会话内追加两版测试。

```powershell
$env:STUDIO_RESOURCE_ALBUM = (Resolve-Path 'build/native-preview-app/examples/album.lvgs').Path
$env:STUDIO_CAPTURE_UI = '1'
$env:STUDIO_RESOURCE_COMPILE = '1'
try {
    pwsh -NoProfile -File native/build.ps1
} finally {
    Remove-Item Env:STUDIO_RESOURCE_ALBUM, Env:STUDIO_CAPTURE_UI, Env:STUDIO_RESOURCE_COMPILE
}
```

测试会分别打开 9.5 和 8.4 版本的工程，检查素材合计、首页占用和第四级页面的视频缓冲。设置 `STUDIO_RESOURCE_COMPILE` 后还会点击“逐页核对”，等待生成模块的 Flash 和静态 RAM 读数。截图在 `build/native-studio/evidence/resources/`。该样例的像素数据量是固定的，替换素材后需要重新确认基准。下面的独立测量可用于复核。

## 影集工程、生成固件和运行时资源

在同一台 Windows 开发机上，使用两版导出程序和同一个本地工程。先后执行两个 `measure`，每次指定未使用的运行名。可使用开发版程序所在目录的实际路径替换下面两个示例路径。需要已构建的两版 LVGL、MinGW、Qt、字体和独立模拟器入口。大型工程的 C 文件、对象文件和测试程序可能共需数 GB 磁盘。

```powershell
$project = 'build/native-preview-app/examples/album.lvgs'
if (!(Test-Path -LiteralPath $project)) { $project = 'build/native-preview-app/examples/album.json' }
python -B native/validation/firmware_resources.py measure --legacy-source --run before --app 'D:/old/LVGLStudio.exe' --project $project
python -B native/validation/firmware_resources.py measure --run after --app 'D:/new/LVGLStudio.exe' --project $project
python -B native/validation/firmware_resources.py compare build/native-validation/before/resources.json build/native-validation/after/resources.json
```

旧版只有单个 `studio_ui.c` 时才指定 `--legacy-source`。新版从 `firmware/ui_sources.txt` 解析独立源文件，用 `-Wall -Wextra -Wpedantic -Werror` 严格编译后合并生成模块统计，不包含验证程序本身。每次在 `build/native-validation/<运行名>/` 创建独立目录。工程原件只读。需要切换目标库时，仅在临时副本修改顶层 `lvgl` 后调用 `--export`。支持 JSON 和 LVGS v1。LVGS 副本保留原媒体记录，重新打包索引与校验信息，由应用实际解码素材。两次运行均使用开发工具链的同一组参数。为单独考察工程编码，可以固定导出程序，另选一个运行名对新工程运行 `measure`。若两份项目文件摘要不同，比较器会提醒检查工作量差异。

- `project_bytes` 是输入文件实际字节数。`c_bytes` 是清单中全部 C 文件长度之和。
- `sections` 来自 MinGW `size -A -d studio_ui.o`。Windows COFF 主只读段为 `.rdata`。用 `.text + .rdata + .data` 作为生成模块的 Flash 对比值，`.data + .bss` 表示静态 RAM。报告另列其余段及链接后模拟器的段大小。MCU 的最终占用仍需使用目标编译器、链接脚本和固件 map 文件核对。
- 链接时通过 GNU ld `--wrap` 观察真实 `studio_video_frame` 调用中的 LVGL 内存申请。报告保留输入字节数、最大单次分配和该次总分配。连续送相同尺寸的不透明帧时若重复申请，会报错。该结果不含解码器、平台缓冲、堆管理开销和其他 UI 对象。
- 逐页记录模拟器返回的完整 RGBA 首帧摘要。为影集每个顶层动图详情页逐次推进 `frameMs`，比较后续各帧。每个视频先送四帧合成色块核对颜色，再计时 40 帧，可用 `--rounds` 调整。时间从写命令开始，到收到完整画面结束，包含管道通信、格式转换、生成固件和 LVGL 绘制。它不包含 MP4 解码或桌面窗口呈现，也不代表板上帧率。
- 比较时要求工具链、配置、模拟器入口、采样轮数和 LVGL 库一致。画面不同会报告具体页面并以非零状态退出。纯测量报告不含素材，只保存摘要及数据。临时工程和生成代码仍含用户素材，请勿随报告分发。
- 若影集导航、背景等设计有意改变，在 `compare` 命令后加 `--media-only`，仅比较同名页面中顶层 `media` 图片控件的显示区域、尺寸、动图间隔与视频标识。该模式不验证媒体周围的布局或颜色。

若先后测量时主机负载不同，可等编译、压缩和其他测试结束后交替复测。以下命令直接运行 `before` 和 `after` 中已生成的本地 `probe.exe`，无需再次导出。每个视频端口先发送四个色块，要求 RGBA 输出与其原报告一致。随后对每片采集 100 组同帧往返数据，每组反转新旧程序的执行顺序。结果保存在 `after/paired-<版本>-<时间戳>.json`，各对数据依次对应旧、新程序。

```powershell
python -B -m native.validation.paired_video before after --version 8.4.0
python -B -m native.validation.paired_video before after --version 9.5.0
```

若旧程序尚不能读取 LVGS，请将 `$project` 指向同一工程的 JSON 副本。新版模拟器遇到 `STUDIO_COMPACT_VIDEO` 会走不透明 RGB565 送帧接口，测量工具会同步切换分配探针。交替复测依赖 `measure` 在本机生成的两个 `probe.exe`。清理临时目录后仍可用 `compare` 核对已留存的报告。需要重新计时时，用新运行名先执行两次 `measure`。

## Windows 开发工具链

```powershell
& ./native/validation/bootstrap-qt.ps1
```

脚本检查 `build/native-deps` 内的 Qt 6.8.3、MinGW 13.1.0 关键文件。已有完整工具链时直接返回。缺包时优先读取同目录的 `qtbase.7z` 和 `mingw.7z`，缺档才使用 `curl.exe` 从 Qt 官方仓库下载。两份压缩包均先校验固定 SHA-256，再用 `7z.exe` 在独立目录解压和核对。遇到版本不符或已有不完整目录会停止，不覆盖现有工具链。脚本仅准备开发用的 Qt 与 MinGW，不安装系统组件，也不修改 PATH。

## 目前的证据

- [baseline.json](baseline.json) 记录旧完整包 `c448495b` 的 ZIP、EXE、清单摘要及五个旧样例的规范化摘要。已核对本机 ZIP、校验文件、安装目录里的 EXE 和清单。此步骤不运行应用，也不逐个检查已解压的 SDK 文件。
- 旧包计时和进程树内存仍为 `null`。缺少同机基线、候选正式包或任何一个样例时，不能宣布达标。
- LVGL 8.4.0、9.5.0 的单页 2,000 控件和四页各 500 控件已有成对输入。两侧保留相同 ID、坐标、大小、文字、遮挡和屏外控件。第五个样例 `9.5.0/release` 含双向绑定的输入框，当前只有旧版输入。新版实现等价的编辑、写回和设备回读后再补齐，禁止替换成普通按钮。

## 采集准备

```powershell
python -B -m native.validation.fixtures legacy
python -B -m native.validation.fixtures fixtures build/native-validation/round-01
python -B -m native.validation.fixtures environment
python -B -m native.validation.fixtures inventory > build/native-validation/inventory.json
python -B -m unittest -v native.validation.test_validation
```

`legacy` 默认只读检查 `build/windows`，可通过 `--folder` 指定同一结构的目录。`fixtures` 复用旧版 `build_scenario`，拒绝摘要变化或覆盖原有文件。每组含 `legacy.json`，支持的组还含 `native.json`，可作为 `LVGLStudio.exe` 的位置参数。对照测试使用独立的工作副本，避免最近打开记录、自动恢复或保存污染输入。

## 本地 Qt 冒烟测试

加入控件库、组件和布局的开发版已在 Qt 6.8.3 的 `offscreen` 平台、1260 × 820 窗口完成下列四组测试。每组 60 轮，共复核 960 条原始记录。以下均以毫秒计，同页两次连续换选合计 120 个样本。单页工程没有切页操作。对应链接指向本机的构建输出，后续重测可更新原始文件。

| 版本及样本 | 同页换选 P95 | 切页首次点选 P95 | 紧接换选 P95 | 往返切页最大值 |
| --- | ---: | ---: | ---: | ---: |
| [8.4.0 四页各 500](../../build/native-validation/8.4.0-4x500-smoke.json) | 3.70 | 11.16 | 7.74 | 50.65 |
| [9.5.0 四页各 500](../../build/native-validation/9.5.0-4x500-smoke.json) | 5.70 | 12.33 | 6.89 | 61.56 |
| [8.4.0 单页 2,000](../../build/native-validation/8.4.0-1x2000-smoke.json) | 3.01 | — | — | — |
| [9.5.0 单页 2,000](../../build/native-validation/9.5.0-1x2000-smoke.json) | 2.95 | — | — | — |

本表为开发过程中的绘制计时。实际显示器呈现、正式便携包的冷启动和进程树峰值仍未验收，继续保留旧正式版。

执行 [build.ps1](../build.ps1) 后，`build/native-studio` 包含 `studio_bench.exe`、两个真实 LVGL 预览进程和字体。命令形式为 `studio_bench.exe <native.json> [rounds]`。每次运行一个样例，省略轮数默认 60 轮。

在临时 PowerShell 窗口运行以下命令。示例使用刚生成的 `round-01` 样例。

```powershell
$bin = (Resolve-Path -LiteralPath 'build/native-studio').Path
$deps = (Resolve-Path -LiteralPath 'build/native-deps').Path
$env:PATH = "$deps/Tools/mingw1310_64/bin;$deps/bin;$env:PATH"
$env:QT_PLUGIN_PATH = Join-Path $deps 'plugins'
$env:QT_QPA_PLATFORM_PLUGIN_PATH = Join-Path $deps 'plugins/platforms'
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_QPA_FONTDIR = Join-Path $bin 'fonts'
foreach ($lvgl in '8.4.0', '9.5.0') {
    foreach ($layout in '1x2000', '4x500') {
        & (Join-Path $bin 'studio_bench.exe') "build/native-validation/round-01/$lvgl/$layout/native.json" > "build/native-validation/$lvgl-$layout-smoke.json"
        if ($LASTEXITCODE -ne 0) { throw "采集失败 $lvgl/$layout" }
    }
}
```

[smoke.cpp](smoke.cpp) 通过 QtTest 点击实际主窗口的页面列表与画布。点击计时到画布、属性标题和文字字段均完成绘制，另核对图层和属性内容。切页计时到目标真实 LVGL 帧被画布绘制，去程首次点选不等待该帧。每次运行使用临时设置目录。

退出码 0 只表示采集完成。`same_page`、`after_page`、`page_followup` 和 `switch` 各含 `count`、`p95_us`、`max_us`、`samples_us`，切页数组按去、回交替排列。单页只输出同页换选。报告的 `official=false` 表示本地 Qt 绘制计时，无法推断桌面合成、实际显示器呈现、便携包冷启或内存。正式验收工具不会接受这种报告。

## 便携包同机对照

`environment` 读取 Windows 主显示器和主机标识摘要。两版在同一机器、系统、主屏、DPI、刷新率、窗口尺寸、目标色深、缓存条件下，以相同间隔采样。补录实际窗口物理像素 `window_px`、`color_depth`（16 或 32）、`cache_state`、`interval_ms`（1–250）。启动采样时退出前次实例，记录清理的缓存范围。旧版 WebView 握手和新版 Qt 构造完成时间均不能作为可编辑时刻。

在独立测试进程启动后，用实际根进程 ID 和覆盖完整脚本的采样次数运行以下命令。两个版本均从启动开始观察，持续到同一组操作结束。采样器只观察已有进程，不负责启动、驱动或结束应用。

```powershell
python -B -m native.validation.fixtures memory --pid $editorProcessId --samples $sampleCount --interval-ms 250
```

每次采样累加同一时刻可读取的根进程及其后代的工作集，沿用 [Windows 采样器](../../scripts/automation/windows_memory.py)。共享页可能被重复计入，短于采样间隔的峰值可能漏掉。若权限受限、开始太晚、脚本中断或没有覆盖真实预览子进程，应将 `complete` 置为 `false` 并复测。命令本身只能检查采样有效及有无子进程。

## 判定标准

| 项目 | 每个适用样例的标准 |
| --- | --- |
| 同页连续换选 | 120 次 P95 ≤ 16 ms |
| 切页后立即点选 | 60 次 P95 ≤ 20 ms |
| 紧接着换选 | 60 次 P95 ≤ 16 ms |
| 页面切换到目标 LVGL 帧呈现 | 去程和回程共 120 次，最大值 ≤ 500 ms，包含首次 |
| 冷启 | 3 次独立启动中位数 ≤ 同机旧包的 80% |
| 桌面进程树工作集 | 2 次完整运行的较高峰值 ≤ 同机旧包的 80% |

单页输入只测同页换选、冷启和进程树。P95 按旧版算法在零基序号 `(n−1) × 0.95` 处线性插值，先判定再显示。分别考核每个版本和每个样例，不能合并不同工程、排除慢帧或跳过首轮。工具不接受预先计算的百分位数。

## 输入报告

两份 UTF-8 JSON 均需保留逐次数据。结构示例见 [test_validation.py](test_validation.py) 的 `synthetic`，其中数字仅供单元测试。以下字段由便携包驱动程序填入，当前没有自动采集完整交互报告的驱动。

- 根对象含 `schema="lvgl-studio-perf-1"`、`package`（`legacy` 或 `native`）、实际包的 `zip_sha256`、上述 `environment` 和 `cases`。每个 case 的键与 `baseline.json` 的 `project_sha256` 映射一致，值中的同名字段用旧样例的规范化摘要标识等价工作量。归档两侧文件，另行检查其语义是否一致。
- 每组均含 `clock="exe_to_editable"`，`launches` 数组每项记录唯一 `run` 和从创建进程到当前工程可交互的正整数 `elapsed_us`。`memory` 数组每项使用采样器输出的 `run`、`sample_us`、`tree_bytes`、`max_processes` 和 `complete`。
- 新版另含 60 项 `rounds`，`round` 从 1 连续递增。单页在第 0 页测 `same_page` 两次。多页每轮从第 0 页出发，向第 1、2、3 页循环发送 `away`，对刚切到的页面立即执行 `after_page`、`page_followup`。等到该页真实帧后测 `same_page` 两次，再执行 `return`。不要阻塞首次点击来等待预览完成。
- 每次操作按**发起顺序**分配严格递增的正整数 `request`，记录 `target`、从输入到呈现的 `elapsed_us`、对应 `frame_request` 和 `presented=true`。一次呈现可能晚于下一次请求，必须按各自请求关联。
- 点击目标沿用 [旧版命中位置](../../canvas_web/automation.js) 的可见区域 `(x+36, y+5)`。目标 ID 为 `p{页号}_btn_{编号}`。首次和紧接换选取 59、119，同页连续换选取 89、149。记录同一帧实际选框 `box` 和属性面板 `properties` 对应的 ID，两者都应等于目标。
- 切页目标为 `page_{页号}`。记录 `real_lvgl=true`、实际引擎 `release`、工程 `revision`、已呈现的 `frame_page` 与 `frame_revision`。命中缓存也必须呈现匹配该请求的真实目标帧。占位画面、仅切换属性面板或仅收到子进程响应均不计完成。

```powershell
python -B -m native.validation.check_perf build/native-validation/legacy-report.json build/native-validation/native-report.json
```

退出码 0 表示所提交的样本通过六项性能检查。退出码 1 表示缺证、输入无效或超限，查看 `failures` 与各组 `cases`。工具无法仅凭报告判断采样是否覆盖真实工作流，发布时还须保存原始日志、包摘要和功能核对记录。

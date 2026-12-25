# 在同一台 Windows 机器上比较双版本预览

本工具分开验证三类工程。两版日常工程各有 4 页，每页 50 个控件。大型工程使用相同的 2000 个无绑定按钮，分别用 LVGL 8.4.0 和 9.5.0 运行单页 2000 控件及四页各 500 控件。原有 9.5 发行验收保留 4×500 有绑定工程的数据仲裁、绑定预检查、来源说明和导出。

## 日常与发行验收

在仓库根目录运行，使用装有 WebView2 的 Windows 桌面会话。测试期间保持窗口可见，不要并发启动其他桌面基准。两次运行使用相同的 DPI、窗口尺寸、字体工具链和启动方式。脚本为每次启动分配独立的应用数据目录。

日常工程包含嵌套组件、实例属性覆写、中文、透明 PNG 和状态样式。测试从独立的工程副本加载资源，核对预览程序展开后的中文、透明区域和不透明区域的像素、按下状态变化和恢复。两组都执行 30 轮、240 次八方向缩放、1000 次压力操作、200 次撤销和重做核验。原有包内 200 控件冒烟只跑一轮。

```powershell
python -m scripts.automation.scale_matrix --daily --absolute --prefix artifacts/perf/daily
python -m scripts.automation.webview2_automation --absolute --timeout 1800 --out artifacts/perf/release
```

首条命令运行两版日常工程，第二条独立运行 9.5 发行验收。两者均要求浏览器启动握手至工程可编辑 ≤2000 ms，覆盖层 P95 ≤33 ms，属性反馈 P95 ≤80 ms，选中和搜索 P95 各 ≤150 ms，切页覆盖层和实际 WASM 帧 P95 分别 ≤250 ms 和 ≤1000 ms，长帧比例 ≤5%。发行验收还要求绑定预检查和来源展开 P95 各 ≤150 ms。

## 选中响应与首次切页

以下命令使用两个固定大工程，默认各运行 30 轮和 1000 次压力操作。冻结版追加 `--exe <LVGLGui.exe>` 并更换输出目录。

```powershell
python -m scripts.automation.webview2_automation --layout release --release 9.5.0 --absolute --responsiveness --interaction-checks --out artifacts/perf/select9
python -m scripts.automation.webview2_automation --layout 1x2000 --release 8.4.0 --responsiveness --interaction-checks --out artifacts/perf/select8
```

`--responsiveness` 检查原有交互样本并采集进程树峰值工作集。9.5 使用有绑定的发行工程。首次切页计入最大值。8.4 单页工程只检查同页选择和覆盖层。

| 工程 | 选中 P50 | 选中 P95 | 覆盖层 P95 | 切页至 WASM P95 | 最慢切页 |
|---|---:|---:|---:|---:|---:|
| 9.5，四页各 500 个控件 | ≤16.7 ms | ≤50 ms | 切页及目标控件就绪 ≤220 ms | ≤350 ms | ≤1000 ms |
| 8.4，单页 2000 个控件 | 记录 | ≤25 ms | 前端更新 ≤2 ms | 不适用 | 不适用 |

`--interaction-checks` 在原有压力测试结束后追加画布指针和控件树点击。计时覆盖输入、对应回执、属性面板、选框和下一次动画帧。连续换选、重选、树选中各要求 P95 ≤50 ms。多页工程还要求切页后立即点选 P95 ≤65 ms，另记录紧接着的换选。每轮输入新的中文后立即切出、再切回，各自要求可见的真实 WASM 帧在 1000 ms 内同步，并核对返回页文字。可单独对无绑定的 `4x500` 工程使用这组检查。

每个工程分别用源码和 Windows 包测试。每种启动方式使用三个独立的输出和用户数据目录，串行运行。首轮启用 `--interaction-checks`，另两轮保留 `--responsiveness` 并省略 `--interaction-checks`。每轮均检查原始选中和切页数据，不用三轮中位数替代单轮门槛。需要对照旧基线时，为 8.4 源码命令追加 `--baseline <同机原始报告.json>`。

跨轮比较时先核对机器、版本、启动方式、工程哈希、窗口和 DPI。冷启动取三次从浏览器握手到工程可编辑的中位数，允许比同机旧版增加 5%。进程树工作集取未追加点选专项的两次测试中的较大峰值，与相同负载的旧版比较，允许增加 10%。这两项跨报告比较需要单独计算。旧版若没有进程树采样，使用当前 Python 测试入口，分别以 `--source` 和 `--exe` 指向旧版并加上 `--responsiveness` 补测。旧版不支持新交互场景时不要追加 `--interaction-checks`。

## 大型工程相对对照

```powershell
python -m scripts.automation.scale_matrix --prefix artifacts/perf/smoke --rounds 1 --stress-cycles 5
python -m scripts.automation.scale_matrix --prefix artifacts/perf/baseline
python -m scripts.automation.scale_matrix --prefix artifacts/perf/after --baseline-prefix artifacts/perf/baseline
```

默认每组 30 轮和 1000 次压力操作，单组超时 1800 秒。可用 `--source` 指定隔离源码目录，或用 `--exe` 指定带有本版自动化脚本的发行包。同机相对比较拒绝混用源码和发行包。短跑只用于检查运行环境，不能作为正式对照。

单独重测某组或只汇总四份报告时使用以下命令。

```powershell
python -m scripts.automation.webview2_automation --layout 1x2000 --release 8.4.0 --out artifacts/perf/after-1x2000-8.4.0 --baseline artifacts/perf/baseline-1x2000-8.4.0/webview2_report.json --timeout 1800
python -m scripts.automation.scale_matrix --summary-only --prefix artifacts/perf/after
```

为旧源码补齐测量入口时，将同一版 `canvas_web/automation.js` 放入隔离源码副本。旧内核若只能创建 1024 个对象，单页 2000 会在首帧报错。保留失败报告。为比较应用性能，可在另一副本中仅替换放宽对象数上限的双版本内核，并在报告旁注明基线提交、内核来源和区别。不能用近似布局帧代替真实内核帧。

## 读取结果

每组生成 `webview2_report.json`、同名 Markdown、场景和最终截图。四组汇总写入前缀对应的 Markdown。

- 属性反馈从检查器输入到局部预览获得绘制机会。提交确认需等到文档版本和对应文本更新。属性 WASM 还要等到正确版本内核画出已确认的文档。
- 每轮执行八个方向的缩放，逐次核对后端几何，另测最后一次缩放到当前 WASM 帧的耗时。切页只在多页工程执行。单页工程改测快速切换选中控件后编辑是否仍落在目标控件。
- 测量前检查置顶、撤销、重做和恢复的完整顺序及每个状态的真实帧。压力阶段每五步检查一次修改、撤销和重做。最终画面须与目标 SDK、文档及运行时版本、页面、资源范围和请求代次一致。
- 进程树工作集约每 250 毫秒采样一次，取同一时刻编辑器及可访问子进程工作集之和的最大值。包括 WebView2 进程和可重复计入的共享页，可能遗漏短时尖峰。宿主结束时工作集单列。
- 同机比较逐项检查覆盖层、属性反馈、提交、选中、搜索和八方向缩放的 P95。任一项超过基线的 115% 就判定退化。原有绝对门槛仍由 `python -m scripts.automation.webview2_automation --absolute` 检查。只完成行为验证不能据此宣称绝对性能达标。
- 输入分段记录输入至本地节点更新、输入至发出指令、指令发出至收到对应回复、输入至收到对应回复。局部反馈包含两次动画帧回调，提交包含等候反馈、刷新待提交内容以及匹配文档版本和文本。各段可能重叠，不能相加或用 P95 相减推算后端时间。缩放指选中控件的八个方向调整手柄，导航另测平移与画布倍率变化。
- 长帧按相邻 `requestAnimationFrame` 回调时间戳相差超过 33 ms 的次数除以所有间隔数，从握手前一直测至最终帧确认。各阶段按间隔结束时所处阶段统计，输出间隔数、长帧数和比例、帧间隔 P95 和超过 33 ms 的累计时间。总耗时缩短时分母会改变，须结合各段计数和 P95 解读。压力阶段没有插入空闲时间来稀释比例。
- 需要命令追踪时，可用 `python scripts/capture_windows_baseline.py trace --source . --runtime-root runtime --scenario <报告旁的场景文件> --out <新目录>`，目录中需有预构建宿主。日常场景重建独立项目和 PNG，单页场景不要求切页样本。追踪额外记录消息字节和 Python 调度，独立用于排查。

## 单独验证持续编辑

以下两条命令分别持续编辑 30 分钟，每次使用新的独立文档、图片、应用数据目录和 WebView2 配置目录。可以在两个终端分开同时运行，期间不要测性能。该模式只支持日常工程，不能与 `--absolute` 或 `--baseline` 组合。

```powershell
python -m scripts.automation.webview2_automation --layout daily --release 8.4.0 --soak-minutes 30 --out artifacts/perf/soak-8
python -m scripts.automation.webview2_automation --layout daily --release 9.5.0 --soak-minutes 30 --out artifacts/perf/soak-9
```

连续循环切页、选择、编辑、撤销和重做。每轮检查内容与文档版本，每分钟保存并核对当前真实帧。最终保存的文件必须与最终导出逐字节一致。报告包含实测时长、操作数、每种指令的发送数、匹配回复、异常或未回复指令、浏览器异常、保存检查点和退出后仍能观测到的子进程。进程树工作集约每秒写入一条 CSV 记录，同时报告首尾各最多 60 个样本的中位数及全程峰值。工作集变化本身不能证明有内存泄漏。为支持窗口被另一实例遮挡，只有持续编辑模式向子进程追加关闭后台节流的 WebView2 参数。

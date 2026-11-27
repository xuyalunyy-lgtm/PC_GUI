# Windows 编辑器重构实施方案

**主线：C# WinForms / WebView2、Python 工程内核和 LVGL WASM。** R0 已取得实机基线，R1 已统一工程写入，R2 已将图片归属到工程。R3–R5（TypeScript、宿主通信、发行包拆分）仍是计划。

产品目标见[项目大纲](../Agent_GUI.txt)。这轮服务于 Windows x64：工程师能在断网情况下修改真实 LVGL 页面、保存、搬迁工程、导出 C，且再生成不碰手写业务代码。不换 Qt/Tauri/Electron，不迁 Rust，不改工程 JSON 格式、生成器默认版本或设备侧 C 接口。Qt 保留现有 CLI；模型接入和通用 C/C++ 反向解析不在本轮。

## 目标结构：谁拥有哪份状态

```mermaid
flowchart LR
  UI[TypeScript 编辑界面] <-->|WebMessage| Host[C# WebView2 宿主]
  UI -->|即时绘制和输入| WASM[真正的 LVGL WASM]
  Host <-->|继承的进程管道| Core[Python 工程会话]
  CLI[CLI / 今后的 Agent] -->|同一组应用操作| Core
  UI -->|只读 GET| Assets[工程资源服务]
  Core -->|确定工程根和资源映射| Assets
  Core -->|保存或显式导出| Out[工程 JSON / 原生源码和资源]
  Core -->|用户请求原生验证| SDK[可选 Windows Native SDK]
```

- **Python 是已提交工程的唯一写入方。** 复用 [ProjectDocument 的写时复制事务](../editor_core.py)、现有诊断和生成器。CLI 直接调用应用操作，不启动窗口。桌面入口仍由 Python 启动 C# 子进程；不再增加一层启动器或常驻服务。
- **前端只拥有临时交互状态。** 拖动逐帧更新 Overlay 和 WASM，松手提交一次；撤销、保存、切工程认 Python 确认的 revision。设备注入、场景回放不写设计 JSON。C# 管窗口、原生对话框和关窗握手，不另存一份工程、不做生成。
- **保持兼容。** `python ui_editor.py`、冻结版 `LVGLGui.exe`、[CLI](../ui_productivity.py) 的命令和退出语义继续使用；保留原有成功行为，修正失败却写盘的行为。正式桌面必须使用 SDK 宿主；显式 `--browser-debug` 仍只能导入、编辑、下载，不能直接保存到本地工程或生成目录。

## 迁移顺序与合并条件

单人按 R0 → R1 → R2 → R3 → R4 → R5 发布。多人时，R2 完成后，R5 的拆包可与 R3/R4 并行；最终必须拿含新前端、新宿主的同一份发行包验收。每次迁一个用户操作及其所有调用方，不做一次性全仓搬目录。

### R0　固定基线：让新旧版本能公平比较

- 在固定 Windows 机器上记录版本、WebView2 Runtime、DPI、冷/热缓存和 fixture。用 [4 页 × 500 控件的自动化](../webview2_automation.py) 跑 30 轮、1,000 次混合操作。区分“输入到画面反馈”“输入到内核确认”；按命令关联前后端耗时、两向消息字节及全量同步次数。不用纯 Python 基准代替端到端数据。
- 已有单轮包报告中，属性反馈 39.9 ms、提交 381 ms，**两项各仅 1 个样本**；它们不是 P95 基线。现有完整 ZIP 是 316.45 MiB（压缩），其中 LLVM-MinGW 和 CMake 合计 212.57 MiB。记录新包时同样区分压缩体积、解压体积和系统前置。
- **放行：** 归档旧版 ZIP、哈希、同机性能报告及测试工程副本。固定兼容样本：LVGL 9 默认 v2、数据契约 v3/v4、Qt/v1、带中文/GIF 和手写 hooks 的工程。所有对照用独立数据目录及输出目录。

**本次实测（不是性能放行）：** 旧版 ZIP SHA-256 为 `a0dec9eca3b89295aee50e4f066bef328569e3a9d089e5c4a781f9c56e4880bd`。原版 EXE 的脚本第 4 轮对当前页重复切换，却要求产生新帧，导致用例超时。保留这份失败证据；修正测试场景后，用归档源码、同一发布版宿主和独立 WebView2 配置重新采集。30 轮属性反馈 P95 **60.095 ms**、内核确认 P95 **443.225 ms**；1,000 条压力命令均获成功确认。最终画布仍是 revision **960**，文档已到 **963**，所以最后一帧一致性门槛**未通过**。不能将该运行标为绿色或据此声称 R1 性能改善。复测方法见[基线说明](testing.md)。

**后续短复现与修复：** 同页选中按钮，修改颜色、撤销、重做，文档从 2 到 5。修复前 LVGL 像素实际已变色，但增量 Overlay 没接收 patch 的 revision，仍报告 2；这不能简单解读为 WASM 没画。增量和完整场景现都标记来源 revision，WASM 另记录实际绘制的文档版本。[真实窗口工作流](../scripts/verify_editor_workflow.py) 同时检查画布像素、场景和绘制版本。短用例通过不等于重测了旧版完整性能基线。

### R1　先保护工程：统一变更、保存和导出

**落点：** [CLI 的 `tune`](../ui_productivity.py)、[`EditorService.generate_files` 和保存/关窗处理](../editor_service.py)、[交付事务](../infrastructure/publication.py)、[变更提案](../application/project_changes.py)。重构前 CLI 先写 JSON 后做诊断；GUI 虽在临时目录校验，却逐文件提交。现已统一走受保护的发布路径。

1. `plan_change` 返回快照的差异、诊断和基线；`apply_change` 检查工程身份及 `base_revision`，非空修改只提交一次。`prepare_export` 暂存交付物，`publish_files` 执行受保护的写盘。GUI 正常编辑只进内存与撤销栈；CLI `tune` 将改后的 JSON 与生成物视为一次交付。保留 CLI `--strict` 与 GUI 的交付预检策略。
2. 暂存并校验生成结果，按上次清单计算新建、替换及删除项。只管理可证明属于生成器的文件；已有 `user/`、未知文件不覆盖。v1 沿用受保护代码区规则，无法归属则报冲突。锁外生成，提交前核对磁盘指纹和文档基线，过期不得发布；命令成功只对实际写入的 revision 生效。
3. Windows 的 `os.replace` 一次只替换一个文件。临时文件和备份放在各目标所在卷，记录本次变更清单，最后提交 DSL。普通提交失败撤回已写项；进程被杀或回滚受锁时保留恢复记录，下次打开/发布前先恢复或提示冲突，不能报成功。不要通过整目录替换删除固件工程里的其他文件。

**放行：** 在[控件示例](../examples/lvgl_control_gallery.json)副本上，将 `basic.save.width` 从 100 改到 140，保存重开且再生成仍为 140，手写 hook 字节不变；`--strict` 缺图、并发改档、Windows 文件锁导致中途失败时，原 JSON 与已交付文件不变或有明确待恢复状态。GUI 的保存失败/取消不得放行关窗；过期 Agent 提案不得应用。

### R2　工程能搬走：统一资源根和另存为

**落点：** [资源上下文](../infrastructure/project_assets.py)、[原图发布和迁入](../application/project_assets.py)、[生成器依赖](../infrastructure/assets.py)及[只读图片服务](../canvas_http.py)。编辑器预览与原生生成复用工程资源根；不同工程即使 DSL、控件和图片名完全相同，也不共用图片 URL 或已绘制的 LVGL 对象。

- 打开工程时建立一份工程上下文：工程文件、工程资源根、只读内置资源和独立缓存。诊断、预览、导出、原生验证使用同一解析结果，不从当前工作目录猜。新工程的导入图片先放会话工作区，首次保存一并迁出。旧工程只在共享目录有图时，列出来源并允许显式迁入，不偷偷用同名文件顶替。
- 另存为交付 JSON 和实际引用的资源（含组件引用）；同名工程图优先于内置图。目标已有不同内容时停止并指明冲突；取消不能改变原工程路径或资源。原始图与转换缓存分开：宽 GIF 继续通过同一转换规则供 WASM 和原生使用，不以覆盖原图换取预览一致。
- **兼容性对照：** 归档的 LVGL v2、数据契约 v3/v4 与 Qt/v1 样本没有已有文件被删改；Qt/v1 的初次生成和再生成各补齐一份原来未交付的 `dependencies/images/gif.gif`，其 SHA-256 与归档原图一致。严格字节清单比较仍如实报告这两条新增记录。
- **放行：** 从第三个工作目录打开两份含同名但不同 PNG 的工程，预览、导出的原图哈希分别正确；复制到中文路径、移走原目录后仍能生成。删除唯一资源要定位到控件；GIF 要能看到不同帧，中文不能因缺少编译器消失。

### R3　前端先迁契约，再迁界面

**落点：** [CommandClient](../canvas_web/command_client.js)、[EditSession](../canvas_web/edit_session.js)、[前端入口](../canvas_web/index.html)、[Python 桥接](../canvas_bridge.py)、[预览增量](../codegen/v3/preview_delta.py)。不引入第二套控件渲染或新的 UI 框架。

- 先把命令、结果、`request_id`、`base_revision/revision` 和错误类型迁到 TypeScript，保持现有 v2 消息形状。再迁属性编辑、选择/撤销和宿主调用；只在这些边界稳定后，按功能拆 `editor.js`。锁定 TypeScript 编译器；源码启动、Node 行为测试和便携包加载同一份编译产物，不同时维护手写 JS 和 TS 两套实现。终端用户不需要安装 npm。
- 只给已改变的状态发增量；文档 patch 和命令终态不可丢。首次载入、revision 不连续才整份重同步文档；确实改变结构时允许重建对应页面预览。用 R0 的逐命令数据查大消息，不把初始化流量算到单次拖动头上。
- **放行：** 一次拖动只增加一个 revision、一步撤销还原，不重发全部页面；中文输入法组字不触发快捷键；F5 等待待提交属性；无效 DSL 保留输入并阻止切换。沿用 [Node 行为测试](../test_editor_transport.py) 和[真实窗口工作流](../scripts/verify_editor_workflow.py)。

### R4　Windows 宿主：命令走管道，资源仍走只读 HTTP

**落点：** [Python 启动宿主](../webview2_embed.py)、[C# WebMessage 与 HTTP 中继](../canvas_webview_host.cs)、[宿主接口](../application/editor_host.py)、[启动与清理](../ui_editor.py)。不同时更换 WinForms 或提高 .NET 运行时前置。

- Python 为 C# 子进程重定向 stdin/stdout，使用 UTF-8 单行 JSON 分帧；只传控制消息，日志走独立 stderr。两端异步读写，不阻塞窗口线程。保留请求关联、顺序和版本握手，断开时结束等待并显示失败；不能在超时后自动重发保存或生成。
- 正式桌面移除 `POST /api/push`、`GET /api/pull` 命令中继，保留仅本机的只读 GET，继续提供网页、WASM、项目图片、转换后的 GIF 和字体。调试浏览器保留独立 HTTP 命令适配，但由内核限制写盘；桌面管道失败不自动切到调试模式。
- 打开/另存为/选择生成目录由宿主出对话框，Python 检查冲突并写盘。关窗必须匹配本次请求：先结清编辑，再由内核确认保存或明确放弃；取消、保存失败、旧确认都不得关闭。宿主异常、管道断开或验证任务取消时，不把草稿标成已保存、不留下失管的模拟器进程。
- **放行：** 源码与冻结版分别验证弹窗取消、连续两次关窗、保存遇锁、渲染页重载、恢复草稿、SDK 宿主不可用和模拟器取消；正式模式不再接受 HTTP 写命令，浏览器调试仍不可写工程。单独对比 R3 与 R4，不把消息体缩小带来的收益归功于管道。

### R5　两种发行物，一条构建链

| 发行物 | 包含 | 不装另一包时的行为 |
| --- | --- | --- |
| Windows 编辑器基础包 | 冻结 Python、预编译 C# 宿主及 SDK DLL、Web 前端、WASM、生成器、图片转换、中文字体及其 Node/字体转换工具 | 在已满足 .NET / WebView2 Runtime 前置的离线 Windows 上，无需系统 Python/Node 即可编辑、中文预览、保存、导出源码。点原生验证时明确提示需要 SDK，不在启动时下载。 |
| 配套 Native SDK | 对应版本的 LVGL 源码、LLVM-MinGW、CMake、Ninja、SDL2、清单/哈希/许可证 | 叠加在基础包上做 PC 原生验证，不是板卡 BSP。支持从离线包安装到可写用户目录；清单版本不匹配或缺文件则报错，不混用旧缓存拼出工具链。 |

**落点：** [构建清单与校验](../scripts/package_windows.py)、[冻结程序自检](../application/package_diagnostics.py)、[字体/工具发现](../lvgl_simulator.py)、[包验收](../scripts/verify_windows_package.py)。现有自检把原生工具链视为必需，连中文字体验证也取完整 Native profile；应改用独立字体发现。自检读取发行清单，基础功能必须实测；未安装可选 SDK 与“已安装但损坏”分别报告，不把跳过原生编译写成通过。

**放行：** 建议基础 ZIP 先以 **≤100 MiB** 为目标（不含系统 WebView2，须以实包测量）；体积未达标不靠删字体或截图验证功能降级。用无系统 Python、只读应用目录和断网环境验证基础包；安装匹配 SDK 后通过原生编译、启动、停止和锁定 SDL 缓存测试。保留两个包各自的哈希和许可；需要全离线分发就同时提供这两包。

## 发布与回退

| 证据 | 放行标准 |
| --- | --- |
| 数据和 ABI | 工程打开/保存/恢复可往返；`user/` 不被再生成覆盖；v1/Qt 与 v2/v3/v4 的公开输出契约不变；WASM/Native 的截图一致性及数据场景检查点不退化。模拟器证据不能替代真板验收。 |
| 真实交互 | 沿用[固定机门槛](../webview2_automation.py)：冷启动到可编辑 ≤2 s、属性反馈 P95 ≤80 ms、选择/搜索 P95 ≤150 ms、切页到 WASM P95 ≤1 s。提交耗时另列、与 R0 同机对照；不把视觉反馈当作写入已确认。 |
| 发布物 | 先查已提交 dist，再构建并运行对应的 fast/integration/e2e；[现有 CI](../.github/workflows/release-gate.yml) 的普通 Windows 烟测与固定机绝对性能分开。200 控件功能、2,000 控件包烟测和 30 轮性能分别报告，不互相替代。 |
| 回退 | 每阶段保留上一绿色构建和相应 SDK。回滚程序版本，不覆盖用户工程或恢复草稿；有未完成发布记录时先由产生它的版本恢复，再切回。迁完删除旧正式中继、重复的资源与写盘路径；不靠永久双实现维持回退。 |

可直接复用的验收入口（**实施时执行**；包验收命令基于当前输出位置）：

```powershell
python scripts/verify_editor_workflow.py --publication
python webview2_automation.py --out artifacts/windows-refactor-perf --rounds 30 --stress-cycles 1000 --timeout 1800 --absolute
python scripts/verify_windows_package.py --exe build/windows/dist/LVGLGui/LVGLGui.exe
python scripts/verify_windows_package.py --exe build/windows/dist/LVGLGui/LVGLGui.exe --large-project --output artifacts/windows-refactor-large
python scripts/verify_editor_workflow.py --exe build/windows/dist/LVGLGui/LVGLGui.exe --native-validation --locked-sdl-cache
```

**R1 验收用例：** [CLI 缺图、并发修改和无变化微调](../test_project_changes.py)，[所有权与旧版代码保护](../test_project_export.py)，[OS 锁、提交中止与恢复](../test_publication.py)。编辑器的真实窗口验证增加了 `--publication`：同一 revision 保存成 JSON、生成的 C 包含所改文字，已有用户 hook 字节不变。

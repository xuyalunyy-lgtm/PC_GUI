# 旧功能核对与新版工作流验收

核对对象是嵌入式开发者实际完成的任务。新版可以更换工程格式、生成接口和预览技术。旧版 ZIP 的身份见 [baseline.json](../bench/baseline.json)，当前工作区还含该包之后的模拟数据配置改动，分别列入核对，避免把工作区功能视为已发布证据。

从左往右按使用流程运行，每项都要分别在 8.4.0 和 9.5.0 的候选便携包核对。表中“待核”涵盖尚未实现、仅完成局部自动化或缺少正式包记录的项。通过时附上候选 ZIP 摘要、测试用工程、操作记录及结果路径。失败时记录复现步骤。旧自动化文件均位于 [tests/python](../../tests/python)，下表省略文件名的 `test_` 和 `.py`。它们提供旧行为依据，新增要求按本表复测。

| 阶段 | 工作流及验收样例 | 旧测试依据 | 8.4 | 9.5 |
| --- | --- | --- | --- | --- |
| 1、3 | 打开示例，拖动保存按钮，取消保存后继续编辑，保存并导出。可通过命令搜索再次进入引导 | `workspace_guidance`、`palette_and_wizard` | 待核 | 待核 |
| 1 | 新建、另存、关闭并重开中文路径工程。保存期间继续编辑，撤销回磁盘版本时脏标记正确。损坏 JSON、文件被占用、外部改写都保住当前内容 | `document_lifecycle` | 待核 | 待核 |
| 1、6 | 连续输入后异常结束，恢复最新草稿和未保存素材。损坏主副本时可恢复上一份，不误覆盖另一窗口或外部改稿 | `document_lifecycle`、`project_resource_lifecycle` | 待核 | 待核 |
| 1、3 | PNG、GIF、视频和组件内素材随另存迁移。移走原目录仍能预览和生成。取消、缺文件或重名时原物料不变 | `project_resource_lifecycle`、`project_assets` | 待核 | 待核 |
| 1、3 | 从画布或树选中，缩放、平移、多选、方向键微调、八方向缩放。一次拖动对应一次撤销，锁定与父子选择不会造成重复位移。中文输入法组合输入不中断 | `professional_edit`、`phase_a_tree_zorder_page`、`canvas_web/automation.js` | 待核 | 待核 |
| 3 | 新增、复制、重排、重命名和删除页面与图层，查找控件，检查起始页、事件跳转与同名控件引用。改变分辨率后检查锚点、百分比、绝对、Flex、Grid 和嵌套尺寸 | `page_panel_settings`、`layout_workspace`、`display_profile` | 待核 | 待核 |
| 3 | 常用属性常驻，折叠分类、搜索和收藏可复用。右侧改常用项，底部展开复杂事件和数据配置。多选混合值、继承和重置来源可辨 | `professional_edit`、`layout_workspace` | 待核 | 待核 |
| 3 | 从控件库插入每种控件，修改各部件属性、事件和布局，检查可编辑性与诊断。逐项核对真实帧和生成 C，记下差异 | `widget_schema_registry`、`capability_diagnostics`、`preview_consistency` | 待核 | 待核 |
| 3 | 修改主题、局部覆盖与状态选择器，预览按下、禁用、动画时序，再恢复默认状态。临时预览不污染设计值。键盘焦点顺序可编辑，缺失、遮挡与重复有定位 | `phase_c_theme_editor`、`phase_d_state_preview_timeline`、`board_and_focus` | 待核 | 待核 |
| 3 | 进入嵌套组件定义，列出全部页和实例路径。改定义联动所有实例，改单实例保留其他位置。检查同名子控件、独立端口和实例事件路由 | `professional_edit`、`data_contract` | 待核 | 待核 |
| 2、3 | 导入、导出翻译，切换语言，指定不同字号、图标及回退字体。运行时新增文字、缺字、字库变更触发正确诊断和重新转换 | `project_workbench`、`named_font_resolution`、`font_batch_conversion`、`phase_b_fonts_and_symbols` | 待核 | 待核 |
| 2、5 | 透明图片、奇数宽索引图、动图、颜色、透明度和圆角在设计、真实预览及当前生成 C 运行结果中一致。检查逐帧图像差异及资源来源 | `lvgl_assets`、`gif_display`、`preview_consistency`、`ssim_fixture_pack` | 待核 | 待核 |
| 3 | 离线改稿、结构化差异或样式调整先审阅目标和旧值。取消、过期版本、歧义和锁定对象不改工程，整组确认可一次撤销 | `project_workbench`、`dsl_patch`、`design_review` | 待核 | 待核 |
| 3、4 | 画布眼睛只影响设计。独立设置初始隐藏，接到首个有效值之前遵循初始设置，首值为假也应接管显示。切页、暂停和生成 C 行为一致 | 新增规则，参考 `data_contract` | 待核 | 待核 |
| 3、4 | 连接数据时选属性、数据点和方向，预检类型、读写、转换、冲突及受影响位置。批量确认只记一次撤销，重命名引用同步，使用中数据点受保护 | `data_binding_workflow`、`data_contract` | 待核 | 待核 |
| 3、4 | 列表、表格、图表可用内置和自定义多组数据，间隔独立，可停、单步和移除。保留已有内容、事件及绑定，修改模拟数据前后正式生成内容不变 | `simulator_demo`、`data_binding_workflow`，含工作区改动 | 待核 | 待核 |
| 4 | 实时窗口可停靠、浮动、拖到副屏、独立关闭再打开。重启恢复布局，拔掉副屏后仍可找回。监视并修改设备值，区分命令、写入、确认、拒绝和迟到响应 | `runtime_commands`、`runtime_data`、`data_runtime_device` | 待核 | 待核 |
| 4 | 录制、导入、重放场景，数据与 UI 联动正常。遇到预期不符停在首个差异处，恢复原调试现场，运行态更新不改工程 | `debug_scenario`、`scenario_session` | 待核 | 待核 |
| 1、4 | 同画布进入仿真，暂停点选修改，局部更新或自动重跑。保留可恢复的页面、数据和进度并提示损失。退出默认恢复页面、选区和缩放，也可留在当前页 | `preview_return_page`、`preview_incremental_classify`、`preview_runtime_events` | 待核 | 待核 |
| 1、4、6 | 连切两个版本再切回，强制预览子进程故障，验证不会错用迟到帧、吞掉新编辑或导致工作台退出。关闭后无残留进程 | `dual_preview`、`preview_skipped_edits`、`background_process` | 待核 | 待核 |
| 2 | C 接口分离数据与视图。裸机、RTOS 各用平台同步适配运行。跨线程仅投递消息，锁内不调用 LVGL 或用户回调。验证队列满、重复确认和过期请求 | `codegen_quality_and_runtime`、`data_contract`、`runtime_commands` | 待核 | 待核 |
| 2 | 首页向下进入三层再逐层返回。默认保留直接父页，另测保留 0 层和多层。检查复用与重建、栈满、空栈、创建失败回退和资源释放 | `batch11_router`、`codegen_route_layout` | 待核 | 待核 |
| 2、5 | 生成 C 避免重复静态文本、样式和无用数据，标识符冲突与不支持的特性有定位。切换目标后，在离线工具链编译并实际运行两版生成物 | `codegen_static_text`、`codegen_identifier_quality`、`codegen_idle_data`、`lvgl_target_build` | 待核 | 待核 |
| 5 | 一键验证当前稿，导出前提示未验证或已过期。编译报错可定位，取消、失败、再编辑不会误发布旧结果。只读检查固件 UI 目录和 `lv_conf.h` | `native_validation_lifecycle`、`delivery_checks`、`board_and_focus` | 待核 | 待核 |
| 5 | 导出独立可复制目录与增删源文件清单。旧业务、用户模板、板级文件、IDE 和构建配置不被改写。独立检查原有命令行、批处理和板级示例工作流 | `firmware_delivery`、`ui_productivity`、`board_and_focus` | 待核 | 待核 |
| 5、6 | 先预览差异，确认后备份并同步。仅移出归属明确且未改的旧生成物。同名冲突、资源变更或备份损坏时阻断，断电后能恢复，回滚不覆盖外部修改 | `firmware_sync`、`firmware_workbench`、`publication` | 待核 | 待核 |
| 5 | Flash 与常驻、页面、按保留深度估算的切页峰值 RAM 分列。16/32 位色深均核对，剔除板级缓冲。仅成功同步推进基线，回滚恢复基线 | `resource_workbench`、`resource_details`、`firmware_workbench` | 待核 | 待核 |
| 5 | 组合试算图片、字库、动图转静态和删除装饰控件。展示受影响页面与画质变化。保护事件、绑定和外部接口，一次应用、一次撤销 | `resource_trial` | 待核 | 待核 |
| 6 | 在无开发环境的离线 Windows 解压单个完整 ZIP，原位使用工具链。首次打开、双版本真实预览、编译、导出都可用，排查 Python、Node、WebView2、WASM 依赖 | `package_windows`、`windows_package_verifier`、`dist_whitelist` | 待核 | 待核 |
| 6 | 同机运行[完整性能验收](validation.md)，同时复测持续编辑、保存、重开和异常恢复。归档全部原始记录后再判定能否替换旧版 | `windows_baseline`、`webview2_automation` | 待核 | 待核 |

## 如何核对控件覆盖

本阶段的开发构建已有三组证据。运行 [结构测试](../tests/unit/structure_tests.cpp) 检查控件添加和重新打开、布局、组件继承、覆写保护和键盘目标。运行 [工作台测试](../tests/unit/studio_tests.cpp) 检查定义编辑与撤销、四页示例的双版实帧、嵌套按钮跳转和独立编译。最后单独运行[控件逐页对照](controls.md)，用单独描述的期望场景检查导出的 C。正式便携包仍须按上表核对部件、状态、交互与固件接口。

使用 [inventory 命令](validation.md) 从旧版工作区的 [editor_capabilities.py](../../application/editor_capabilities.py) 读取实际控件、属性、部件、事件、布局和旧后端支持度。当前有 27 种控件。生成的 `checks` 为两个版本分别预留编辑、预览和导出三个证据位置，初始均为 `null`。旧后端曾经部分支持的属性应记录适用边界和诊断，不能直接算作新版通过。

新版基础回归入口见 [studio_tests.cpp](../tests/unit/studio_tests.cpp)。它包含工程事务、初始隐藏、暂停编辑、导出隔离和真实子进程检查。更多人工复测步骤可参考[画布与改稿](../../docs/editor_movement_and_drafts.md)、[数据与场景](../../docs/data_binding_scenarios.md)、[同步与回滚](../../docs/firmware_delivery.md)及[资源试算](../../docs/resource_workbench.md)。

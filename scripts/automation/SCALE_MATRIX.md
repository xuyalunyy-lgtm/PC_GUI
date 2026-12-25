# 在同一台 Windows 机器上比较双版本预览

四组测试都使用 2000 个按钮，分别用 LVGL 8.4.0 和 9.5.0 运行单页 2000 控件及四页各 500 控件。两版采用相同的无绑定文档。LVGL 8.4 不支持生成器 API v3 数据契约，数据仲裁、绑定预检查、来源说明和导出仍在原有的 9.5 发行验收中执行。

## 执行

在仓库根目录运行，使用装有 WebView2 的 Windows 桌面会话。测试期间保持窗口可见，不要并发启动其他桌面基准。两次运行使用相同的 DPI、窗口尺寸、字体工具链和启动方式。脚本为每次启动分配独立的应用数据目录。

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

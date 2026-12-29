# 双版控件逐页像素回归

在 Windows 开发机上使用 PowerShell 7.2 或更高版本。先准备好本地的 LVGL 8.4.0、9.5.0 源码与 Native SDK，并完成一次 `native/build.ps1` 的开发构建。之后在仓库根目录运行以下命令。

```powershell
pwsh -NoProfile -File native/validation/compare_controls.ps1
pwsh -NoProfile -File native/validation/compare_controls.ps1 -Platform windows
```

第一条在 Qt 离屏平台运行。第二条使用 Windows 桌面字体后端，结果位于 `build/native-export-controls-windows`。Qt 的字体点阵会随平台插件变化，因此两个目录中的 C 文件可能具有不同摘要。每次核对都让预览和字库生成器使用同一种后端。判断依据是该后端生成程序实际绘制的像素与同版预览是否一致。

脚本默认使用 `build/native-studio/export/studio_export_test.exe`。独立构建导出器时，可以指定测试程序所在目录。

```powershell
pwsh -NoProfile -File native/validation/compare_controls.ps1 -ExporterDirectory build/native-export-qt
```

## 检查内容

1. 调用已有的导出器测试程序生成两份 C 样例。工程定义来自 `native/export/tests/exporter_test.cpp` 的 `example()` 和 `catalog()`。
2. 使用本地 GCC 为每个版本编译一次 `verify_main.c` 和导出清单 `ui_sources.txt` 中的全部 C 文件，链接与该版预览进程相同的 LVGL 静态库。
3. 向 `preview84.exe` 和 `preview95.exe` 发送预先定义的期望场景，依次采集对应 C 程序的页面首帧，逐字节比较 320×240 的 RGBA8888 数据。三个数据输入均未提供样本，按工程初始状态渲染。
4. 每个版本包含 26 页，覆盖 25 类控件、中文与不同字号、初始隐藏、空页面、图片复用、键盘关联和组件实例的覆盖值与位置。

两版各显示 `26/26 RGBA frames identical` 且进程退出码为 0 表示通过。若发生差异，脚本会报告版本、页面序号、标识和首个不同像素的坐标。在 `build/native-export-controls/<版本>/` 对比 `preview.rgba` 和 `firmware.rgba`。这两个文件均无文件头。

工作台的四页工程另用实际开发版 `--verify` 入口复测。两版各页尺寸均为 640 × 480，每个版本核对 1,228,800 个像素。本机 Windows 验证记录见 [8.4.0](../../build/native-studio/evidence/windows-8.4.0-verify.log) 和 [9.5.0](../../build/native-studio/evidence/windows-9.5.0-verify.log)。[工作台回归](../tests/studio_tests.cpp) 还会修改第一实例的布局、第二实例的数值和图表采样，将分辨率调为 671 × 511 后重新对照全部页面。

脚本在独立目录生成夹具和检查程序，不重编编辑器或修改正式包。修改控件种类、示例页面顺序或默认属性后，请同步核对脚本中的期望场景。真实输入、页面栈和队列由 `studio_runtime84`、`studio_runtime95` 等 CTest 检查。实体屏幕色序、硬件时序和连续动画仍需单独验证。

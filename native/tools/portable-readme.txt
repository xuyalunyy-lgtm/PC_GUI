LVGL Studio · Qt 一体版
Windows x64    LVGL 8.4.0 / 9.5.0

完整解压 ZIP，双击 LVGLStudio.exe。请保留同目录的 DLL、preview84.exe、preview95.exe、fonts、platforms、imageformats 和 sdk。
可在没有开发环境、没有网络的电脑上编辑、预览、导出 C 代码并运行独立验证。视频播放使用 Windows Media Foundation。

从「工程」打开示例，按 F5 试运行或暂停。打开「资源分析」查看 Flash、RAM 估算，使用「逐页核对」编译固件代码并比较页面。
sdk 仅供 Windows 上的原生验证使用。目标板仍使用自己的编译器、LVGL 配置和硬件驱动。
需要检查解压是否完整时，在程序目录执行 LVGLStudio.exe --verify-package，退出码为 0 表示两版核对和模拟器启动均通过。
脚本和持续集成可以使用同目录的控制台程序 studio-cli.exe 检查工程、导出 C 代码、估算资源和逐页核对，不打开窗口。执行 studio-cli.exe --help 查看用法和退出码。

推荐保存为单文件 .lvgs。若保存为 JSON，移动时请同时携带文件旁的 .json.assets 目录。异常退出后从「工程 → 恢复草稿」找回副本。「帮助 → 打开日志目录」可查看诊断记录。

ZIP 不包含个人影集。可以通过「工程」从自己的图片、GIF 和 MP4 创建影集。请将个人工程保存在程序目录之外。

软件和依赖
项目源码及许可见 https://github.com/xuyalunyy-lgtm/PC_GUI 和 licenses/LICENSE。
程序动态链接 Qt 6.8.3（Qt Base，LGPL v3），可替换兼容的 Qt DLL。组件信息见 licenses/qtbase-6.8.3.spdx。
Qt 源码 https://download.qt.io/archive/qt/6.8/6.8.3/submodules/
LGPL v3、GPL v3 和 GCC 运行库例外文本见 sdk/mingw/licenses/gcc 下的 COPYING3.LIB、COPYING3 和 COPYING.RUNTIME。
MinGW-w64 相关许可见 sdk/mingw/licenses。两版 LVGL 许可见各自 sdk/lvgl-版本号/LICENCE.txt。
思源黑体许可见 fonts/LICENSE-SourceHanSansSC.txt。

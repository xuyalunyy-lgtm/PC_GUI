# UI 生产力工具

零第三方依赖的 Qt/LVGL 原生 UI 代码生成与微调 CLI，需要 Python 3.10+。

桌面界面：

```powershell
python ui_productivity_gui.py
```

界面支持 JSON DSL 编辑、校验、Qt/LVGL 原生代码预览、微调预览和选择目录生成文件。
点击“添加图片”可选择本地图片；图片会复制到项目 `images/` 目录，并自动插入一个 `image` widget 到 JSON。
选中渲染区中的图片后点击“重命名图片”，会同步重命名文件并更新 JSON 中的全部引用。
每次启动桌面工具都会清空并重新记录 [ui_productivity_gui.log](C:/Users/Administrator/Desktop/Agent_GUI/ui_productivity_gui.log)，界面底部也会显示本次运行日志。
导入时会自动将中文或特殊字符文件名改为 ASCII 安全名（如 `产品展示图.png` → `image_eea54064.png`），扩展名保留，并在状态栏显示原文件名。
GIF 在桌面预览中会按帧循环播放；Qt 生成代码可使用 `QMovie` 播放，LVGL 生成代码中的 `LV_IMG_DECLARE` 需要目标工程先用 LVGL 图片转换工具生成并链接对应的 `ui_img_*` 资源，GIF 动画还需目标工程提供 GIF 解码器配置。
顶部“屏幕”宽高会实时影响 Canvas 渲染比例；也可在 DSL 中设置 `"screen": {"width": 320, "height": 240}`。
顶部 `Framework` 下拉框可选择 `qt` 或 `lvgl`，切换后会立即刷新代码预览；保存和生成时使用当前下拉选择。
“加载示例”包含全部支持的控件类型，适合直接观察每类控件的生成和渲染效果。
在 Canvas 中点击控件可选中；拖动控件可移动，拖动选中框右下角可调整宽高，修改结果会同步回左侧 DSL。
双击 Canvas 中的控件，会自动定位并高亮左侧 JSON 中对应的 widget 对象。
左侧“控件列表”可快速选择控件；选中后可在“选中控件属性”面板修改位置、尺寸、文字、图片和组件引用。
支持 `Ctrl+Z` / `Ctrl+Y` 撤销和重做布局操作，`Ctrl+D` 复制选中控件，`Delete` 删除选中控件。
校验会拒绝重复 ID、未知组件类型、非法标识符和负尺寸；“应用微调”会先更新编辑器中的 DSL，再由“保存 DSL”写入磁盘。

```powershell
python ui_productivity.py generate examples/dashboard.json -o build
python ui_productivity.py tune examples/dashboard.json --set save_button.width=180 -o build
python ui_productivity.py sync build/dashboard.cpp -o build/dashboard.synced.json
python ui_productivity.py compile-verify build/dashboard.cpp --compiler c++ -I path/to/qt/include -D QT_NO_DEBUG
python ui_productivity.py verify build/dashboard.cpp
python ui_productivity.py doctor
```

`tune` 更新 DSL 和生成代码，同时仅替换 `GUI GENERATED` 区域并保留已有 `USER SLOTS` / 自定义容器代码。`compile-verify` 使用本机 C/C++ 编译器的语法检查并输出 stderr。输入 DSL 示例见 `examples/dashboard.json`。
LVGL 示例见 `examples/lvgl_dashboard.json`。
`verify` 是不依赖编译器的静态门禁：检查生成区/用户防区标记配对及绝对路径。
`doctor` 只读检查本机 Python、Tkinter 和 C/C++ 编译器可用性。
所有页面和组件入口都带有跨平台 `UI_EXPORT` 标记，便于动态库预览内核加载符号。

页面还可声明独立组件：`components: [{"name":"meter","width":120,"height":40}]`。生成结果为 `comp_meter.h/.cpp` 或 `comp_meter.h/.c`，组件代码与页面隔离，子节点布局基于宿主 `w/h`。

图片控件使用 `{"type":"image","asset":"hero.png"}`：Qt 生成 `:/images/hero.png`，LVGL 生成文件级 `LV_IMG_DECLARE(ui_img_hero)`；`sync` 也会恢复图片类型与资产名；禁止绝对路径和 `..` 路径。

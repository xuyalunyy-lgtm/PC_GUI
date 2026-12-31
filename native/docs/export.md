# LVGL 原生固件导出与离线验证

## 交付内容

编辑器调用 `studio::exportTargets(project, outputDir, &error)`，将工程格式 1 的起始页、布局、数据绑定和按钮动作生成到独立目录。工程按 LVGL 8.4.0 或 9.5.0 设计，生成的代码可用于 LVGL 8.3 至 8.4 或 9.1 至 9.5，见[LVGL 版本](#lvgl-版本)。工程定义了[导出目标](#导出目标)时，每个目标各占一个子目录。模拟数据、画布可见状态和编辑器工作台布局不参与导出。

将整个 `firmware/` 复制到固件工程的独立 UI 目录，保留子目录。把它加入头文件搜索路径，按 `ui_sources.txt` 的相对路径逐项加入编译，或者只编译 `studio_ui_all.c` 这一个文件（二选一）。代码是标准 C99，不依赖编译器扩展，见[可移植性](#可移植性)。生成目录整体只读：业务代码写在自己的文件里，`examples/` 下的示例不在清单里，也不需要加入工程。固件仍通过 `studio_ui.h` 调用公开 API。升级旧导出时从 IDE 和构建列表中移除旧的单文件 `studio_ui.c`，防止重复定义。工程必须提供匹配的 `lvgl.h`，并在 `lv_conf.h` 开启所用控件和 UTF-8 支持。

| 目录 | 用途 |
|---|---|
| `core/` | 生命周期、消息队列、页面栈、可选视频接口及私有数据结构 |
| `pages/` | 每页单独一份 `studio_page_*.c`，另有页号和注册表。普通小写 ID 可从文件名直接识别，中文、长 ID 等用稳定摘要映射，原始 ID 仍供 `studio_page_index` 查询。UTF-8 超过 4095 字节的文本会写入 `studio_text.c`，跨页相同内容共用一份只读数据。首次出现该文件时，手动管理源文件的工程需将它加入编译 |
| `components/` | 共享控件构造和页面创建函数。组件实例的坐标与属性在导出时展开 |
| `bindings/`、`events/` | 样本分发、可见性、动态文字和按钮回调。无按钮时不生成按钮回调文件 |
| `assets/images/`、`assets/animations/` | 按像素内容去重，同一素材的所有帧共用连续数据，文件名与内容相关。选择“读入 RAM”的工程改为交付 `assets/studio_assets.bin`，见[不能直接寻址的外部 Flash](#sd-卡和不能直接寻址的外部-flash) |
| `assets/fonts/` | 每个字号一份字形文件，集中查找和分发，不含完整 TTF/OTF |
| `port/` | 平台回调声明及只读资源段配置，业务、任务和同步实现留在导出目录之外 |
| `examples/` | 接入示例：本工程的事件处理和数据写入写法，裸机、FreeRTOS、POSIX 三份平台示例，读图片文件和视频取帧的示例。不参与编译，见[接入示例](#接入示例) |

CMake 工程可引用生成的清单。以下示例假定已有目标 `app`，目标已经配置 LVGL。

```cmake
include(firmware/ui_sources.cmake)
target_sources(app PRIVATE ${STUDIO_UI_SOURCES})
target_include_directories(app PRIVATE ${STUDIO_UI_INCLUDE_DIR})
target_compile_features(app PRIVATE c_std_99)
```

`更新清单.md` 列出新增、修改、未变、移除项。`.studio-export.json` 记录上次交付摘要。两项留在导出目录，均无需加入固件。再次导出时只写变化或缺失的文件，过期项须在旧清单中且内容未手改。业务文件放在独立目录。

开启了[数据字典](#数据字典)的工程，导出目录里另有 `studio_dictionary.csv`、`studio_dictionary.json` 和 `studio_dictionary.h` 三个文件，与 `firmware/` 并列。它们交给链路另一端使用，不加入本机固件，同样记入交付记录和更新清单。

导出中断后，重新选择同一目录导出即可继续。编辑器在目录锁内检查 `.studio-export.pending` 的前后两份交付记录，最后一份清单尚未发布时先恢复上次交付，清单已发布时保留新版并清理备份。请勿修改或删除事务目录。旧版遗留的 `.part` 文件仅在对应的临时目录、完整清单和摘要都可核实时自动恢复。检测到文件手改、未知文件、链接或无法核实的交付记录时会停止并提示核对。

强制退出也可能在准备文件或清理备份时留下 `.studio-<32 位十六进制数>` 目录。下次导出到同一目录时，即使没有文件变化，编辑器也会按事务记录或已知交付摘要回收可核实的副本。新版本将写入中的文件单独标记，重新导出相同内容时可以按字节核对并清理未写完的部分。无法确认归属、被手改或含链接的残留会保留在原处，不会覆盖当前固件，也不会阻止下一次导出。

导出器在 Qt GUI 环境下按字号收集项目文字和数据绑定所需的字符（格式文字、数字、小数点，文本数据点另加 ASCII 可见字符和 `chars` 中列出的字符），用与预览相同的栅格化函数生成 A8 字形（选了 4 位字库灰度时再取整成 16 级，见下文“字库灰度”）。默认读取应用旁的 `fonts/SourceHanSansSC-Regular.otf`，对应许可证写在 C 文件里。也可以用第四个参数指定字体文件，缺字会报告码点和字号。固件运行时直接读取常量字形，无需字体文件或 Qt。可选的 `studio_port_t.font` 允许固件按像素字号提供另一套字库，返回空指针时仍使用导出的子集。

### 字库灰度

字库通常是生成代码里最大的一块。页面属性的“字库灰度”决定字形的每个像素存多少位，工程里为顶层的 `"fontBpp"`，选 4 位可以把字形数据减掉近一半。

| `fontBpp` | 每个像素 | 一个字形的字节数 | 显示效果 |
|---|---|---|---|
| 缺省或 `8` | 8 位，256 级 | 宽 × 高 | 文字边缘最平滑 |
| `4` | 4 位，16 级 | (宽 × 高 × 4 + 7) / 8，约为 8 位的一半 | 边缘的过渡略粗，小字号和细笔画上更容易看出来 |

- 4 位字形的排列与 LVGL 自带的 4 位字体相同：两个像素占一个字节，左边的像素在高 4 位，一个字形的各行首尾相接，不按字节对齐，每个字形从整字节开始。覆盖率 v（0 至 255）按 `(v × 15 + 127) / 255` 取整成 0 至 15 的级别 n，LVGL 把它当作 n × 17 绘制。
- LVGL 8.3 和 8.4 报告 `bpp` 为 4，直接从存储的字节绘制。LVGL 9.1 至 9.5 与内置 4 位字体的做法一样：报告 `LV_FONT_GLYPH_FORMAT_A4`，绘制时展开到 LVGL 提供的 A8 缓冲；9.3 起渲染器索取原始字形（`req_raw_bitmap`）时返回存储的 4 位数据，`stride` 为 0（各行不按字节对齐）。运行时的 RAM 占用与 8 位字库相同。
- 选 4 位的工程在 `core/studio_features.h` 里多一行 `#define STUDIO_GLYPH_BITS 4`，`assets/fonts/studio_fonts.c` 里只有 4 位的回调。没有 `fontBpp` 或写 8 的工程，导出结果与没有这个选项时逐字节相同，里面没有 4 位的代码。两种字库的文件名相同，切换后请整体替换导出的文件，不要只换其中几个。为防止漏换，字库的符号名不同：8 位是 `studio_face_<字号>`，4 位是 `studio_face4_<字号>`，两种文件混在一起时链接会报找不到符号，不会画出错乱的文字。没有导出字形的工程（例如只有进度条）不受这个选项影响，导出结果不变。
- 预览、“核对导出”和资源面板的 Flash 估算都按所选灰度计算。预览把字形取整到同样的 16 级，所以仍与编译后的固件逐像素一致。更新清单会写明字库是 4 位。
- 导出目标可以各自设置 `fontBpp`，见“导出目标”。在工具栏选中某个目标查看时，画布、预览、逐页核对和独立模拟器按该目标的灰度显示。`studio_port_t.font` 提供的外接字库不受这个选项影响。

## 控件、组件和图片

生成器复用预览的工程展开逻辑。行、列、网格和绝对布局在导出时解析为固定坐标。组件实例的覆盖值参与展开，容器自身作为背景框，子控件与其同层。组件内部按钮的确认回调使用完整路径，例如 `status/ack`。

|类别|支持的工程类型|数据约定|
|---|---|---|
|基本控件|`label`、`button`、`box`|可绑定数据点文字，按钮支持导航、确认和操作事件|
|图片与动图|`image`|在工程里保存 RGBA8888 首帧和可选的后续帧，导出时统一缩放和转换格式|
|数值控件|`bar`、`slider`、`arc`、`led`、`spinbox`、`scale`、`meter`|最小值、最大值、当前值使用 16 位有符号整数|
|开关与输入|`switch`、`checkbox`、`textarea`、`keyboard`|开关和勾选值为 0 或 1，键盘使用自带图标的 LVGL 默认字体|
|选项与页面|`dropdown`、`roller`、`list`、`tabview`、`tileview`|每行一项，序号从 0 开始|
|数据与文字|`table`、`chart`、`spangroup`|表格按换行分行、制表符分列。图表用英文逗号连接 2 至 64 个整数，取值 0 至 100|
|绘图与状态|`line`、`spinner`|按布局创建真实 LVGL 对象|

固件按工程实际使用的种类启用控件工厂分支。8.4 的刻度和仪表共用 `LV_USE_METER`，9.5 使用 `LV_USE_SCALE` 并分别依赖圆弧或直线。富文本需要 `LV_USE_SPAN`。列表、分页及滑页需要相应的子控件与布局支持。扩展控件使用项目定义的初值，显隐可绑定告警或门开。当前固件接口没有对这些控件逐个提供业务读写回调。

键盘的 `inputId` 可指向同级输入框。页面控件全部创建完毕后建立关联，输入框可以位于键盘之前或之后。关联的输入框按自己的字号补齐 ASCII 32 至 126 的全部可打印字符。缺省时不关联，输入框标识无效会阻止导出。

重复图片在不同页面和实例间共享同一份常量像素。

### 图片格式

页面属性的“图片格式”决定图片、动图、视频封面和常规视频接口的像素格式，工程里为顶层的 `"imageFormat"`。没有透明像素且控件透明度为 255 的图片用“不透明格式”，控件或任意一帧存在透明度时，整张图片或整段动画用“带透明度的格式”。

| `imageFormat` | 不透明格式 | 带透明度的格式 | 适用 |
|---|---|---|---|
| `rgb565` | RGB565，2 字节 | RGB565 + A8，3 字节 | 16 位屏。Flash、SD 卡、RAM 和绘制耗时都最少。新建工程的默认值 |
| `rgb565-argb8888` | RGB565，2 字节 | ARGB8888，4 字节 | 16 位屏，半透明边缘按 8 位颜色混合。仅 9.5 |
| `rgb888` | RGB888，3 字节 | ARGB8888，4 字节 | 24 位或 32 位屏，保留 8 位颜色通道。仅 9.5 |
| `argb8888` | ARGB8888，4 字节 | ARGB8888，4 字节 | 所有图片保留透明通道。仅 9.5 |

- LVGL 8.4 的真彩色图片使用 `rgb565`，需要 `LV_COLOR_DEPTH=16`。默认低字节在前，导出目标启用 `swap16` 时高字节在前。透明图在每个像素后跟 1 字节透明度。请将 `LV_COLOR_16_SWAP` 设为与该目标一致的 0 或 1，否则 `widget_image.h` 会中止编译。工程里写了 9.5 才有的格式时，8.4 仍按 `rgb565` 导出。
- LVGL 9.5 的 RGB565 + A8 是 `LV_COLOR_FORMAT_RGB565A8`：先存整帧小端 RGB565，后面是整帧透明度，每像素 1 字节。RGB888 的字节顺序是 B、G、R，ARGB8888 是 B、G、R、A。
- 9.5 用软件渲染时，用到的格式必须保持 `LV_DRAW_SW_SUPPORT_RGB565`（RGB565 和 RGB565 + A8 都用它）、`LV_DRAW_SW_SUPPORT_RGB888`、`LV_DRAW_SW_SUPPORT_ARGB8888` 为 1，否则 LVGL 不绘制该图片。生成的代码对此有 `#error` 检查，更新清单里列出本工程需要的几项。
- 预览按所选格式绘制。RGB565 + A8 和 ARGB8888 的半透明像素混合结果略有不同，所以切换格式后预览里透明边缘可能变化几个色阶，“核对导出”仍然逐像素一致。在 16 位屏上，不透明图片用哪种格式显示结果都相同。
- 没有 `imageFormat` 的旧工程保持原来的导出结果：8.4 为 `rgb565`；9.5 为 `argb8888`，标有 `"example": "album"` 或 `"imageStorage": "rgb565"` 时为 `rgb565-argb8888`；8.4 加 `"imageStorage": "native"` 时所有图片都带透明度。在“图片格式”里选一次即写入 `imageFormat`，此后以它为准。

每个活动图片控件只保留描述符，像素在生成的常量数组里。

### 动图存储和播放

`pixels` 是首帧，`frames` 最多包含 31 个后续帧。各帧以相同尺寸的 RGBA8888 数据进行 Base64 编码。动图必须指定统一的整数间隔 `frameMs`，范围为 20 至 5000 毫秒。静图可省略后续帧和间隔，也可使用空数组与 0。

导出器会把整段动画转换为连续的原生像素，同样的序列即使播放速度不同也可复用存储。固件中每个动画实例有独立的描述符和 LVGL 定时器。定时器按经过时间选择帧，循环播放，控件删除时释放。按常量数组放在 Flash 的配置，单份序列的像素占用为宽 × 高 × 帧数 × 每像素字节数，8.4 为 3 字节，9.5 为 4 字节。实际 Flash 还包含代码、字库和元数据。目标板无需 GIF 解码库，仍须为 LVGL 绘制、对象和定时器留出 RAM。

不足 4 KiB 的图片按 4 字节对齐，字节数组保留原始顺序。较大图片使用小端 `uint64_t` 常量数组，单个资源末尾最多补 7 字节，帧之间不补位。帧大小与步长按有效字节计算。该格式面向小端固件，避免了字符串末尾零字节告警。使用内存映射的外部 Flash 时，可在构建中指定 `STUDIO_ASSET_STORAGE` 作为编译器的节属性，配合链接脚本放置只读像素和字形。固件需要保证地址可直接读取并满足对齐要求。文件系统流式加载、MP4 数据与解码器由平台处理。

开发版的独立模拟器另用 `exportSimulatorFirmware`，在专用临时目录的 `output/firmware` 中生成代码。有图片时，按相同的格式和去重顺序写入 `studio_pixels.bin`，各张图片起点按 4 字节对齐。MinGW x64 在工作目录中通过 `.incbin` 将这份文件编入模拟器的只读段。正式交付和逐页核对仍使用 `exportFirmware` 生成的独立 C 数组，复制到固件时无需二进制资源文件。选择“读入 RAM”的工程除外，见下一节。

### SD 卡和不能直接寻址的外部 Flash

片内 Flash 只有几兆到十几兆、图片放在 SD 卡或 SPI NOR 等不能按地址直接读取的存储上时，在页面属性的“图片读取”里选“读入 RAM（SD 卡 / 外部 Flash）”，工程顶层记为 `"imageAccess": "read"`。选“读入 RAM，动图后台预读”时记为 `"readahead"`，在前者的基础上由独立任务提前读好动图的下一帧，见下文“动图后台预读”。缺省或 `"direct"` 时沿用常量数组。没有图片的工程不受这个选项影响。

这种工程不生成 `assets/images/` 和 `assets/animations/` 下的像素数组，改为交付三个文件。

| 文件 | 内容 |
|---|---|
| `assets/studio_assets.bin` | 全部图片、动图和视频封面的像素，默认格式和去重方式与常量数组相同。未开启压缩时，开头 16 字节依次是 `LVSTUDIO`、小端的文件长度和 4 字节像素摘要，其后每份素材按 4 字节对齐 |
| `assets/studio_assets.h` | 文件长度 `STUDIO_ASSET_BYTES`、文件头 `STUDIO_ASSET_HEADER` 和各素材的偏移声明 |
| `assets/studio_assets.c` | 各素材在文件里的偏移，已列入 `ui_sources.txt` |

这样片内 Flash 只需容纳生成的代码、字库和页面数据，编辑器的资源面板会把“Flash”和“图片文件”分开统计。

接入时把 `studio_assets.bin` 原样放到 SD 卡或写入外部存储，并在 `studio_port_t` 里提供 `read_asset(context, offset, buffer, size)`。这个回调只出现在选择“读入 RAM”的工程里，由 UI 任务同步调用，把文件内 `offset` 起的 `size` 字节读到 `buffer`，成功返回 `true`。

- `studio_start` 先读文件头并与 `STUDIO_ASSET_HEADER` 比较。没有提供回调、读取失败或存储里是另一次导出的文件时返回 `STUDIO_INVALID`。重新导出后清单把 `studio_assets.bin` 标为“更新”时，需要重新写入存储。
- 创建页面时，每个图片控件从 LVGL 堆申请一块内存，读入整张静图、视频封面或动图的第一帧，控件删除时归还。保留的父页继续占用它的像素，切页时新旧两页同时存在。同一素材被多个控件使用时各读一份。
- 同步读取时，每个动图常驻一帧。每次换帧临时申请一帧，全部读取成功后才替换画面。若分配失败、只读到一部分或设备返回错误，保留上一幅完整画面，下次定时再读。多个动图串行换帧，RAM 峰值按当前页最大的单帧临时缓冲估算。
- RAM 紧张的板子可在页面属性的“换帧方式”里选“原地读取”（工程里为 `"imageSwap": "inplace"`，生成的代码定义 `STUDIO_IMAGE_INPLACE`）。换帧和恢复视频封面时直接读进正在显示的缓冲，不申请临时内存，也不多一次拷贝，“设备 RAM”页的峰值随之减去这块临时缓冲。代价是读取失败或只读到一部分时，画面可能短暂出现半帧，动图在下一次定时重读，视频封面在下一次显示时重读。默认的“先读完再替换”不会花屏。
- 创建页面时读取或申请内存失败，导航返回 `STUDIO_BUILD_FAILED`，原页面保持不变。

`studio_port_t` 里与存储有关的成员如下，只有 `read_asset` 必须提供：

| 成员 | 作用 |
|---|---|
| `read_asset` | 读文件内 `offset` 起的 `size` 字节 |
| `asset_open`、`asset_close` | 可选。提供后由界面在首次读取时打开文件并核对文件头，正常运行时保持打开。读取失败会关闭、重新打开再试一次，每次打开都重新核对文件头，以便识别换卡后不同版本的资源。`studio_stop` 和启动失败时关闭 |
| `asset_chunk` | 可选。单次读取的最大字节数，0 表示不限制 |

`examples/storage_stdio.c`（C 标准库文件接口）和 `examples/storage_fatfs.c`（FatFs）是这三个函数的现成实现，设置文件路径 `STUDIO_ASSET_PATH` 后可直接加入工程。其他存储照着写同名的三个函数即可。

读取在 UI 任务里同步进行。一张静图读一次，动图每帧读一次，整帧读取量是该帧在文件中的实际字节数。存储越慢，带动图的页面响应越慢，可以缩小动图尺寸、减少帧数，或改用下面的后台预读。

#### 图片无损压缩

取消选区后，在页面属性里将“图片读取”设为“读入 RAM”或“动图后台预读”，再把“图片压缩”改为“LZ4 无损压缩”。导出目标可以单独选择跟随工程、不压缩或 LZ4。工程和目标的键为 `"imageCompression": "none"`（默认）或 `"lz4"`。直接寻址 Flash 时没有解码缓冲，须先关闭压缩才能切回。工程里的原始素材保持不变。

- 先按目标像素格式、透明度和字节序生成像素，再对静图、动图每一帧和视频封面分别压缩。相对于这些像素无损，选用 RGB565 本身的色彩量化仍然存在。视频流和运行时提交的视频帧不参与压缩。
- 每个压缩块包含一个异或校验字节和一个 LZ4 块。节省不足 1/8 的帧按原样存放。同一动图可混合两种存储。文件头改为 `LVSTUD02`、小端文件总长度及 4 字节摘要（涵盖内容和索引）。每份素材在 C 中存帧数加一项 32 位偏移，相邻偏移之差小于原始帧长表示已压缩。始终一起更新文件和生成代码。
- `studio_port_t`、存储回调和接入示例不变，LVGL 无需开启额外解码选项。编码器只用于编辑器，固件自动带上 `components/widget_unpack.h`。编译时的堆检查计入解码余量。文件头不匹配时拒绝启动。校验能发现单字节损坏，不能保证检出所有多字节错误，原样存储的帧没有额外校验。
- 每个解码缓冲仍需容纳完整的一帧，另留导出时逐帧实测的最大余量 `STUDIO_ASSET_MARGIN`。普通暂存模式只暂存待更新帧的存储字节，读完且检查通过后才覆盖当前画面。原地模式从缓冲尾部读入，失败时可能短暂花屏。后台预读把读取和解码交给预读任务，在备用帧完成后切换。
- 资源分析和 `studio-cli estimate` 的图片文件大小含压缩文件头与对齐填充。索引和解码代码计入固件，RAM 仍按展开后的像素估算。代码占用为估计，实际以目标链接结果为准。压缩减少读量，也消耗 CPU，建议在目标板上对比切页和播放速度。

双版本回归样例包含两组共享的纯色动图和一张透明静图。文件大小在 8.4 从 8,808 降至 293 字节，在 9.5 从 10,344 降至 362 字节。照片和复杂纹理的收益通常较低。

#### 动图后台预读

`"imageAccess": "readahead"` 且工程里有动图时，生成的代码定义 `STUDIO_FRAME_READAHEAD`，`studio_port_t` 多一个可选回调 `asset_pending`，`studio_ui.h` 多一个函数 `studio_asset_service`。没有动图的工程与 `"read"` 完全相同。

- 首屏完整创建后才通知后台任务。每个动图常驻两帧，一帧显示，另一帧用于预读。换帧时 UI 任务只交换指针，设备 RAM 估算已计入这两帧。
- UI 任务需要下一帧时调用 `asset_pending`，这个回调应唤醒读帧任务后立即返回。读帧任务被唤醒后循环调用 `studio_asset_service()`，直到它返回 `false`。每次调用最多读一帧，读取期间不持有 `lock`。
- 同一时刻只有一帧在读。多个动图轮流使用读帧任务，没轮到的每 10 毫秒再问一次，可用 `STUDIO_AHEAD_POLL_MS` 调整。
- `read_asset` 会被 UI 任务（创建页面、恢复视频封面）和读帧任务调用。自己串行这两处调用，或者提供 `asset_lock`、`asset_unlock` 一对函数交给界面去串行；同时提供了 `asset_open` 时必须提供这一对。不要用 `lock`，它只保护数据和请求队列，持有时间必须很短。
- 读取慢于帧间隔时，迟到的帧一到就显示，随后按经过的时间跳帧。读取失败时保留屏幕上的一帧并重新请求。
- 页面在读取途中被释放时，这块内存留给读帧任务写完，由 UI 任务在下一次 `studio_process` 归还。读帧任务正在读取时 `studio_stop` 返回 `STUDIO_BUSY`，稍后再调用一次即可。
- 提供了 `asset_pending` 却没有 `lock`、`unlock` 时 `studio_start` 返回 `STUDIO_INVALID`。不提供 `asset_pending` 时退回同步读取，常驻一帧，换帧时临时申请一帧。

`examples/port_freertos.c` 里有读帧任务的完整写法：`asset_pending` 释放信号量，任务被唤醒后循环调用 `studio_asset_service()`。独立模拟器和逐页核对没有读帧任务，走的是逐帧读取的路径。

编辑器“设备 RAM”页会把读入的像素计入 LVGL 堆，请按其中的堆峰值配置 `LV_MEM_SIZE` 或自定义分配器并留出余量。独立模拟器和逐页核对运行的是同一份读取代码：模拟器把这份文件编入自身，逐页核对从导出目录读取。

### 视频封面与板端播放

每页最多关联一个视频区域。工程中的 `videoId` 指向媒体 ID，`pixels` 是封面。生成器仅输出 LVGL 界面、封面和已使用的 ID，文件名与时长单独列在 `更新清单.md`。源 MP4、文件系统和解码器由固件提供。没有播放服务时，画面会一直显示封面。

仅有视频引用的工程定义 `STUDIO_HAS_VIDEO` 和以下接口。平台回调结构与普通工程一致。

- UI 任务在 `studio_process()` 后调用 `studio_video_get(&video)`。成功时获得不可变的 `id`、播放标识 `token`、目标尺寸 `width` 和 `height`，以及 `frame_bytes`。当前没有可见视频时返回 `STUDIO_INVALID`。应按 token 启停解码任务，解码结果保留接收请求时的 token。
- 将已解码帧通过板端队列交还 UI 任务。UI 任务在 LVGL 回调之外调用 `studio_video_frame(token, pixels, bytes)`。帧的格式就是工程“图片格式”里带透明度的那一种，见 `studio_ui.h` 的注释和更新清单。8.4 每像素 3 字节，RGB565 后跟透明度，默认低字节在前，启用 `swap16` 时高字节在前。9.5 的 ARGB8888 每像素 4 字节，依次为蓝、绿、红、透明度。9.5 的 RGB565 + A8 每像素 3 字节，先是整帧小端 RGB565，后面是整帧透明度。各行紧密排列，不透明视频的透明度填 255。
- 若解码器直接提供不透明的小端 RGB565，可用 `studio_video_frame_rgb565(token, pixels, width * height * 2)`。两行之间无填充。该入口始终接收低字节在前的 2 字节像素。目标启用 `swap16` 时，运行时在复制帧时交换字节，调用方无需预先交换。`studio_video_get` 的 `frame_bytes` 始终描述原有的 `studio_video_frame` 输入格式。
- 工程有单独的不透明格式时，原接口收到全不透明画面且控件透明度为 255，会转成不透明格式保存（RGB565 每像素 2 字节，RGB888 每像素 3 字节）。带透明度时按原格式保存。9.5 需要保持 `LV_DRAW_SW_SUPPORT_RGB565` 为 1，供 `studio_video_frame_rgb565` 使用。两个接口都同步复制，函数返回后可归还解码器缓冲。相同格式重用原缓冲，切换格式时调用 LVGL 的内存重分配接口，这一过程的临时内存开销取决于分配器。内存不足会返回 `STUDIO_BUILD_FAILED`。长度错误返回 `STUDIO_INVALID`。旧 token 的延迟帧会返回 `STUDIO_STALE`，应丢弃。
- 以 640 × 360 的不透明视频为例，UI 保留的单帧像素为 460,800 字节。8.4 采用带透明度格式时为 691,200 字节，9.5 为 921,600 字节。此处不含板端解码器、输入队列、显示缓冲或其他 LVGL 分配。
- 图片读入 RAM 时，不大于封面的帧复用封面缓冲，更大的帧另行分配。若封面缓冲正用于显示，恢复时先把封面完整读到临时缓冲，随后再替换画面，选了“原地读取”时直接读回原缓冲。
- 压入新页面时，先尝试恢复当前页的视频封面，再创建新页面。恢复成功后，视频帧和读回封面的临时缓冲已释放。此时若创建新页面失败，当前页仍显示封面，旧 token 失效，重新查询后可继续播放。
- RAM 估算按封面读取成功计算。若先用 RGB565 帧覆盖封面，再切换到需要独立缓冲的透明帧，切页时读回封面失败会让保留的父页继续持有这块帧缓冲。此时实际峰值可能高于估算值。
- 显式传入 `NULL, 0` 恢复封面。成功后旧 token 失效。内存不足或读取失败返回 `STUDIO_BUILD_FAILED`，画面保持最后一帧完整内容，可用原 token 重试。隐藏或离开页面时即使封面恢复失败，旧 token 也会失效，控件重新显示或返回该页面时会再读一次封面。重新进入后应重新查询 token。若需停留在封面，板端应等待下一次播放请求再启动解码。

导出时，`更新清单.md` 会给出可直接接入 UI 任务的 `pump_video()` 示例。平台负责实现 `board_select`、`board_take_frame` 和 `board_release`，把请求按值送往解码任务，并在收到解码结果后传回原 token。不要从解码线程调用 LVGL。

## 数据点、绑定和事件

生成的运行时分四层，业务代码只和前两层打交道：

```
业务层（通信、传感器、设备控制）
   │ 数据更新 studio_data_set            ▲ 用户意图 studio_on 注册的函数
   ▼                                     │
数据中心（每个数据点的最新值）        事件上报（事件 ID + 数值）
   │                                     ▲
   ▼                                     │
绑定（每页一张常量表）  ◄──►  页面栈（创建、保留、返回、释放）
   │
   ▼
 LVGL
```

### 数据点

工程顶层的 `data` 数组定义数据点，编辑器在“管理数据点…”里维护。`temperature`（整数）、`alarm`、`door`（开关）三个内置数据点始终存在，枚举值是 0、1、2，其后按工程里的顺序排列。

|字段|含义|
|---|---|
|`id`|小写字母开头，只含小写字母、数字和下划线，最多 24 个字符。导出为 `STUDIO_DATA_<ID>`|
|`type`|`int`、`bool` 或 `text`|
|`min`、`max`|整数的取值范围，缺省 0 至 100|
|`length`|文本最多容纳的 UTF-8 字节数，1 至 1024，缺省 31。列表、表格的内容按行书写，要留够长度|
|`chars`|文本除 ASCII 外还会出现的字符，用于生成字库|
|`code`|编号：链路上代表这个数据点的固定数值，1 至 65535，工程内不能重复，可以不填。见[数据字典](#数据字典)|

数据点表是常量，放在 Flash。RAM 里每个数据点只有一个 4 字节的最新值和 1 字节状态，文本另占 `length + 1` 字节。

- `studio_data_set(id, value)` 和 `studio_data_set_text(id, text)` 在提供了临界区函数后可由其他任务调用，临界区用关中断实现时还可以在中断里调用，见[平台适配](#平台适配)。类型不符、超出范围、文本过长时返回 `STUDIO_INVALID`，界面不变。
- 写入只更新最新值并置脏，下一次 `studio_process()` 统一刷新。两次处理之间写多少次都只刷新一次，写入和已有值相同时什么也不做。数据不进队列，这两个函数不会返回 `STUDIO_QUEUE_FULL`。
- `studio_post(STUDIO_TEMPERATURE / STUDIO_ALARM / STUDIO_DOOR, value)` 仍可使用，等同于写对应的内置数据点。
- 数据点第一次写入前，绑定它的控件保持设计状态。`studio_stop()` 会清空所有数据点。

### 绑定

控件用三个属性绑定数据点，导出器为每页生成一张常量绑定表（每项 16 字节）：

|属性|可绑定的数据点|作用|
|---|---|---|
|`visibleSignal`|开关、整数|非零显示，零隐藏。所有控件可用|
|`textSignal`|整数、文本|标签、按钮、色块显示数据。`textFormat` 用 `{}` 标出数值位置，例如 `{} km/h`；`textDecimals` 为 1 至 3 时按定点数显示，235 显示为 23.5|
|`valueSignal`|整数、开关|写入进度条、滑块、圆弧、指示灯、数字输入框的数值，仪表和刻度盘的指针，开关和复选框的状态，下拉框和滚轮的选中项|
|`textSignal`（列表、表格、图表）|文本|整份内容，格式与设计里的 `text` 相同：列表每行一项；表格每行一行，单元格之间用制表符；图表是逗号分隔的 2 至 64 个 0 至 100 的数值。不带显示格式|

- 页面创建时先按设计建好控件，再把数据中心已有的值写一遍，所以新页面第一帧就是最新数据。
- 之后只刷新栈顶页面。保留在内存里的父页不随数据刷新，返回时整页按最新值补一次。
- 仪表和刻度盘的数值按数据点的取值范围换算到指针的行程。
- 列表、表格和图表的内容不符合格式时保持原样。列表最多 128 行，初始选中序号 `value` 从 0 开始，须小于实际行数。列表有 128 行时，最后一行的序号为 127。超过控件高度时显示纵向滚动条。拖动只滚动，点击其他行才上报选中事件。刷新时保留滚动位置和选中行，内容变短时将视口限制到末尾，选中行超出时取消选中。内容经 LVGL 堆复制，不占栈。

### 操作事件

给按钮、滑块、圆弧、开关、复选框、数字输入框、下拉框、滚轮、列表或输入框填写 `event`（命名规则同数据点），导出为 `STUDIO_EVENT_<名称>`，多个控件可以共用一个事件。业务代码给每个事件注册一个函数：

```c
static void on_volume(void *context, const studio_event_t *event)
{
    /* 滑块：event->value 是数值，拖动中 event->held 为 true */
    if (!event->held) audio_request_volume(event->value);
}

static void on_name_entered(void *context, const studio_event_t *event)
{
    settings_copy_name(event->text);   /* 输入框提交：event->text 只在函数执行期间有效 */
}

static void on_page_enter(void *context, const studio_event_t *event)
{
    if (event->value == STUDIO_PAGE_DETAIL)          /* event->value 是页面 */
        studio_data_set(STUDIO_DATA_SPEED, motor_speed());
}

void app_start(lv_obj_t *host)
{
    studio_on(STUDIO_EVENT_VOLUME, on_volume, NULL);
    studio_on(STUDIO_EVENT_NAME_ENTERED, on_name_entered, NULL);
    studio_on(STUDIO_EVENT_PAGE_ENTER, on_page_enter, NULL);
    studio_start(host, NULL);
}
```

- `studio_on(事件, 函数, 上下文)` 每个事件一个函数，再次注册即替换，函数传 `NULL` 即取消。可以在 `studio_start` 之前调用，注册在 `studio_stop` 之后仍然保留。`studio_on_any(函数, 上下文)` 接收全部事件，在该事件自己的函数之后调用。
- 事件名字是枚举常量。设计里删掉或改名一个事件后，用到它的那一行直接编译报错，不会悄悄失效。`examples/app_example.c` 里有本工程每个事件的空函数和全部注册语句，可以照抄。
- 页面事件始终存在：`STUDIO_EVENT_PAGE_ENTER` 在页面成为栈顶时上报（包括 `studio_start` 之后的起始页和返回到父页），`STUDIO_EVENT_PAGE_LEAVE` 在它之前上报，`event->value` 是 `studio_page_ids.h` 里的 `STUDIO_PAGE_<名称>`。在进入事件里写的数据会在这一页第一次绘制之前显示出来。事件名不能叫 `page_enter` 或 `page_leave`。
- 函数在 UI 线程里执行，处理完立即返回。函数里可以调用 `studio_data_set` 和 `studio_post`，`studio_process`、`studio_stop` 会返回 `STUDIO_BUSY`。
- 事件只有 ID 和数值，不携带控件指针。隐藏的控件和不在栈顶的页面不上报。
- 列表上报选中行号，下拉框和滚轮上报选中项序号，开关和复选框上报 0 或 1，输入框在提交（键盘确认）时上报文本和字节数，按钮上报 0。
- 带页面跳转的按钮先上报事件，跳转仍排到下一次 `studio_process()`。原有的 `on_confirm` 不变。

### 双向控件

同时绑定 `valueSignal` 和 `event` 的控件按下面的规则工作，界面和业务不会互相追逐：

1. 用户操作只上报意图。控件先显示用户设置的值，其他绑定同一数据点的控件仍显示数据中心的值。
2. 业务层确认后调用 `studio_data_set` 写回，所有绑定控件一起更新。业务层拒绝时把原值再写一次，被操作的控件会回到原值。
3. 数据驱动的刷新不触发事件。
4. 用户按住控件期间到达的数据先不覆盖它，松手并上报最终值后再写入。

### 数据字典

数据可能经 HTTP、BLE、串口或另一颗 MCU 到达屏幕。生成的代码不替固件选链路，只提供按标识或编号访问数据点的函数，以及交给链路另一端的清单。在“管理数据点…”里勾选“导出数据字典”即可开启，工程里写作顶层的 `"dictionary": true`。不开启时导出结果与没有这项功能时逐字节相同，填了编号也一样。

枚举值 `STUDIO_DATA_<ID>` 跟随数据点在设计里的顺序，增删或移动数据点后会变，所以不能发到设备外面去。链路上用两种不变的东西：

- **标识**：数据点的 `id`，例如 `speed`。
- **编号**：数据点的 `code`，在“管理数据点…”的“编号”一列填写，1 至 65535，工程内不能重复，留空表示没有。编号保存在数据点自己身上，移动、增删其他数据点都不会改变它。编辑器不会自动分配，也不会替你改：对端固件按编号收发，分配以后不要再改，删掉的数据点用过的编号不要给别的数据点用。三个内置数据点没有编号，只能按标识访问。

开启后 `studio_ui.h` 多出下面的声明，实现在 `core/studio_dictionary.c`：

| 函数 | 作用 |
|---|---|
| `studio_data_info(id)` | 返回 `studio_data_info_t`：`name` 标识、`code` 编号（没有时为 0）、`type`（`STUDIO_TYPE_INT`、`STUDIO_TYPE_BOOL`、`STUDIO_TYPE_TEXT`）、`minimum` 和 `maximum`（整数的取值范围，开关是 0 和 1，文本的 `maximum` 是能容纳的字节数）。`id` 无效时返回 `NULL` |
| `studio_data_find("speed")` | 按标识查找，区分大小写。找不到时返回 `STUDIO_DATA_COUNT` |
| `studio_data_from_code(10)` | 按编号查找。找不到，或编号为 0 时返回 `STUDIO_DATA_COUNT` |
| `studio_data_set_from_text(id, "23")` | 把以文本形式收到的值写入数据点，规则见下 |
| `studio_event_name(event->id)` | 事件的名称，页面事件是 `page_enter` 和 `page_leave`。`id` 无效时返回 `NULL` |

- 两张表都是常量，放在 Flash。四个查找函数不写任何状态，不分配内存，任何线程、`studio_start` 之前都可以调用。查找是顺序比较，数据点最多 255 个。
- `studio_data_set_from_text` 最终调用 `studio_data_set` 或 `studio_data_set_text`，线程规则、启动前后的行为和它们完全相同。
- 整数和开关只接受十进制数字，负数前面加 `-`，其余一律不接受：没有 `+`、空格、小数点、十六进制和指数写法，前导 0 可以有。数值超出数据点的取值范围或超出 32 位时返回 `STUDIO_INVALID`。
- 开关另外接受 `true`、`on`（写 1）和 `false`、`off`（写 0），不分大小写。
- 文本数据点原样写入，空文本也可以，超过容量返回 `STUDIO_INVALID`。
- 空文本（对整数和开关）、只有一个 `-`、`NULL`、无效的数据点都返回 `STUDIO_INVALID`，数据点保持原值。
- 同时打开[诊断信息](#诊断信息)时，这些被拒绝的值会写进日志并计入 `data_rejected`，级别见该节；`studio_data_find(NULL)` 也会报告一次。这段报告代码约 0.3 KB（Cortex-M4，`-Os`），只在两项都开启时参与编译。

与 `firmware/` 并列的三个文件每次导出都会重写，内容相同，面向不同的使用者。请不要直接修改：和 `firmware/` 里的文件一样，改过的文件会让下一次导出停止并提示，删掉它再导出即可重新生成。关闭数据字典后再导出，这三个文件和 `core/studio_dictionary.c`、桥接示例会被移除并列在更新清单里。

| 文件 | 内容 |
|---|---|
| `studio_dictionary.csv` | 给人看的清单，UTF-8 带 BOM，表格软件可直接打开。每个数据点、每个事件和每个页面一行，列为：类别、标识、编号、枚举值、类型、最小值、最大值、文本字节数、名称 |
| `studio_dictionary.json` | 给脚本和上位机程序。`data` 数组每项有 `name`、`code`（没有编号时不出现）、`index`（枚举值）、`type`、`minimum` 和 `maximum` 或 `bytes`、`title`；`events` 数组每项有 `name` 和 `index`；`pages` 数组每项有 `name`（页面标识）、`index`（页面序号）和 `title` |
| `studio_dictionary.h` | 给另一颗 MCU 的固件，只有宏定义，不依赖 LVGL 和导出目录里的任何文件，C 和 C++ 都能包含。`STUDIO_CODE_<ID>` 是编号，`STUDIO_MIN_<ID>`、`STUDIO_MAX_<ID>` 是整数的范围，`STUDIO_BYTES_<ID>` 是文本的字节数，`STUDIO_EVENTID_<名称>` 是事件序号 |

事件没有固定编号。`STUDIO_EVENTID_<名称>` 和 JSON 里的 `index` 就是枚举值，按事件名称排序，增删或改名事件后会变，这时链路另一端要用新的 `studio_dictionary.h` 重新编译。按名称收发事件的文本协议不受影响。

`page_enter` 和 `page_leave` 两个事件的值是页面序号，也就是 `studio_page_t` 的枚举值，按设计里的页面顺序排列，增删或移动页面后会变。CSV 和 JSON 列出了每个页面的序号；对端固件可以直接包含 `firmware/studio_page_ids.h`，它同样不依赖 LVGL。

`examples/` 里有两个与链路无关的桥接示例，共用 `examples/bridge.h`，都不使用 `malloc` 和 `printf`，可以只用一个，也可以同时编进一个程序：

- `bridge_text.c`：文本行。收到 `标识=值`（一行一个数据点，LF 结尾，CR 忽略）就写入数据点，事件发出为 `event 名称=值`。反斜杠后面的字符原样保留，`\n`、`\r`、`\t` 代表换行、回车和制表符，列表和表格的多行内容因此能放在一行里。
- `bridge_binary.c`：8 字节定长帧，`0xA5`、编号（2 字节）、32 位有符号数值（4 字节）、前 7 字节之和的低 8 位，多字节都是低字节在前。事件帧的第 2、3 字节是事件序号。文本数据点放不进一帧，会被拒绝。校验和不对的帧丢弃后从下一个 `0xA5` 重新对齐，一个损坏的帧只计一次。
- 收到的字节原样交给 `bridge_text_feed(bytes, size)` 或 `bridge_binary_feed(bytes, size)`，一次给多少都可以。格式不对、找不到数据点、数值被数据点拒绝的行或帧整个丢弃，后面的照常处理，返回值是这次调用里被丢弃的个数。超过 `BRIDGE_LINE_BYTES` 的行整行丢弃，这个长度由导出器按本工程最长的“标识=值”算出。
- `bridge_text_start(send, context)` 或 `bridge_binary_start(send, context)` 用 `studio_on_any` 登记事件出口。`send(context, bytes, size)` 在 UI 线程里被调用，只做入队，不要等待链路。滑块拖动中的上报被跳过，松手时发一次。

各种链路的接法：

- **HTTP**：在请求处理函数里把请求体交给 `bridge_text_feed`，每行一条 `标识=值`，末尾补一个换行。返回 0 回 200，否则回 400。事件行在 `send` 里先存进缓冲，等客户端来取，或经 WebSocket、SSE 推送。URL 里带名称时也可以直接调用 `studio_data_set_from_text(studio_data_find(名称), 值)`。
- **BLE**：在写特征值的回调里把收到的字节交给 `bridge_binary_feed`，在 `send` 里用通知发出事件帧。一帧 8 字节，默认 MTU 下不用分包。手机端按 `studio_dictionary.json` 生成编号表。要传文本时改用 `bridge_text_feed`。
- **串口（另一颗 MCU）**：在接收任务里把收到的字节交给 `bridge_binary_feed` 或 `bridge_text_feed`，`send` 把字节放进发送队列。对端固件包含 `studio_dictionary.h`，用 `STUDIO_CODE_<ID>` 填帧，用 `STUDIO_MIN_`、`STUDIO_MAX_` 检查范围。
- **同一颗芯片上的代码**不需要字典，直接调用 `studio_data_set(STUDIO_DATA_<ID>, 值)`。

`feed` 函数里有接收状态，同一时间只能由一个任务调用，并遵守 `studio_data_set` 的线程规则：临界区用关中断实现时才可以在接收中断里调用，见[平台适配](#平台适配)。

字典只占 Flash，不占 RAM：函数约 0.4 KB（Cortex-M4，`-Os`），每个数据点 16 字节加标识字符串，每个事件 4 字节加名称字符串。资源分析的“生成代码”一项在开启后计入这部分。桥接示例是示例，不计入：文本桥接另占一个 `BRIDGE_LINE_BYTES + 1` 字节的行缓冲和 64 字节的发送缓冲。

## 接入固件

先初始化 LVGL、时钟、显示和输入设备。传入的 `host` 可以是活动屏幕，或与工程分辨率一致、内边距为零的专用容器。请保持它有效，直到 `studio_stop()` 返回。生成的 UI 自己管理控件顺序及生存期。每个生成模块维护一份运行状态。

以下示例用于裸机单线程。温度和告警由固件采样，示例函数向调用方返回结果。数据写入不排队，页面请求排队，队列满时由业务层决定重试时机。

```c
#include "studio_ui.h"

studio_status_t ui_init(lv_obj_t *host)
{
    return studio_start(host, NULL);
}

studio_status_t report_temperature(int32_t degrees)
{
    return studio_data_set(STUDIO_DATA_TEMPERATURE, degrees);
}

studio_status_t open_detail(void)
{
    return studio_post(STUDIO_PUSH, STUDIO_PAGE_DETAIL);   /* 名字在 studio_page_ids.h */
}

studio_status_t ui_tick(void)
{
    studio_status_t status = studio_process();
    lv_timer_handler();
    return status;
}
```

- 在主循环中反复调用 `ui_tick()` 并处理非 `STUDIO_OK` 状态。每轮先把数据中心里变化过的数据点刷新到栈顶页面，再按顺序处理页面请求和确认请求。页面请求成功投递代表已入队，页面栈满、根页返回、确认请求被拒绝等结果在处理时报告。每轮最多处理 `STUDIO_QUEUE_CAPACITY` 条请求，遇错后保留尚未处理的请求。默认容量为 16，队列里只有页面请求和确认请求。
- 温度绑定默认显示整数和 `°C`，可用 `textFormat` 修改。告警及门开的值只能是 0 或 1。第一条有效数据到达前遵循控件的初始隐藏设置。初始值和收到有效的 0 有不同语义。
- 图片读取、动图帧和视频帧属于资源与平台层，不经过数据中心，接口见前面的相关章节。
- `STUDIO_PUSH` 入栈，`STUDIO_REPLACE` 替换当前页。`STUDIO_BACK` 和 `STUDIO_ROOT` 分别返回上一页、栈底，投递值可以为 0。默认只保留直接父页的 LVGL 对象，超过 `keepParents` 的页面只保留索引，返回时按最新数据重建。默认栈深和仿真一致，均为 32。可在整个固件项目中统一定义 `STUDIO_STACK_CAPACITY`，此值须大于保留层数。切换时先创建目标页，再释放超出保留范围的页面，RAM 预算应包含这段重叠时间。
- 按钮动作推迟到下一次处理消息，避免在 LVGL 单击回调内部删除控件。排队期间原页面已切换的操作返回 `STUDIO_STALE`。确认按钮只发出业务请求，不会自行改变告警状态。

## LVGL 配置裁剪

每次导出都生成 `firmware/core/studio_lv_conf.h`。它列出本工程页面实际用到的 LVGL 开关，其余的控件、布局和主题全部设为 0，这些代码就不会编进固件。使用方法是在板端 `lv_conf.h` 的最后一行（结尾的 `#endif` 之前）加上：

```c
#include "core/studio_lv_conf.h"
```

- LVGL 源文件的头文件搜索路径里也要有 `firmware` 目录。不加这一行，行为和以前完全一样。
- 文件用 `#undef` 加 `#define` 覆盖前面的设置。控件之间的依赖已经算进去，例如列表会同时打开按钮、文字、图片和弹性布局，键盘会打开按钮矩阵和输入框。
- LVGL 9.5 且 `LV_COLOR_DEPTH` 为 16 时，还会关掉软件渲染里用不到的像素格式：保留 RGB565（屏幕本身，以及 RGB565 和 RGB565 + A8 图片）和 ARGB8888（带透明度的对象、圆角进度条等要经过图层绘制），图片格式选了 RGB888 时保留 RGB888，其余的 XRGB8888、预乘 ARGB8888、L8、AL88、I1 关闭。其他色深的屏不改这些开关，A8 和字节交换的 RGB565 也不动。
- 页面里增删控件后这个文件会变，LVGL 需要整体重新编译一次。
- 自己的代码另外创建了 LVGL 对象时，在这一行之后把需要的开关重新设为 1。
- 主题全部关闭：生成的代码逐个对象设置样式，与编辑器预览一致，不依赖主题。相对布局在导出时已算成坐标，`LV_USE_FLEX` 和 `LV_USE_GRID` 只在列表、分页这类自带布局的控件需要时打开。
- 编辑器自己的预览、核对导出和模拟运行始终使用完整的 LVGL 库，不受这个文件影响。`native/firmware/lv_conf.h` 末尾在定义 `STUDIO_LV_CONF_TRIM` 时包含它，测试用这一点检查生成的代码在裁剪后的配置下仍能编译。

## 平台适配

`studio_port_t` 只描述平台，成员全部可选。只有一个主循环、不在中断里写数据时，`studio_start(host, NULL)` 即可。

```c
static const studio_port_t port = {
    .context = &board_ui,
    .lock = board_enter_critical,     /* 与 unlock 成对提供 */
    .unlock = board_exit_critical,
    .wake = notify_display_task,      /* 可选：有新数据或页面请求时唤醒 UI 任务 */
};
studio_status_t status = studio_start(host, &port);
```

1. `lock`、`unlock` 是一个很短的临界区，只保护数据点的最新值和页面请求队列，每次几条指令，不会跨越 LVGL 调用和存储读取，也不会嵌套。
   - 用关中断实现（裸机，或 RTOS 的 `taskENTER_CRITICAL`）：`studio_data_set`、`studio_data_set_text`、`studio_post` 可以在其他任务和中断里调用。
   - 用互斥量实现（POSIX、RTOS 互斥量）：可以在其他任务或线程里调用，不能在中断里调用。
   - 不提供：只能在调用 `studio_process` 的那个循环里调用。
2. `wake` 在写入方的上下文里调用（可能是中断），只做通知，不能直接调用 `studio_process`。
3. `is_ui_thread` 可选。提供后，在错误的线程里调用只属于 UI 线程的函数会返回 `STUDIO_WRONG_THREAD`。
4. 其余生成接口、注册的事件函数和 LVGL 调用都在 UI 线程里串行执行。启用动图后台预读时，读帧任务另可调用 `studio_asset_service`。
5. 在 UI 线程里启动，成功后再启动生产者。停止时先让生产者退出，再在 UI 线程里调用 `studio_stop()`。上下文与外接字库在此期间必须有效。
6. `on_confirm(context, page_id, widget_id)` 接收旧工程里“确认”按钮的页面和控件标识。新工程请给按钮填写 `event`。
7. `log` 可选，只在打开[诊断信息](#诊断信息)后使用：界面在 UI 线程里逐行报告出错原因。

### 接入示例

`examples/` 随每次导出生成，内容跟随工程，不在 `ui_sources.txt` 里：

| 文件 | 内容 |
|---|---|
| `app_example.c/.h` | 本工程每个事件一个处理函数和注册语句，每个数据点一行写入，页面切换的写法 |
| `port_baremetal.c` | 裸机：主循环里 `studio_process` + `lv_timer_handler`，关中断的临界区，中断里写数据 |
| `port_freertos.c` | FreeRTOS：UI 任务、任务通知唤醒、其他任务写数据，后台预读时另有读帧任务 |
| `port_posix.c` | Linux 等 POSIX 系统：互斥量、条件变量和一个生产者线程。配一块内存显示缓冲，是可以直接编译运行的完整程序 |
| `storage_stdio.c`、`storage_fatfs.c` | 选择“读入 RAM”的工程：读图片文件的三个函数 |
| `video_pump.c` | 有视频的工程：取帧循环 |
| `bridge.h`、`bridge_text.c`、`bridge_binary.c` | 开启[数据字典](#数据字典)的工程：把任意字节流接到数据点和事件上的文本行协议和 8 字节定长帧协议 |

示例可以复制到自己的目录里改，也可以只当说明书看。重新导出会覆盖 `examples/` 里的文件，所以不要在原地修改。

### 诊断信息

板子上出问题时，让界面自己说出原因。在页面属性里勾选“诊断信息”，工程里写作顶层的 `"diagnostics": true`，导出时 `core/studio_features.h` 定义 `STUDIO_DIAGNOSTICS`。没有勾选的工程不生成这个宏，日志代码、消息文本和计数器都不参与编译。`studio_port_t.log` 这个成员和 `studio_stats` 的声明始终存在，结构体布局不随开关变化。

- 已经导出的代码不必重新导出：给界面的所有源文件加编译选项 `-DSTUDIO_DIAGNOSTICS=1` 即可打开。勾选后导出的代码用 `-DSTUDIO_DIAGNOSTICS=0` 关闭。
- 打开后在 Cortex-M 上按 `-Os` 编译约多 4 KB 代码和 0.3 KB RAM。关闭时只剩 `studio_port_t` 里的一个指针（界面保存的每份端口各占一个指针的 RAM）和一个只返回 `false` 的 `studio_stats`。
- 导出目标不能单独设置，所有目标共用工程的这一项。
- `studio_port_t` 的新成员在末尾。用指定成员的写法初始化（示例和本文都是）不受影响；按位置逐个初始化并打开了 `-Wextra` 的旧代码需要在末尾补一个 `NULL`。

```c
static void board_log(void *context, studio_log_level_t level, const char *message)
{
    (void)context;
    board_uart_puts(message);      /* 一行英文文本，不带换行 */
    board_uart_puts("\r\n");
    if (level == STUDIO_LOG_FAULT) {
        __BKPT(0);                 /* 调试：停在这里，再让业务代码回到出错的调用 */
        /* 量产可以改成复位：NVIC_SystemReset(); */
    }
}

static const studio_port_t port = {
    .lock = board_enter_critical,
    .unlock = board_exit_critical,
    .log = board_log,
};
```

日志函数的约定：

1. 只在 UI 线程里、临界区之外调用，不会在其他任务或中断里调用。其他任务或中断里发生的事（`studio_data_set` 的值被拒绝、请求队列已满、读帧任务读取失败）当场只计数，由下一次 `studio_process` 报告。界面停止期间的调用由下一次 `studio_start` 报告。
2. 消息是固定的英文 ASCII 文本，带编号和数值，一次一行，不带换行，只在调用期间有效。生成的代码自己拼接数字，不使用 `printf`。
3. 留到下一次 `studio_process` 或 `studio_start` 才报告的内容最多保留 8 条：`studio_data_set`、`studio_data_set_text`、`studio_post`、`studio_page_index` 发现的问题，存储读取失败，以及别的线程里和界面停止期间的调用。其中连续重复的合并成一条，保留最新的数值并注明次数，例如 `data 5: value 300 outside 0..100 (12 times)`；次数记到 65535 为止，之后写作 `(65535 times or more)`。放不下的只计数，报告为 `3 more reports were lost`。其余的问题由 UI 线程里的函数当场报告，每次调用一行，不合并：这时在日志函数里打的断点正停在出错的调用里。
4. 日志函数里再调用界面的函数时，新的报告留到下一次 `studio_process`，不会递归。
5. 不提供 `log` 时计数照常进行，`studio_stats` 仍然可用。

四个级别，从重到轻：

| 级别 | 含义 | 例子 |
|---|---|---|
| `STUDIO_LOG_FAULT` | 业务代码违反了接口约定。消息以函数名开头，说明是哪个参数或哪条约定。函数照常返回原来的状态码，界面不会自行停机 | `studio_post: page 7 out of range`、`studio_process: called from the wrong thread` |
| `STUDIO_LOG_ERROR` | 环境出了问题：存储、内存、图片文件 | `page 3 build failed: out of memory at widget 12`、`asset read failed at offset 4096 size 512`、`asset file is from another export` |
| `STUDIO_LOG_WARN` | 数值或请求被拒绝或丢弃，读取失败后重试，界面继续运行 | `data 5: value 300 outside 0..100`、`request queue full: 2 dropped`、`asset read failed at offset 4096 size 512, trying again` |
| `STUDIO_LOG_INFO` | 运行记录 | `page 2 shown`、`stopped` |

报告为 `STUDIO_LOG_FAULT` 的情况：

- 编号越界：`studio_data_set`、`studio_data_set_text` 的数据点，`studio_on` 的事件，`studio_post` 的操作和页面。
- 类型不符：用 `studio_data_set` 写文本数据点，用 `studio_data_set_text` 写数值数据点。
- 必需的指针为空：`studio_start` 的 `host`，`studio_data_set_text` 的 `text`，`studio_page_index` 的 `id`，`studio_video_get` 和 `studio_stats` 的 `out`。
- 启动前或停止后调用 `studio_data_set`、`studio_data_set_text`、`studio_post`、`studio_process`、`studio_stop` 和视频函数，以及重复调用 `studio_start`。
- 在别的线程调用只属于 UI 线程的函数（需要提供 `is_ui_thread`）：`studio_start`、`studio_process`、`studio_stop`、`studio_current_page`、`studio_stack_size`、`studio_stats`、视频函数，以及运行期间的 `studio_on`、`studio_on_any`。端口没有 `lock` 时，在别的线程调用 `studio_data_set`、`studio_data_set_text`、`studio_post` 也算，这几个函数仍按原样执行并返回。
- 在事件处理函数或其他回调里调用 `studio_process`、`studio_stop` 和视频函数。
- `studio_start` 的端口不完整：`lock` 和 `unlock`、`asset_lock` 和 `asset_unlock` 没有成对，读图片的工程缺 `read_asset`，后台预读缺 `lock` 或 `asset_lock`。原生格式的图片用在大端 CPU 上也在这里报告。
- 视频帧的字节数与画面尺寸不符，或者 `pixels` 为空而字节数不是 0。

值超出数据点的范围、文本超长属于 `STUDIO_LOG_WARN`：业务可以把这项检查交给界面。`studio_post` 的三个内置数据操作由 `studio_data_set` 完成，消息里的函数名也是 `studio_data_set`。

开启了[数据字典](#数据字典)的工程，经名称、编号和文本到达的数据按同样的规则报告：

- `studio_data_set_from_text` 自己拒绝的值是 `STUDIO_LOG_WARN`，因为内容来自链路另一端，不是业务代码的错：文本不是数字（`data 5: text is not a number`）、数字超出 32 位（`data 5: number outside 32 bits`）、数据点不存在（`data 23: no such data point`，例如把 `studio_data_find` 没找到的结果直接传了进来）。它们和 `studio_data_set` 拒绝的值一样计入 `data_rejected`，也可以在其他任务或中断里发生，由下一次 `studio_process` 报告。
- 交给 `studio_data_set` 或 `studio_data_set_text` 之后才被拒绝的值（超出范围、文本超长、启动前或停止后写入）由它们报告和计数一次，消息里的函数名也是它们的。
- 只有空指针是 `STUDIO_LOG_FAULT`：`studio_data_set_from_text` 的 `text`，`studio_data_find` 的 `name`。
- 查找函数找不到时返回 `STUDIO_DATA_COUNT` 或 `NULL`，这是正常结果，不报告。
- 两个桥接示例自己丢弃标识或编号不存在的行和帧，以及发给文本数据点的定长帧，所以对端发来什么内容都不会报 `STUDIO_LOG_FAULT`。照着示例写自己的协议时也请先查找、再写入：把没找到的 `STUDIO_DATA_COUNT` 传给 `studio_data_set` 属于编号越界。

检查不出来的约定，仍然要靠接入代码保证：

- 没有提供 `is_ui_thread` 时的线程错误，以及界面停止期间在别的线程注册事件函数。
- `lock` 用互斥量实现时在中断里调用写入函数，`wake` 里调用 `studio_process`，临界区被嵌套或长时间占用。
- 指针指向的内容：没有结束符的文本、长度不足的视频帧、在事件处理函数返回后继续使用的 `event->text`。
- `host`、端口的 `context` 和外接字库在停止前被销毁，停止前没有让生产者退出。
- `studio_process` 和 `lv_timer_handler` 的调用顺序。

`studio_stats(&stats)` 在 UI 线程里读取本次 `studio_start` 以来的计数，停止后仍可读取。没有打开诊断时返回 `false`；`out` 为空或在别的线程调用时也返回 `false`。

| 成员 | 含义 |
|---|---|
| `data_accepted`、`data_rejected` | `studio_data_set` 和 `studio_data_set_text` 返回 `STUDIO_OK` 的次数，返回其他状态的次数 |
| `events` | 界面上报的事件数，含页面进入和离开，无论是否注册了处理函数 |
| `page_builds`、`page_build_failures` | 页面创建成功的次数，失败的次数 |
| `queue_peak`、`requests_dropped` | 请求队列里同时等待的最多请求数，因队列已满返回 `STUDIO_QUEUE_FULL` 的请求数 |
| `asset_reads`、`asset_retries`、`asset_failures` | `read_asset` 被调用的次数，关闭重开后再读的次数，最终失败的读取次数 |
| `longest_build_ms`、`longest_process_ms` | 最慢的一次页面创建，最慢的一次 `studio_process`，单位是 `lv_tick_get` 的毫秒 |
| `heap_peak` | `lv_init` 以来 LVGL 堆的最高占用字节数，取自 `lv_mem_monitor`。只有使用 LVGL 自带的分配器时才有，否则为 0 |

开启了[数据字典](#数据字典)的工程，`data_rejected` 还包括 `studio_data_set_from_text` 自己拒绝、没有交给 `studio_data_set` 或 `studio_data_set_text` 的值。

三个 `port_` 示例在勾选后各带一个 `port_log`。编辑器的独立模拟器只保留最近的几行（每行前加 `studio: `，合计不超过 384 字节），模拟进程结束时写到标准错误输出，排在退出原因后面。模拟进程意外退出时，编辑器在“固件进程已退出”的提示里显示退出原因和这几行；正常运行时不显示，也不影响模拟进程与编辑器之间的画面数据。逐页核对不输出日志。

## 可移植性

- **语言**：生成的代码是标准 C99，不使用匿名联合、`_Alignas`、`_Static_assert` 等 C11 特性，也不依赖编译器扩展。公开头文件可被 C++ 包含。
- **单文件编译**：`studio_ui_all.c` 依次包含 `ui_sources.txt` 里的全部源文件。不方便逐个添加文件的 IDE 只加这一个文件即可，两种方式二选一。
- **配置自检**：`core/studio_check.h` 在编译时核对 `lv_conf.h`。缺少界面需要的控件开关时直接报出开关的名字，例如 `LVGL Studio: this UI needs LV_USE_SLIDER 1 in lv_conf.h.`；图片读入 RAM 且使用 LVGL 自带内存池时，还会核对 `LV_MEM_SIZE` 放得下最大的一张图。定义 `STUDIO_NO_CONFIG_CHECK` 可跳过。
- **字节序**：内嵌图片按小端排列，大端目标在编译时或 `studio_start` 里报错。
- **已核对的编译器**：GCC、Clang、arm-none-eabi-gcc（Cortex-M4）和 TinyCC，均为 `-std=c99 -Wall -Wextra -Wpedantic -Werror` 零诊断。Keil（Arm Compiler）和 IAR 没有环境，未核对。

### LVGL 版本

工程里的 LVGL 版本决定按哪个大版本生成：选 8.4.0 的代码可用于 LVGL 8.3 和 8.4，选 9.5.0 的可用于 9.1 至 9.5。小版本之间的差异（字形回调、分页按钮、富文本和图表的函数改名等）集中在 `core/studio_lvgl.h`，生成的代码都经它包含 `lvgl.h`。

- 大版本不符时编译报错，需要在工程里改选版本后重新导出。
- 范围之外的小版本也会报错，定义 `STUDIO_LVGL_UNCHECKED` 后可以自行尝试，差异按最近的已核对版本处理。
- 已核对 8.3.11、8.4.0、9.1.0、9.2.2、9.3.0、9.4.0、9.5.0：全部样例工程能编译，运行检查通过。编辑器预览只与 8.4.0 和 9.5.0 逐像素一致，其他小版本上个别控件（分页、键盘、进度条等）的绘制与预览有少量像素差别，来自 LVGL 自身的改动。
- `core/studio_lv_conf.h` 在 LVGL 9 下始终保留 `LV_USE_BUTTONMATRIX`，用到富文本时保留 `LV_USE_OBSERVER`：9.1 和 9.4 在关闭它们时自身无法编译。

### 导出目标

同一份设计要用在多块板子上时，在页面属性的“导出目标…”里为每块板子加一行，工程里写作顶层的 `targets` 数组。导出时每个目标生成到所选目录下以名称命名的子目录，各是一份完整、独立的代码。没有目标的工程按原样导出到所选目录本身。

| 字段 | 含义 |
|---|---|
| `name` | 子目录名。小写字母或数字开头，只含小写字母、数字、下划线和连字符，最多 24 个字符 |
| `width`、`height` | 屏幕尺寸，缺省沿用工程 |
| `layout` | 尺寸与工程不同时如何处理布局。缺省 `scale` 按比例缩放，`keep` 保持原坐标 |
| `lvgl` | `8.4.0` 或 `9.5.0`，缺省沿用工程 |
| `imageFormat`、`imageAccess`、`imageSwap`、`imageCompression` | 图片格式、读取方式、换帧方式和压缩方式，缺省沿用工程 |
| `fontBpp` | 字库灰度，`4` 或 `8`，缺省沿用工程 |
| `colorDepth` | LVGL 9 支持 8、16、24 或 32 位。LVGL 8 支持 8、16 或 32 位，含静图、动图或视频时只支持 16 位。填写后 `core/studio_check.h` 在编译时核对 `LV_COLOR_DEPTH` |
| `swap16` | 只用于 LVGL 8 且 `LV_COLOR_16_SWAP` 为 1 的屏：图片按交换后的字节顺序导出。LVGL 9 的字节交换由显示驱动处理 |

- 按比例缩放时，位置和大小按宽、高各自的比例换算，相邻控件的边仍然对齐；字号、圆角和间距按两个比例中较小的一个。图片按新的控件尺寸重新采样。宽高比不同会改变控件的形状，导出后请在目标屏上看一遍。
- 工程有目标时，工具栏多出一个选择框，默认是“工程本身”。选中一个目标后，画布、预览、试运行、资源分析的 Flash 和 RAM 估算、逐页核对和独立模拟器都按这个目标的屏幕尺寸、布局、LVGL 版本、图片设置和字库灰度显示，导出前就能看到它的样子。页面属性里的“字库灰度”此时显示的是该目标的值；“诊断信息”和数据字典是整个工程的设置，所有目标相同。
- 查看目标时只读：不能移动、增删或修改控件，页面和工程设置、撤销和重做都不可用，状态栏提示“正在查看导出目标 <名称>，只读；切回“工程本身”后可编辑”。保存的仍是工程本身，导出的仍是全部目标。所选目标只是界面状态，不写入工程文件；它被删除、改名，或打开了别的工程时，自动回到工程本身。
- 逐页核对和独立模拟器在本机用 16 位色深运行，查看目标时不带 `colorDepth` 和 `swap16`：这两项只用来核对板子的 `lv_conf.h` 和决定图片的字节顺序，不改变画面。它们与目标的 LVGL 版本或图片不相容时，仍在导出时报错。设备 RAM 估算里的显示缓冲同样不取目标的 `colorDepth`，按资源分析“设备参数”里的显示色深计算；两者不同时，“设备 RAM”一页会写明。
- 逐页核对的结果只针对当时查看的对象。工程有目标时，结果开头写明是“工程本身”还是哪一个导出目标；切换查看的对象后需要重新核对。导出前的确认框引用的也是这一条结果。
- 最多 16 个目标。有目标时，所选目录里只能有各目标的子目录。某个目标导出失败时会指出它的名字，之前的目标已经写出。
- 命令行 `--export <工程> <目录>` 同样按目标导出。
- `studio-cli` 可以只导出其中几个目标，也可以对一个目标估算资源或逐页核对，见[命令行](../README.md#命令行)。

## 复现测试

先用与工程相同的 Qt 6 和 MinGW 构建两份预览库。在仓库根目录运行下列命令，确保 CMake、Qt 工具和 MinGW 已加入当前终端的 PATH。

```powershell
cmake -S native/export -B build/native-export-qt -G Ninja -DCMAKE_PREFIX_PATH="$PWD/runtime/native-deps" -DSTUDIO_TEST_FIRMWARE=ON
cmake --build build/native-export-qt
ctest --test-dir build/native-export-qt --parallel 2 --output-on-failure
```

主工程包含同一组 CTest。各平台默认开启固件检查，Qt 本身的 C++ 编译器和用于验证固件的 C 编译器可以分开指定。`studio_export` 在构建目录中生成双版样例。两项 `studio_runtime*_compile` 使用 GCC 或 Clang 分别链接同版预览静态库。两项 `studio_runtime*` 启动独立的 C 测试程序。CTest 自动处理依赖，可以单独用 `-R studio_runtime84` 复现一组。

通过 `-R studio_sequence` 可单独验证动图。测试用 Qt 的 GIF 插件解码内置三色 GIF89a，并以不同的播放间隔共享同一段像素。两版的每个生成 C 文件都以 C99 和 `-Wall -Wextra -Wpedantic -Werror` 编译，检查静图及动图逐像素数据、切帧时刻、循环、回调延迟和界面重建。

默认从 `build/native-preview-qt84/lib/liblvgl.a`、`build/native-preview-qt95/lvgl/lib/liblvgl.a` 及 `runtime/lvgl-8.4.0`、`runtime/lvgl-9.5.0` 读取。异地构建可设置 `STUDIO_PREVIEW_BUILD_ROOT`、`STUDIO_LVGL_ROOT` 和 `STUDIO_TEST_CC`。两版库的文件名或目录不同，可单独指定 `STUDIO_LVGL84_ARCHIVE` 和 `STUDIO_LVGL95_ARCHIVE`。已有构建缓存若曾关闭检查，请在配置时添加 `-DSTUDIO_TEST_FIRMWARE=ON`。若只开发导出器且本机缺少 SDK，可显式关闭 `STUDIO_TEST_FIRMWARE`，此时只运行生成测试。

通过 `-R studio_video` 可单独验证视频接口。测试以占位媒体和人工生成的解码帧检查封面、控件关联、原始缓冲复用、错误线程、陈旧帧拒绝、跨页面返回和独立控件销毁。两版均覆盖 RGB565 与透明帧的反复切换。9.5 另检查原生格式下海报和视频低位颜色保真。媒体文件本身是否可解码需要在对应播放平台检查。

通过 `-R studio_glyphs` 可单独验证 4 位字库。`studio_export` 另外生成一份 `fontBpp` 为 4 的样例（`generated-fixtures-font4`）。测试程序经导出的回调读取每个字形，再把同一份字节交给 LVGL 自带的 4 位字体引擎，逐页逐像素比较两者画出的画面，并与按级别 × 17 展开成每像素一字节的参照比较。显示缓冲只有 5 行，字形被切成多段绘制。

通过 `-R studio_all` 可单独验证诊断信息、数据字典和 4 位字库同时开启的导出。`studio_data_export` 另外生成一份三项全开的样例（`data-fixtures-all`，数据字典样例的工程加上 `diagnostics` 和 `fontBpp` 为 4），并核对它与只开数据字典的导出相比，只有 `core/studio_features.h`、三个 `port_` 示例和字库文件不同。两项 `studio_all*` 按源文件清单编译、链接并运行 `dictionary_check.c`，两项 `studio_all_single*` 把单文件 `studio_ui_all.c` 和两个桥接示例一起编译、链接并运行同一个检查程序。这份导出里检查程序多跑一段：字典拒绝的值在日志里的级别和计数、桥接示例收到未知编号和文本数据点的帧时不报 `STUDIO_LOG_FAULT`，以及用导出的字库把页面画出来。

## 离线逐页验证

`verify_main.c` 是桌面验证程序的入口，无需 Qt 和预览进程。它链接导出的 C 文件与同版静态库，创建 RGB565 显示器并写出无文件头、行优先的 RGBA8888 数据。每个像素四字节，透明度恒为 255，文件长度为工程宽乘高乘 4。

以 MinGW 和 8.4 为例，假设当前工作目录为仓库根目录，样例已生成。

```powershell
$ui = "build/native-export-qt/generated-fixtures/8.4.0/firmware"
$sources = Get-Content -LiteralPath "$ui/ui_sources.txt" | ForEach-Object { Join-Path $ui $_ }
gcc -std=c99 -Wall -Wextra -Wpedantic -Werror -O1 -municode -DLV_CONF_INCLUDE_SIMPLE -DLV_LVGL_H_INCLUDE_SIMPLE -DLV_KCONFIG_IGNORE -DPREVIEW_LVGL8=1 -Inative/firmware -isystem runtime/lvgl-8.4.0 "-I$ui" native/firmware/hosts/verify_main.c @sources build/native-preview-qt84/lib/liblvgl.a -o build/native-export-qt/verify84.exe
& build/native-export-qt/verify84.exe build/native-export-qt/frame.rgba 88 1 -
& build/native-export-qt/verify84.exe build/native-export-qt/detail.rgba 88 1 - 1
```

切换到 9.5 时，将版本目录改为 `9.5.0`，去掉 `-DPREVIEW_LVGL8=1`，链接 `build/native-preview-qt95/lvgl/lib/liblvgl.a`。输出路径后的三个参数依次为温度、告警和门开，缺省或 `-` 表示未收到数据。可在三个样本参数后再加一个从 0 开始的页面索引。省略该索引时采集起始页，指定时先投递样本，再用 `STUDIO_REPLACE` 切到对应页面。可重复运行同一个可执行文件逐页输出。退出码 0 表示成功，1 至 5 分别表示参数个数错误、显示初始化失败、UI 初始化失败、样本或分页请求失败、首帧或写文件失败。

编辑器用 `check.exe --batch 88 1 -` 一次启动，标准输入逐行发送页面索引和 LF 换行符。每次读取标准输出的 `FRAME <索引>` 行，紧接着读取宽 × 高 × 4 字节原始 RGBA 数据，核对完成后再发下一页。关闭输入后程序退出。每页都会重新创建显示设备、图像缓冲、页面栈和输入队列。整个流程只编译一次，另一个独立预览进程使用同一份工程和模拟数据快照，逐页比对首帧。动图核对第一帧，视频核对封面。

## 已测范围与限制

- 两套真实 LVGL 库下验证了初始隐藏与首个有效样本、整数温度和中文多字号字形、确认回调、过期点击、父页复用、页面淘汰与重建、栈及队列容量、裸机启停、模拟 RTOS 锁和错误线程拦截。导出测试覆盖了模拟数据隔离、手改保护、无关文件与缺失字体。
- 双版测试遍历样例工程的控件，检查实际控件类型、表格与曲线数据、组件实例位置和覆盖值、图片内存复用及下拉弹窗关闭。逐页首帧检查不会重放整个业务流程。
- 4 位字库在 8.3.11、8.4.0、9.1.0、9.2.2、9.3.0、9.4.0 和 9.5.0 的软件渲染下，与 LVGL 自带的 4 位字体引擎用同一份字节逐像素对比过，包括奇数宽度的字形和字库的最后一个字形。GPU 绘制单元没有环境，未实测。
- 数据字典在两套真实 LVGL 库下验证了按标识和编号查找全部数据点、文本写入的接受与拒绝范围，以及两个桥接示例的收发、错误行、超长行和损坏帧。桥接示例没有接过真实的 HTTP、BLE 或串口链路，事件也没有固定编号。
- 诊断信息、数据字典和 4 位字库同时开启的导出在两套真实 LVGL 库下按源文件清单和单文件两种方式严格编译、链接并运行过。诊断信息单独的检查（各级别的消息、计数、存储读取失败和重试）用的是只开诊断信息的样例。
- 物理 LCD 字节序、板级显示缓冲、实际 RTOS 抢占和中断、内存耗尽及长时间运行仍需目标板测试。当前示例不覆盖旧版全部控件、业务流程或全自动固件目录同步。

## 状态映射

在控件的「数据」中打开「状态映射…」，用整数或开关数据点驱动外观。每张表按升序填写 1 至 32 个互不重叠的闭区间。未收到数据或没有命中时恢复设计值。相同的表共享 Flash，最多 256 张。

- 文字表用 textSignal 和 textMap，不能同时指定显示格式和小数位。颜色表用 colorSignal 和 colorMap，每行至少填一种颜色，LED 只支持前景色。
- 多帧图绑定 frameSignal 后不自动播放，帧从 0 开始，越界显示首帧。解除绑定后恢复原有间隔。外部存储上的指定帧在 UI 线程同步读取。
- 支持事件的控件（列表除外）绑定 enabledSignal，0 表示半透明并停止响应，非 0 恢复。按下期间禁用会取消本次触摸。
- 例如在按钮上设置 `"textSignal":"door","textMap":[{"from":1,"to":1,"text":"门已打开"}]`，固件写入 `studio_data_set(STUDIO_DATA_DOOR, 1)` 后由 UI 线程执行 `studio_process()`。

## 按需列表

列表的 textSignal 可以绑定 rows 数据点，例如 [播放列表示例](../examples/data-bindings.json) 中的 tracks。max 是总行数上限，length 是一行的 UTF-8 字节上限（1 至 1024，不含结尾的零），chars 填运行时可能出现的非 ASCII 字符。每条设计文字也须在上限内。实时数据输入的是行数。试运行和独立模拟器用“第 n 行”演示，固件及逐页核对在注册数据源并写入行数前使用设计文字。

~~~c
#include "studio_ui.h"
#include <stdio.h>

static bool title_at(void *context, uint32_t index, char *text, size_t capacity) {
    (void)context;
    int n = snprintf(text, capacity, "曲目 %lu", (unsigned long)index + 1);
    return n >= 0 && (size_t)n < capacity;
}

void attach_tracks(void) {
    /* 在 studio_start 成功后，从 UI 线程调用。 */
    studio_rows_source(STUDIO_DATA_TRACKS, title_at, NULL);
    studio_data_set(STUDIO_DATA_TRACKS, 900);
}
~~~

取行和选中事件都用从 0 开始的全局序号。回调只复制一行，不能阻塞或重入页面处理。缓存未就绪时返回 false 让该行留空，收到数据后再次写入总行数，行数不变也会刷新。连续写入在下一次 studio_process 合并。回调注册跨 studio_stop 保留，释放上下文前用 NULL 注销。

列表只为可视区域及两行余量创建对象。内存估算包括这些行的文本缓冲，不包括业务缓存。使用默认字体时行距为字形行高加 12 像素。8.4 的默认 16 位坐标允许的最大行数为 32767 除以行距向下取整，16 像素字号为 910 行。9.5 使用 32 位坐标。换字体或自定义主题时实际行距可能变化，运行时会按实际行距限制滚动范围。

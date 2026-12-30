# LVGL 原生固件导出与离线验证

## 交付内容

编辑器调用 `studio::exportFirmware(project, outputDir, &error)`，将工程格式 1 的起始页、布局、数据绑定和按钮动作生成到独立目录。目标为 LVGL 8.4.0 或 9.5.0。模拟数据、画布可见状态和编辑器工作台布局不参与导出。

将整个 `firmware/` 复制到固件工程的独立 UI 目录，保留子目录。把它加入头文件搜索路径，按 `ui_sources.txt` 的相对路径逐项加入 C11 编译。固件仍通过 `studio_ui.h` 调用公开 API。升级旧导出时从 IDE 和构建列表中移除旧的单文件 `studio_ui.c`，防止重复定义。工程必须提供匹配的 `lvgl.h`，并在 `lv_conf.h` 开启所用控件和 UTF-8 支持。

| 目录 | 用途 |
|---|---|
| `core/` | 生命周期、消息队列、页面栈、可选视频接口及私有数据结构 |
| `pages/` | 每页单独一份 `studio_page_*.c`，另有页号和注册表。普通小写 ID 可从文件名直接识别，中文、长 ID 等用稳定摘要映射，原始 ID 仍供 `studio_page_index` 查询。UTF-8 超过 4095 字节的文本会写入 `studio_text.c`，跨页相同内容共用一份只读数据。首次出现该文件时，手动管理源文件的工程需将它加入编译 |
| `components/` | 共享控件构造和页面创建函数。组件实例的坐标与属性在导出时展开 |
| `bindings/`、`events/` | 样本分发、可见性、动态文字和按钮回调。无按钮时不生成按钮回调文件 |
| `assets/images/`、`assets/animations/` | 按像素内容去重，同一素材的所有帧共用连续数据，文件名与内容相关。选择“读入 RAM”的工程改为交付 `assets/studio_assets.bin`，见[不能直接寻址的外部 Flash](#sd-卡和不能直接寻址的外部-flash) |
| `assets/fonts/` | 每个字号一份字形文件，集中查找和分发，不含完整 TTF/OTF |
| `port/` | 平台回调声明及只读资源段配置，业务、任务和同步实现留在导出目录之外 |

CMake 工程可引用生成的清单。以下示例假定已有目标 `app`，目标已经配置 LVGL。

```cmake
include(firmware/ui_sources.cmake)
target_sources(app PRIVATE ${STUDIO_UI_SOURCES})
target_include_directories(app PRIVATE ${STUDIO_UI_INCLUDE_DIR})
target_compile_features(app PRIVATE c_std_11)
```

`更新清单.md` 列出新增、修改、未变、移除项。`.studio-export.json` 记录上次交付摘要。两项留在导出目录，均无需加入固件。再次导出时只写变化或缺失的文件，过期项须在旧清单中且内容未手改。业务文件放在独立目录。

导出中断后，重新选择同一目录导出即可继续。编辑器在目录锁内检查 `.studio-export.pending` 的前后两份交付记录，最后一份清单尚未发布时先恢复上次交付，清单已发布时保留新版并清理备份。请勿修改或删除事务目录。旧版遗留的 `.part` 文件仅在对应的临时目录、完整清单和摘要都可核实时自动恢复。检测到文件手改、未知文件、链接或无法核实的交付记录时会停止并提示核对。

强制退出也可能在准备文件或清理备份时留下 `.studio-<32 位十六进制数>` 目录。下次导出到同一目录时，即使没有文件变化，编辑器也会按事务记录或已知交付摘要回收可核实的副本。新版本将写入中的文件单独标记，重新导出相同内容时可以按字节核对并清理未写完的部分。无法确认归属、被手改或含链接的残留会保留在原处，不会覆盖当前固件，也不会阻止下一次导出。

导出器在 Qt GUI 环境下按字号收集项目文字和数据绑定所需的字符（格式文字、数字、小数点，文本数据点另加 ASCII 可见字符和 `chars` 中列出的字符），用与预览相同的栅格化函数生成 A8 字形。默认读取应用旁的 `fonts/SourceHanSansSC-Regular.otf`，对应许可证写在 C 文件里。也可以用第四个参数指定字体文件，缺字会报告码点和字号。固件运行时直接读取常量字形，无需字体文件或 Qt。可选的 `studio_port_t.font` 允许固件按像素字号提供另一套字库，返回空指针时仍使用导出的子集。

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

重复图片在不同页面和实例间共享同一份常量像素。LVGL 9.5 普通工程默认使用 BGRA8888，保留原始 8 位颜色通道。LVGL 8.4 和标有 `"example": "album"` 的影集默认启用 RGB565 优化。工程顶层可设置 `"imageStorage": "rgb565"` 主动开启，或 `"imageStorage": "native"` 恢复原生格式。该选择同时控制图片、序列和常规视频接口的保存格式。

启用优化后，控件透明度为 255，且每帧全部像素的 Alpha 均为 255 时，两版都直接读取小端 RGB565 常量，每像素 2 字节。颜色精度与编辑器的 RGB565 预览一致。若 9.5 影集需要输出至更高色深的设备，可将 `imageStorage` 设为 `native`。

控件或任意一帧存在透明度时，整张图片或整段动画保留透明通道。8.4 使用小端 RGB565 加逐像素透明度字节，每像素 3 字节，需要 `LV_COLOR_DEPTH=16` 和 `LV_COLOR_16_SWAP=0`。9.5 使用 BGRA 字节顺序的 ARGB8888，每像素 4 字节。请开启用到的图像格式绘制支持。每个活动图片控件只保留描述符，像素在生成的常量数组里。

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
| `assets/studio_assets.bin` | 全部图片、动图和视频封面的像素，格式和去重方式与常量数组相同。开头 16 字节依次是 `LVSTUDIO`、小端的文件长度和 4 字节像素摘要，其后每份素材按 4 字节对齐 |
| `assets/studio_assets.h` | 文件长度 `STUDIO_ASSET_BYTES`、文件头 `STUDIO_ASSET_HEADER` 和各素材的偏移声明 |
| `assets/studio_assets.c` | 各素材在文件里的偏移，已列入 `ui_sources.txt` |

这样片内 Flash 只需容纳生成的代码、字库和页面数据，编辑器的资源面板会把“Flash”和“图片文件”分开统计。

接入时把 `studio_assets.bin` 原样放到 SD 卡或写入外部存储，并在 `studio_port_t` 里提供 `read_asset(context, offset, buffer, size)`。这个回调只出现在选择“读入 RAM”的工程里，由 UI 任务同步调用，把文件内 `offset` 起的 `size` 字节读到 `buffer`，成功返回 `true`。

- `studio_start` 先读文件头并与 `STUDIO_ASSET_HEADER` 比较。没有提供回调、读取失败或存储里是另一次导出的文件时返回 `STUDIO_INVALID`。重新导出后清单把 `studio_assets.bin` 标为“更新”时，需要重新写入存储。
- 创建页面时，每个图片控件从 LVGL 堆申请一块内存，读入整张静图、视频封面或动图的第一帧，控件删除时归还。保留的父页继续占用它的像素，切页时新旧两页同时存在。同一素材被多个控件使用时各读一份。
- 同步读取时，每个动图常驻一帧。每次换帧临时申请一帧，全部读取成功后才替换画面。若分配失败、只读到一部分或设备返回错误，保留上一幅完整画面，下次定时再读。多个动图串行换帧，RAM 峰值按当前页最大的单帧临时缓冲估算。
- RAM 紧张的板子可在页面属性的“换帧方式”里选“原地读取”（工程里为 `"imageSwap": "inplace"`，生成的代码定义 `STUDIO_IMAGE_INPLACE`）。换帧和恢复视频封面时直接读进正在显示的缓冲，不申请临时内存，也不多一次拷贝，“设备 RAM”页的峰值随之减去这块临时缓冲。代价是读取失败或只读到一部分时，画面可能短暂出现半帧，动图在下一次定时重读，视频封面在下一次显示时重读。默认的“先读完再替换”不会花屏。
- 创建页面时读取或申请内存失败，导航返回 `STUDIO_BUILD_FAILED`，原页面保持不变。

接入模板 `port/studio_app_template.c` 首次读取时打开文件，可用 `STUDIO_APP_ASSET_CHUNK` 限制单次读取长度。读取失败会关闭并重新打开再试一次。每次打开都重新核对文件头，以便识别换卡后不同版本的资源。启动校验或首页创建失败会关闭本次句柄，可更换文件后直接重试。正常运行时保持文件打开，直到 `studio_app_stop` 成功。若工程已有手写适配，请同步更新其中的打开、校验和失败清理逻辑。

| 取值 | 读取方式 | 需要做的事 |
|---|---|---|
| `0` | 自己的驱动 | 补全 `board_asset_open`、`board_asset_read`、`board_asset_close` 三个函数 |
| `1` | C 标准库文件接口 | 设置文件路径 `STUDIO_APP_ASSET_PATH` |
| `2` | FatFs | 设置文件路径，工程里需已挂载文件系统 |

读取在 UI 任务里同步进行。一张静图读一次，动图每帧读一次，单次长度是一帧的字节数。存储越慢，带动图的页面响应越慢，可以缩小动图尺寸、减少帧数，或改用下面的后台预读。

#### 动图后台预读

`"imageAccess": "readahead"` 且工程里有动图时，生成的代码定义 `STUDIO_FRAME_READAHEAD`，`studio_port_t` 多一个可选回调 `asset_pending`，`studio_ui.h` 多一个函数 `studio_asset_service`。没有动图的工程与 `"read"` 完全相同。

- 首屏完整创建后才通知后台任务。每个动图常驻两帧，一帧显示，另一帧用于预读。换帧时 UI 任务只交换指针，设备 RAM 估算已计入这两帧。
- UI 任务需要下一帧时调用 `asset_pending`，这个回调应唤醒读帧任务后立即返回。读帧任务被唤醒后循环调用 `studio_asset_service()`，直到它返回 `false`。每次调用最多读一帧，读取期间不持有 `lock`。
- 同一时刻只有一帧在读。多个动图轮流使用读帧任务，没轮到的每 10 毫秒再问一次，可用 `STUDIO_AHEAD_POLL_MS` 调整。
- `read_asset` 会被 UI 任务（创建页面、恢复视频封面）和读帧任务调用，两者要用一把独立的互斥量串行。不要用 `lock`，它只保护请求队列，持有时间必须很短。
- 读取慢于帧间隔时，迟到的帧一到就显示，随后按经过的时间跳帧。读取失败时保留屏幕上的一帧并重新请求。
- 页面在读取途中被释放时，这块内存留给读帧任务写完，由 UI 任务在下一次 `studio_process` 归还。读帧任务正在读取时 `studio_stop` 返回 `STUDIO_BUSY`，稍后再调用一次即可。
- 提供了 `asset_pending` 却没有 `lock`、`unlock` 和 `is_ui_thread` 时 `studio_start` 返回 `STUDIO_INVALID`。不提供 `asset_pending` 时退回同步读取，常驻一帧，换帧时临时申请一帧。

接入模板里对应的开关是 `STUDIO_APP_ASSET_TASK`，设为 1 并同时打开 `STUDIO_APP_USE_TASKS` 后，补全 `board_asset_lock`、`board_asset_unlock`、`app_asset_pending` 三个函数，再建一个任务，在被唤醒后调用 `studio_app_read_frames()`。独立模拟器和逐页核对没有读帧任务，走的是逐帧读取的路径。

编辑器“设备 RAM”页会把读入的像素计入 LVGL 堆，请按其中的堆峰值配置 `LV_MEM_SIZE` 或自定义分配器并留出余量。独立模拟器和逐页核对运行的是同一份读取代码：模拟器把这份文件编入自身，逐页核对从导出目录读取。

### 视频封面与板端播放

每页最多关联一个视频区域。工程中的 `videoId` 指向媒体 ID，`pixels` 是封面。生成器仅输出 LVGL 界面、封面和已使用的 ID，文件名与时长单独列在 `更新清单.md`。源 MP4、文件系统和解码器由固件提供。没有播放服务时，画面会一直显示封面。

仅有视频引用的工程定义 `STUDIO_HAS_VIDEO` 和以下接口。平台回调结构与普通工程一致。

- UI 任务在 `studio_process()` 后调用 `studio_video_get(&video)`。成功时获得不可变的 `id`、播放标识 `token`、目标尺寸 `width` 和 `height`，以及 `frame_bytes`。当前没有可见视频时返回 `STUDIO_INVALID`。应按 token 启停解码任务，解码结果保留接收请求时的 token。
- 将已解码帧通过板端队列交还 UI 任务。UI 任务在 LVGL 回调之外调用 `studio_video_frame(token, pixels, bytes)`。8.4 每像素 3 字节，低位在前的 RGB565 后跟透明度。9.5 每像素 4 字节，依次为蓝、绿、红、透明度。各行紧密排列，不透明视频的透明度填 255。
- 若解码器直接提供不透明的小端 RGB565，可用 `studio_video_frame_rgb565(token, pixels, width * height * 2)`。两行之间无填充。该入口只接收每像素 2 字节的图像。`studio_video_get` 的 `frame_bytes` 始终描述原有的 `studio_video_frame` 输入格式。
- 启用优化后，原接口收到全不透明画面且控件透明度为 255 时，也会直接写入每像素 2 字节的保存缓冲。带透明度时按原格式保存。两个接口都同步复制，函数返回后可归还解码器缓冲。相同格式重用原缓冲，切换格式时调用 LVGL 的内存重分配接口，这一过程的临时内存开销取决于分配器。内存不足会返回 `STUDIO_BUILD_FAILED`。长度错误返回 `STUDIO_INVALID`。旧 token 的延迟帧会返回 `STUDIO_STALE`，应丢弃。
- 以 640 × 360 的不透明视频为例，UI 保留的单帧像素为 460,800 字节。8.4 采用带透明度格式时为 691,200 字节，9.5 为 921,600 字节。此处不含板端解码器、输入队列、显示缓冲或其他 LVGL 分配。
- 图片读入 RAM 时，不大于封面的帧复用封面缓冲，更大的帧另行分配。若封面缓冲正用于显示，恢复时先把封面完整读到临时缓冲，随后再替换画面，选了“原地读取”时直接读回原缓冲。
- 压入新页面时，先恢复当前页的视频封面，再创建新页面，两者的内存峰值不叠加。新页面创建失败时当前页保持不变，但视频已回到封面，旧 token 失效，重新查询后可继续播放。
- 显式传入 `NULL, 0` 恢复封面。成功后旧 token 失效。内存不足或读取失败返回 `STUDIO_BUILD_FAILED`，画面保持最后一帧完整内容，可用原 token 重试。隐藏或离开页面时即使封面恢复失败，旧 token 也会失效，控件重新显示或返回该页面时会再读一次封面。重新进入后应重新查询 token。若需停留在封面，板端应等待下一次播放请求再启动解码。

导出时，`更新清单.md` 会给出可直接接入 UI 任务的 `pump_video()` 示例。平台负责实现 `board_select`、`board_take_frame` 和 `board_release`，把请求按值送往解码任务，并在收到解码结果后传回原 token。不要从解码线程调用 LVGL。

## 数据点、绑定和事件

生成的运行时分四层，业务代码只和前两层打交道：

```
业务层（通信、传感器、设备控制）
   │ 数据更新 studio_data_set            ▲ 用户意图 on_event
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

工程顶层的 `data` 数组定义数据点，编辑器在“管理数据点…”里维护。`temperature`（整数）、`alarm`、`door`（开关）三个内置数据点始终存在，编号 0、1、2，其后按工程里的顺序编号。

|字段|含义|
|---|---|
|`id`|小写字母开头，只含小写字母、数字和下划线，最多 24 个字符。导出为 `STUDIO_DATA_<ID>`|
|`type`|`int`、`bool` 或 `text`|
|`min`、`max`|整数的取值范围，缺省 0 至 100|
|`length`|文本最多容纳的 UTF-8 字节数，1 至 120，缺省 31|
|`chars`|文本除 ASCII 外还会出现的字符，用于生成字库|

数据点表是常量，放在 Flash。RAM 里每个数据点只有一个 4 字节的最新值和 1 字节状态，文本另占 `length + 1` 字节。

- `studio_data_set(id, value)` 和 `studio_data_set_text(id, text)` 可由任何任务调用。类型不符、超出范围、文本过长时返回 `STUDIO_INVALID`，界面不变。
- 写入只更新最新值并置脏，下一次 `studio_process()` 统一刷新。两次处理之间写多少次都只刷新一次，写入和已有值相同时什么也不做。数据不进队列，这两个函数不会返回 `STUDIO_QUEUE_FULL`。
- `studio_post(STUDIO_TEMPERATURE / STUDIO_ALARM / STUDIO_DOOR, value)` 仍可使用，等同于写对应的内置数据点。
- 数据点第一次写入前，绑定它的控件保持设计状态。`studio_stop()` 会清空所有数据点。

### 绑定

控件用三个属性绑定数据点，导出器为每页生成一张常量绑定表（每项 16 字节）：

|属性|可绑定的数据点|作用|
|---|---|---|
|`visibleSignal`|开关、整数|非零显示，零隐藏。所有控件可用|
|`textSignal`|整数、文本|标签、按钮、色块显示数据。`textFormat` 用 `{}` 标出数值位置，例如 `{} km/h`；`textDecimals` 为 1 至 3 时按定点数显示，235 显示为 23.5|
|`valueSignal`|整数、开关|写入进度条、滑块、圆弧、指示灯、数字输入框的数值，开关和复选框的状态，下拉框和滚轮的选中项|

- 页面创建时先按设计建好控件，再把数据中心已有的值写一遍，所以新页面第一帧就是最新数据。
- 之后只刷新栈顶页面。保留在内存里的父页不随数据刷新，返回时整页按最新值补一次。
- 仪表和刻度盘的指针、列表、表格和图表暂不支持 `valueSignal`，仍使用设计初值。

### 操作事件

给按钮、滑块、圆弧、开关、复选框、数字输入框、下拉框、滚轮、列表或输入框填写 `event`（命名规则同数据点），导出为 `STUDIO_EVENT_<名称>`，多个控件可以共用一个事件。用户操作时在 UI 任务里调用 `studio_port_t.on_event`：

```c
static void on_event(void *context, const studio_event_t *event)
{
    switch (event->id) {
    case STUDIO_EVENT_VOLUME:        /* 滑块：event->value 是数值，拖动中 event->held 为 true */
        if (!event->held) audio_request_volume(event->value);
        break;
    case STUDIO_EVENT_NAME_ENTERED:  /* 输入框提交：event->text 只在回调期间有效 */
        settings_copy_name(event->text);
        break;
    default:
        break;
    }
}
```

- 回调在 LVGL 处理触摸的过程中执行，把事件转交给业务后立即返回。回调里可以调用 `studio_data_set` 和 `studio_post`，`studio_process`、`studio_stop` 会返回 `STUDIO_BUSY`。
- 事件只有 ID 和数值，没有动态订阅，也不携带控件指针。隐藏的控件和不在栈顶的页面不上报。
- 列表上报选中行号，下拉框和滚轮上报选中项序号，开关和复选框上报 0 或 1，输入框在提交（键盘确认）时上报文本和字节数，按钮上报 0。
- 带页面跳转的按钮先上报事件，跳转仍排到下一次 `studio_process()`。原有的 `on_confirm` 不变。

### 双向控件

同时绑定 `valueSignal` 和 `event` 的控件按下面的规则工作，界面和业务不会互相追逐：

1. 用户操作只上报意图。控件先显示用户设置的值，其他绑定同一数据点的控件仍显示数据中心的值。
2. 业务层确认后调用 `studio_data_set` 写回，所有绑定控件一起更新。业务层拒绝时把原值再写一次，被操作的控件会回到原值。
3. 数据驱动的刷新不触发事件。
4. 用户按住控件期间到达的数据先不覆盖它，松手并上报最终值后再写入。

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
    uint16_t page = studio_page_index("detail");
    if (page == STUDIO_PAGE_INVALID) return STUDIO_INVALID;
    return studio_post(STUDIO_PUSH, page);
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

## RTOS 适配

在平台适配层填充 `studio_port_t` 后传给 `studio_start`。下面的回调由固件提供。具体函数签名见生成头文件。

```c
const studio_port_t port = {
    .context = &board_ui,
    .lock = queue_lock,
    .unlock = queue_unlock,
    .is_ui_thread = is_display_task,
    .wake = notify_display_task,
    .on_confirm = enqueue_confirmation,
    .on_event = enqueue_user_event  /* 工程里有操作事件时才有这个成员 */
};
studio_status_t status = studio_start(host, &port);
```

1. 在 UI 任务中启动，成功后再启动生产者。停止时先让生产者退出，再在 UI 任务中调用 `studio_stop()`。上下文与外接字库在此期间必须有效。
2. 线程边界：业务任务只能调用 `studio_data_set`、`studio_data_set_text`、`studio_post` 和只读的 `studio_page_index`（启用动图后台预读时，读帧任务另可调用 `studio_asset_service`）。中断处理程序应先通过平台机制中转。其余生成接口、所有回调和 LVGL 调用均由 UI 任务串行执行。
3. `lock`、`unlock` 和 `is_ui_thread` 要一起提供。锁只保护数据点的最新值和页面请求队列，每次只持有几条指令的时间，不能包住 LVGL 调用。可选的 `wake` 在解锁后通知 UI 任务，不能直接递归调用 `studio_process`。
4. `on_confirm(context, page_id, widget_id)` 在 UI 任务中接收页面和控件标识。固件可将标识转发给业务任务并立即返回是否接收。缺少处理器或返回假时，UI 任务会收到 `STUDIO_EVENT_REJECTED`。最终界面状态由固件后续投递的数据决定。

## 复现测试

先用与工程相同的 Qt 6 和 MinGW 构建两份预览库。在仓库根目录运行下列命令，确保 CMake、Qt 工具和 MinGW 已加入当前终端的 PATH。

```powershell
cmake -S native/export -B build/native-export-qt -G Ninja -DCMAKE_PREFIX_PATH="$PWD/runtime/native-deps" -DSTUDIO_TEST_FIRMWARE=ON
cmake --build build/native-export-qt
ctest --test-dir build/native-export-qt --parallel 2 --output-on-failure
```

主工程包含同一组 CTest。各平台默认开启固件检查，Qt 本身的 C++ 编译器和用于验证固件的 C 编译器可以分开指定。`studio_export` 在构建目录中生成双版样例。两项 `studio_runtime*_compile` 使用 GCC 或 Clang 分别链接同版预览静态库。两项 `studio_runtime*` 启动独立的 C 测试程序。CTest 自动处理依赖，可以单独用 `-R studio_runtime84` 复现一组。

通过 `-R studio_sequence` 可单独验证动图。测试用 Qt 的 GIF 插件解码内置三色 GIF89a，并以不同的播放间隔共享同一段像素。两版的每个生成 C 文件都以 C11 和 `-Wall -Wextra -Wpedantic -Werror` 编译，检查静图及动图逐像素数据、切帧时刻、循环、回调延迟和界面重建。

默认从 `build/native-preview-qt84/lib/liblvgl.a`、`build/native-preview-qt95/lvgl/lib/liblvgl.a` 及 `runtime/lvgl-8.4.0`、`runtime/lvgl-9.5.0` 读取。异地构建可设置 `STUDIO_PREVIEW_BUILD_ROOT`、`STUDIO_LVGL_ROOT` 和 `STUDIO_TEST_CC`。两版库的文件名或目录不同，可单独指定 `STUDIO_LVGL84_ARCHIVE` 和 `STUDIO_LVGL95_ARCHIVE`。已有构建缓存若曾关闭检查，请在配置时添加 `-DSTUDIO_TEST_FIRMWARE=ON`。若只开发导出器且本机缺少 SDK，可显式关闭 `STUDIO_TEST_FIRMWARE`，此时只运行生成测试。

通过 `-R studio_video` 可单独验证视频接口。测试以占位媒体和人工生成的解码帧检查封面、控件关联、原始缓冲复用、错误线程、陈旧帧拒绝、跨页面返回和独立控件销毁。两版均覆盖 RGB565 与透明帧的反复切换。9.5 另检查原生格式下海报和视频低位颜色保真。媒体文件本身是否可解码需要在对应播放平台检查。

## 离线逐页验证

`verify_main.c` 是桌面验证程序的入口，无需 Qt 和预览进程。它链接导出的 C 文件与同版静态库，创建 RGB565 显示器并写出无文件头、行优先的 RGBA8888 数据。每个像素四字节，透明度恒为 255，文件长度为工程宽乘高乘 4。

以 MinGW 和 8.4 为例，假设当前工作目录为仓库根目录，样例已生成。

```powershell
$ui = "build/native-export-qt/generated-fixtures/8.4.0/firmware"
$sources = Get-Content -LiteralPath "$ui/ui_sources.txt" | ForEach-Object { Join-Path $ui $_ }
gcc -std=c11 -Wall -Wextra -Wpedantic -Werror -O1 -municode -DLV_CONF_INCLUDE_SIMPLE -DLV_LVGL_H_INCLUDE_SIMPLE -DLV_KCONFIG_IGNORE -DPREVIEW_LVGL8=1 -Inative/firmware -isystem runtime/lvgl-8.4.0 "-I$ui" native/firmware/hosts/verify_main.c @sources build/native-preview-qt84/lib/liblvgl.a -o build/native-export-qt/verify84.exe
& build/native-export-qt/verify84.exe build/native-export-qt/frame.rgba 88 1 -
& build/native-export-qt/verify84.exe build/native-export-qt/detail.rgba 88 1 - 1
```

切换到 9.5 时，将版本目录改为 `9.5.0`，去掉 `-DPREVIEW_LVGL8=1`，链接 `build/native-preview-qt95/lvgl/lib/liblvgl.a`。输出路径后的三个参数依次为温度、告警和门开，缺省或 `-` 表示未收到数据。可在三个样本参数后再加一个从 0 开始的页面索引。省略该索引时采集起始页，指定时先投递样本，再用 `STUDIO_REPLACE` 切到对应页面。可重复运行同一个可执行文件逐页输出。退出码 0 表示成功，1 至 5 分别表示参数个数错误、显示初始化失败、UI 初始化失败、样本或分页请求失败、首帧或写文件失败。

编辑器用 `check.exe --batch 88 1 -` 一次启动，标准输入逐行发送页面索引和 LF 换行符。每次读取标准输出的 `FRAME <索引>` 行，紧接着读取宽 × 高 × 4 字节原始 RGBA 数据，核对完成后再发下一页。关闭输入后程序退出。每页都会重新创建显示设备、图像缓冲、页面栈和输入队列。整个流程只编译一次，另一个独立预览进程使用同一份工程和模拟数据快照，逐页比对首帧。动图核对第一帧，视频核对封面。

## 已测范围与限制

- 两套真实 LVGL 库下验证了初始隐藏与首个有效样本、整数温度和中文多字号字形、确认回调、过期点击、父页复用、页面淘汰与重建、栈及队列容量、裸机启停、模拟 RTOS 锁和错误线程拦截。导出测试覆盖了模拟数据隔离、手改保护、无关文件与缺失字体。
- 双版测试遍历样例工程的控件，检查实际控件类型、表格与曲线数据、组件实例位置和覆盖值、图片内存复用及下拉弹窗关闭。逐页首帧检查不会重放整个业务流程。
- 物理 LCD 字节序、板级显示缓冲、实际 RTOS 抢占和中断、内存耗尽及长时间运行仍需目标板测试。当前示例不覆盖旧版全部控件、业务流程或全自动固件目录同步。

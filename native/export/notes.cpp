#include "pipeline.h"
#include "dictionary.h"
#include <QJsonDocument>

namespace studio::generation {
namespace {
using delivery::digest;
const QString manifest = QStringLiteral(".studio-export.json");
const QString checklist = QStringLiteral("更新清单.md");

// How the update notes describe the bytes of one layout.
QString pixelLayout(firmware::Pixels pixels, const firmware::ImageFormat &format) {
    using firmware::Pixels;
    switch (pixels) {
    case Pixels::Rgb565:
        return format.swap16 ? QStringLiteral("高字节在前的 RGB565") : QStringLiteral("小端 RGB565");
    case Pixels::Rgb565A8:
        if (format.v8)
            return pixelLayout(Pixels::Rgb565, format) + QStringLiteral(" + A8（每个像素后跟 1 字节透明度）");
        return QStringLiteral("RGB565A8（先是整帧小端 RGB565，后面是整帧透明度，每像素 1 字节）");
    case Pixels::Rgb888:
        return QStringLiteral("RGB888（字节顺序 B、G、R）");
    case Pixels::Argb8888:
        break;
    }
    return QStringLiteral("BGRA8888");
}

void appendAssetNotes(QString &notes, const MediaInfo &media, bool target) {
    if (media.images) {
        const auto &format = media.format;
        const auto bytes = [](firmware::Pixels pixels) {
            return QString::number(firmware::pixelBytes(pixels));
        };
        if (format.separateOpaque)
            notes += QStringLiteral("\n全不透明的图片和动图使用%1，每像素 %2 字节。"
                                    "含透明像素或控件透明度低于 255 时使用%3，每像素 %4 字节。")
                         .arg(pixelLayout(format.opaque, format), bytes(format.opaque),
                              pixelLayout(format.alpha, format), bytes(format.alpha));
        else
            notes +=
                QStringLiteral("\n本工程的所有图片、动图和常规接口提交的视频帧都使用%1，每像素 %2 字节。")
                    .arg(pixelLayout(format.alpha, format), bytes(format.alpha));
        if (format.v8) {
            notes += QStringLiteral("请在 lv_conf.h 设置 LV_COLOR_DEPTH 为 16、LV_COLOR_16_SWAP 为 %1。\n")
                         .arg(format.swap16 ? 1 : 0);
        } else {
            QStringList support;
            for (const auto pixels : {format.opaque, format.alpha}) {
                // RGB565A8 is drawn as RGB565 through a mask.
                const auto name =
                    pixels == firmware::Pixels::Rgb565A8
                        ? QStringLiteral("LV_DRAW_SW_SUPPORT_RGB565")
                        : "LV_DRAW_SW_SUPPORT_" + QString::fromLatin1(pixelMacro(pixels).mid(14));
                if ((pixels == format.alpha || format.separateOpaque) && !support.contains(name))
                    support.append(name);
            }
            if (!media.videos.isEmpty() && !support.contains("LV_DRAW_SW_SUPPORT_RGB565"))
                support.append("LV_DRAW_SW_SUPPORT_RGB565");
            notes += QStringLiteral("软件渲染时请在 lv_conf.h 保持 %1 为 1，否则无法编译。\n")
                         .arg(support.join("、"));
        }
    }
    // The notes of a project with 8-bit fonts stay as they were.
    if (media.glyphBits == 4) {
        notes += QStringLiteral("\n本工程的字库按 4 位灰度导出：每个像素 16 级，两个像素占 1 字节，"
                                "字形数据约为 8 位字库的一半，排列与 LVGL 自带的 4 位字体相同。"
                                "文字边缘的过渡比 8 位略粗");
        // A target may have chosen on its own: the editor shows its levels
        // while that target is viewed, and its setting is in the dialog of
        // the targets.
        notes += target ? QStringLiteral("。在编辑器的工具栏选中这个目标查看时，"
                                         "画布、预览和逐页核对按同样的 16 级显示。"
                                         "要改回 8 位，在“导出目标…”里这个目标的“字库灰度”列选择；"
                                         "该列是“跟随工程”时，在页面属性的“字库灰度”里选择。\n")
                        : QStringLiteral("，编辑器的预览和逐页核对按同样的 16 级显示。"
                                         "要改回 8 位，在页面属性的“字库灰度”里选择。\n");
    }
    if (media.compressed)
        notes += QStringLiteral("\n图片压缩已启用（LZ4）。每帧节省不足 1/8 时保留原始像素。"
                                "每个解码缓冲预留 %1 字节。请同时更新偏移表和资源文件，读取接口不变。\n")
                     .arg(media.margin);
    if (media.assetFile > 0)
        notes +=
            QStringLiteral(
                "\n## 放在 SD 卡或外部 Flash 的图片\n\n"
                "本工程按“读入 RAM”导出，图片、动图和视频封面的像素不在 C 代码里，"
                "全部在 firmware/assets/studio_assets.bin（%1 字节）。片内 Flash "
                "只需容纳代码、字库和页面数据。\n\n"
                "1. 把 studio_assets.bin 原样放到 SD 卡，或写入外部 Flash，位置自定。"
                "每次导出后这个文件标为“更新”时都要重新放一次。\n"
                "2. 提供 studio_port_t 的 read_asset 回调：把文件内 offset 起的 size 字节读到 buffer，"
                "成功返回 true。%3接入模板里已有可直接使用的实现。\n"
                "3. 像素从 LVGL 堆分配。请按编辑器“设备 RAM”页的 LVGL 堆峰值设置 LVGL "
                "的堆容量，并留出余量。\n\n"
                "- 创建页面时读入该页所有图片，页面释放时一并归还。保留的父页继续占用它的图片。\n"
                "%2"
                "- 视频播放时，不大于封面的帧直接写入封面所在的缓冲区，不再另占一帧。"
                "%4\n"
                "- studio_start 会核对文件开头 16 字节，接入模板每次重开文件也会核对。未提供 "
                "read_asset、读不到文件，"
                "或存储里不是本次导出的文件时返回 STUDIO_INVALID。"
                "创建页面时读取失败返回 STUDIO_BUILD_FAILED，原页面保持不变。\n")
                .arg(media.assetFile)
                .arg(media.readAhead
                         ? QStringLiteral(
                               "- 动图后台预读：每个动图在 RAM "
                               "里保留两帧，一帧显示，另一帧由读帧任务提前读好，"
                               "到换帧时间 UI 任务只交换指针，不等待存储。需要提供 lock、unlock 和 "
                               "asset_pending，并由一个独立任务调用 studio_asset_service，"
                               "read_asset 会被两个任务调用，需自行互斥。读取慢于帧间隔时自动跳帧，"
                               "读取失败时保留上一帧并重新请求。未提供 asset_pending 时退回由 UI "
                               "任务逐帧读取，每个动图常驻一帧，%5\n"
                               "- 读帧任务正在读取时 studio_stop 返回 STUDIO_BUSY，稍后再调用一次。\n")
                         : QStringLiteral(
                               "- 每个动图常驻一帧，%5读取慢于帧间隔时自动跳帧。"
                               "读取在 UI 任务里进行，存储越慢，"
                               "动图期间界面响应越慢。页面属性的“图片读取”选“读入 RAM，动图后台预读”"
                               "可改由独立任务提前读帧。\n"))
                .arg(media.readAhead ? QStringLiteral("它由 UI 任务同步调用，启用读帧任务后也由该任务调用。")
                                     : QStringLiteral("它只在 UI 任务里被同步调用。"))
                .arg(media.inPlace
                         ? QStringLiteral("本工程选了“原地读取”：恢复封面时直接读回原缓冲，不另外申请内存，"
                                          "读取失败时画面可能残留半帧，下次显示该视频时重读。")
                         : QStringLiteral("恢复被覆盖的封面时可能临时申请一帧，"
                                          "申请或读取失败时保留最后一帧完整画面。"))
                .arg(media.inPlace
                         ? QStringLiteral("本工程选了“原地读取”：换帧时直接读进正在显示的缓冲，"
                                          "不另外申请内存，读取失败时画面可能出现半帧，下一次定时重读。")
                         : QStringLiteral("换帧时临时申请一帧，完整读入后再更新画面，"
                                          "申请或读取失败时保留上一帧。"));
}

void appendVideoNotes(QString &notes, const MediaInfo &media) {
    if (!media.videos.isEmpty()) {
        notes += QStringLiteral("\n## 视频接入\n\n默认显示封面，生成目录不含 MP4 文件或解码器。"
                                "板端需按下列 ID 提供媒体文件和解码服务。\n\n");
        for (auto it = media.videos.cbegin(); it != media.videos.cend(); ++it)
            notes += QStringLiteral("- `%1` → `%2`，时长 %3 ms\n")
                         .arg(it.key(), it->name, QString::number(it->durationMs));
        notes += QStringLiteral("\n若解码器直接输出不透明的小端 RGB565，可调用 "
                                "studio_video_frame_rgb565(token, pixels, width * height * 2)。"
                                "frame_bytes 仍表示原接口 studio_video_frame 的输入字节数。"
                                "两种入口在 UI 任务中同步复制。直接提交 RGB565 时每像素保存 2 字节。\n");
        if (media.format.separateOpaque)
            notes +=
                QStringLiteral("原接口提交全不透明画面且控件透明度为 255 时，转成%1保存，每像素 %2 字节。\n")
                    .arg(pixelLayout(media.format.opaque, media.format))
                    .arg(firmware::pixelBytes(media.format.opaque));
        notes += QStringLiteral("\n在 UI 任务内，先调用 studio_process，再调用下例的 pump_video。"
                                "解码器按报告的宽高输出逐行紧密排列的%1，字节数为 frame_bytes。"
                                "解码帧应携带原始请求的 token，切页或隐藏后过期帧会被拒绝。"
                                "三个 board_ 函数由板端实现。board_select 收到空 ID 时停止播放，"
                                "board_take_frame 在没有可用帧时立即返回 NULL。\n\n")
                     .arg(pixelLayout(media.format.alpha, media.format));
        notes += QStringLiteral(R"(~~~c
#include "studio_ui.h"
void board_select(const char *id, uint32_t token, uint16_t width, uint16_t height);
const uint8_t *board_take_frame(uint32_t *token, uint32_t *size);
void board_release(const uint8_t *pixels);

studio_status_t pump_video(void)
{
    static uint32_t active;
    studio_video_t video;
    studio_status_t rc = studio_video_get(&video);
    if (rc != STUDIO_OK && rc != STUDIO_INVALID) return rc;
    if (active != video.token) {
        board_select(video.id, video.token, video.width, video.height);
        active = video.token;
    }
    uint32_t token, size;
    const uint8_t *pixels = board_take_frame(&token, &size);
    if (!pixels) return STUDIO_OK;
    rc = studio_video_frame(token, pixels, size);
    board_release(pixels);
    return rc;
}
~~~

帧提交同步复制，返回后可归还解码缓冲。STUDIO_STALE 表示已丢弃过期帧。播放结束可用 studio_video_frame(video.token, NULL, 0) 恢复封面。成功后查询可获得新 token，恢复失败返回 STUDIO_BUILD_FAILED，可用原 token 重试。隐藏控件或离开页面后旧 token 始终失效。若需停留在封面，请在板端等待下一次播放请求再启动解码。
)");
    }
}

void appendDiagnosticNotes(QString &notes, const MediaInfo &media) {
    // Only an export with the option says anything about it, so the notes of
    // every other project stay as they were.
    if (media.diagnostics)
        notes += QStringLiteral(
            "\n## 诊断信息\n\n"
            "本次导出打开了诊断信息：core/studio_features.h 定义了 "
            "STUDIO_DIAGNOSTICS。界面出问题时把原因逐行交给 "
            "studio_port_t.log，并统计运行情况，供 studio_stats "
            "读取。量产时在页面属性里取消“诊断信息”后重新导出，"
            "或者给编译器加 -DSTUDIO_DIAGNOSTICS=0，日志代码、消息文本和计数器就都不参与编译。\n\n"
            "- 日志函数：void log(void *context, studio_log_level_t level, const char *message)。"
            "每次一行英文文本，不带换行，只在调用期间有效，不使用 printf。它只在 UI "
            "线程里、临界区之外被调用，"
            "不会在其他任务或中断里被调用：别的任务或中断里写入被拒绝、请求队列已满这类情况先记下来，"
            "由下一次 studio_process 报告；界面停止期间发生的调用由下一次 studio_start 报告。"
            "留到下一次 studio_process 报告的内容最多保留 8 条，其中连续重复的合并成一条并注明次数；"
            "UI 线程里的函数当场报告的内容每次调用一行，不合并。\n"
            "- STUDIO_LOG_FAULT：业务代码违反了接口约定，例如编号越界、必需的指针为空、在别的线程调用 UI "
            "线程的函数、"
            "启动前或停止后调用、在事件处理函数里调用 studio_process。消息以函数名开头，"
            "例如 studio_post: page 7 out of range。函数照常返回原来的错误码，界面不会自行停机。"
            "调试时在日志函数里对这一级打断点，量产时可以选择复位，写法见 examples 里三个 port_ 示例的 "
            "port_log。\n"
            "- "
            "STUDIO_LOG_"
            "ERROR：环境出了问题，例如存储读取失败、内存不足、图片文件不属于本次导出、页面创建失败。"
            "例如 page 3 build failed: out of memory at widget 12。\n"
            "- STUDIO_LOG_WARN：数值或请求被拒绝或丢弃，界面继续运行，例如 data 5: value 300 outside 0..100、"
            "request queue full: 2 dropped，以及读取失败后的重试。\n"
            "- STUDIO_LOG_INFO：运行记录，例如 page 2 shown、stopped。\n"
            "- 统计：在 UI 线程里调用 studio_stats(&stats)，得到本次 studio_start "
            "以来的计数，停止后仍可读取。"
            "data_accepted、data_rejected 是数据写入成功和被拒绝的次数；events 是界面上报的事件数，"
            "无论是否注册了处理函数；"
            "page_builds、page_build_failures 是页面创建成功和失败的次数；queue_peak "
            "是请求队列里同时等待的最多请求数，"
            "requests_dropped 是因队列已满被丢弃的请求数；asset_reads 是 read_asset 的调用次数，"
            "asset_retries 是关闭重开后再读的次数，asset_failures 是最终失败的读取次数；"
            "longest_build_ms、longest_process_ms 是最慢的一次页面创建和最慢的一次 studio_process，"
            "单位是 lv_tick_get 的毫秒；heap_peak 是 lv_init 以来 LVGL 堆的最高占用字节数，"
            "只有使用 LVGL 自带分配器时才有，否则为 0。\n"
            "- 代价：Cortex-M 上按 -Os 编译约多 4 KB 代码和 0.3 KB RAM。\n");
}
} // namespace

void emitGuides(const Summary &summary, Files &files) {
    if (summary.rows)
        files.insert("firmware/examples/rows.md",
                     "# 按需列表\n\n在 UI 线程注册回调，替换下方 SONGS 为对应数据点。回调不要等待 I/O。\n"
                     "    static bool row(void *ctx, uint32_t index, char *text, size_t capacity) {\n"
                     "        (void)ctx;\n"
                     "        int n = snprintf(text, capacity, \"%lu\", (unsigned long)index + 1);\n"
                     "        return n >= 0 && (size_t)n < capacity;\n"
                     "    }\n\n"
                     "启动后调用 studio_rows_source(STUDIO_DATA_SONGS, row, NULL)，"
                     "再用 studio_data_set(STUDIO_DATA_SONGS, 100) 写入总行数。"
                     "数据更新时重复写入，即使总数没变。返回 false 时该行留空。行索引从 0 开始。\n");
    if (summary.stateMaps)
        files.insert("firmware/examples/state.md",
                     "# 状态映射\n\n启动后用 studio_data_set 写入数据点，再由 UI 线程调用 studio_process。"
                     "文字、颜色按闭区间匹配，未命中恢复设计值。可用状态为零时禁用，图片帧越界显示首帧。\n");
}

bool emitChecklist(const QDir &out, const QJsonObject &project, const MediaInfo &media,
                   const QString &integration, const QString &dictionaryNotes, Files &files,
                   QJsonObject &previous, QString *error) {
    files.insert(checklist, {});
    if (!delivery::ownedFiles(out, files, previous, error))
        return false;
    QString notes =
        QStringLiteral(
            "# LVGL %1 交付清单\n\n将 firmware 目录内的文件复制到独立 UI 目录。"
            "请将 firmware 加入头文件搜索路径，按 ui_sources.txt 逐项编译所有 C 文件，或者只编译 "
            "studio_ui_all.c 这一个文件（二选一）。代码是标准 C99，不依赖编译器扩展。\n"
            "CMake 可 include(firmware/ui_sources.cmake)，使用 STUDIO_UI_SOURCES 与 STUDIO_UI_INCLUDE_DIR。\n"
            "从旧版升级时从工程移除单文件 studio_ui.c，保留 studio_ui.h 调用方式。不要同时编译两个版本。\n"
            "平台同步、业务逻辑与手写代码放在生成目录之外。需要映射到外部 Flash 时可由构建系统定义 "
            "STUDIO_ASSET_STORAGE。\n\n")
            .arg(project["lvgl"].toString());
    QJsonObject hashes;
    for (const auto &name : files.keys()) {
        if (name == checklist)
            continue;
        const auto hash = digest(files[name]);
        const auto change =
            !QFile::exists(out.filePath(name))
                ? QStringLiteral("新增")
                : (previous[name].toString() == hash ? QStringLiteral("未变") : QStringLiteral("更新"));
        notes += QStringLiteral("- %1  %2\n").arg(change, name);
        hashes.insert(name, hash);
    }
    for (const auto &old : previous.keys())
        if (old.startsWith("firmware/") && !files.contains(old))
            notes += QStringLiteral("- 移除  %1（请同步移出固件编译列表）\n").arg(old);
    // The dictionary files are in no build list.
    for (const auto &old : dictionary::fileNames())
        if (previous.contains(old) && !files.contains(old))
            notes += QStringLiteral("- 移除  %1\n").arg(old);
    appendAssetNotes(notes, media, project.contains("target"));
    notes += QStringLiteral(
        "\n## LVGL 配置裁剪（可选）\n\n"
        "firmware/core/studio_lv_conf.h 列出本工程页面实际用到的 LVGL 开关，其余的控件、布局和主题全部关掉，"
        "它们的代码就不会编进固件。在板端 lv_conf.h 的最后一行（结尾的 #endif 之前）加上：\n\n"
        "~~~c\n#include \"core/studio_lv_conf.h\"\n~~~\n\n"
        "- LVGL 源文件的头文件搜索路径里也要有 firmware 目录。\n"
        "- 不加这一行，行为和以前完全一样。\n"
        "- 页面增删控件后这个文件会随导出更新，LVGL 需要整体重新编译一次。\n"
        "- 自己的代码另外创建了 LVGL 对象（例如自己画的图表）时，在这一行之后把需要的开关重新设为 1。\n"
        "- 主题被关掉是因为生成的代码逐个对象设置样式，与编辑器预览一致，不依赖主题。\n");
    notes += integration;
    notes += QStringLiteral("\n初始化 LVGL 后调用 studio_start，在 UI 循环中调用 studio_process。"
                            "按 studio_ui.h 配置平台回调，使用 studio_post 投递数据与页面请求。"
                            "文字所需的字形已随代码生成，可选用自定义字库。\n");
    notes += dictionaryNotes;
    appendVideoNotes(notes, media);
    appendDiagnosticNotes(notes, media);
    if (files.contains("firmware/examples/rows.md"))
        notes += QStringLiteral("\n按需列表接入说明见 firmware/examples/rows.md。\n");
    if (files.contains("firmware/examples/state.md"))
        notes += QStringLiteral("\n状态映射接入说明见 firmware/examples/state.md。\n");
    files[checklist] = notes.toUtf8();
    hashes.insert(checklist, digest(files[checklist]));
    files.insert(manifest, QJsonDocument(QJsonObject{{"files", hashes}}).toJson());
    return true;
}
} // namespace studio::generation

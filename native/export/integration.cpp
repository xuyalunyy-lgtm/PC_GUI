#include "integration.h"
#include "c_literals.h"
#include "scene.h"

#include <QJsonArray>
#include <QSet>
#include <QStringList>

namespace studio {
namespace {
struct Confirm {
    QString page, widget;
};

// An identifier inside a C comment: no terminator, trigraph or line break.
QByteArray hint(const QString &id) {
    QByteArray out;
    for (const QChar ch : id.left(96)) {
        const char c = ch.toLatin1();
        const bool plain = ch.unicode() < 128 && ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                                                  (c >= '0' && c <= '9') || c == '_' || c == '.' || c == '-');
        out += plain ? c : '_';
    }
    return out;
}

QByteArray name(const QString &id) {
    return literal(id.toUtf8());
}

const char *const assetReader = R"(
/* ---- Image file ----------------------------------------------------------
 * Every image of this project is in assets/studio_assets.bin. Copy that file
 * to the SD card, or to other storage, after each export that lists it as
 * changed. Then choose how it is read:
 *   0  your own driver: fill in the three functions marked TODO
 *   1  C library files: fopen, fseek, fread
 *   2  FatFs: f_open, f_lseek, f_read
 */
#define STUDIO_APP_ASSET_ACCESS 0
/* Path of the file, for 1 and 2. */
#define STUDIO_APP_ASSET_PATH "studio_assets.bin"
/* Longest single read in bytes, 0 for no limit. An image is one read of up
   to width * height * 4 bytes. A limit keeps each call of a slow driver short. */
#define STUDIO_APP_ASSET_CHUNK 0
@TASK_SWITCH@
#if STUDIO_APP_ASSET_ACCESS == 1
#include <stdio.h>
static FILE *asset_file;

static bool board_asset_open(void)
{
    asset_file = fopen(STUDIO_APP_ASSET_PATH, "rb");
    return asset_file != NULL;
}

static bool board_asset_read(uint32_t offset, void *buffer, uint32_t size)
{
    return fseek(asset_file, (long)offset, SEEK_SET) == 0 && fread(buffer, 1, size, asset_file) == size;
}

static void board_asset_close(void) { fclose(asset_file); }

#elif STUDIO_APP_ASSET_ACCESS == 2
#include "ff.h"
static FIL asset_file;

static bool board_asset_open(void) { return f_open(&asset_file, STUDIO_APP_ASSET_PATH, FA_READ) == FR_OK; }

static bool board_asset_read(uint32_t offset, void *buffer, uint32_t size)
{
    UINT done = 0;
    return f_lseek(&asset_file, offset) == FR_OK &&
           f_read(&asset_file, buffer, size, &done) == FR_OK && done == size;
}

static void board_asset_close(void) { f_close(&asset_file); }

#else
#error "Fill in the three functions below, then remove this line."

/* Make the file readable: mount the card if that is still to do and open the
   file, or find the region of a raw flash. Called again after a failed read. */
static bool board_asset_open(void)
{
    /* TODO */
    return false;
}

/* Copy the size bytes that start offset bytes into the file. */
static bool board_asset_read(uint32_t offset, void *buffer, uint32_t size)
{
    /* TODO */
    (void)offset;
    (void)buffer;
    (void)size;
    return false;
}

/* Release what board_asset_open() took. */
static void board_asset_close(void)
{
    /* TODO */
}
#endif

@TASK@/* Every image and every animation frame is read through this function.
 * The file is opened at the first read and stays open. After a failed read
 * it is closed and opened once more, which covers a card that was taken out
 * and put back. */
static bool asset_ready;

static void app_close_assets(void)
{
    if (asset_ready) board_asset_close();
    asset_ready = false;
}

static bool app_read_parts(uint32_t offset, void *buffer, uint32_t size)
{
    uint32_t done = 0;
    while (done < size) {
        uint32_t part = size - done;
#if STUDIO_APP_ASSET_CHUNK > 0
        if (part > STUDIO_APP_ASSET_CHUNK) part = STUDIO_APP_ASSET_CHUNK;
#endif
        if (!board_asset_read(offset + done, (uint8_t *)buffer + done, part)) return false;
        done += part;
    }
    return true;
}

static bool app_read_asset(void *context, uint32_t offset, void *buffer, uint32_t size)
{
    (void)context;
    static const uint8_t expected[] = STUDIO_ASSET_HEADER;
    bool complete = false;
@LOCK@    for (int attempt = 0; attempt < 2 && !complete; ++attempt) {
        if (!asset_ready) {
            if (!board_asset_open()) continue;
            asset_ready = true;
            /* A replacement card may contain a different export. Validate
               this handle before using any offsets, even after a retry. */
            uint8_t header[sizeof expected];
            if (!app_read_parts(0, header, sizeof header) || memcmp(header, expected, sizeof header)) {
                app_close_assets();
                continue;
            }
            if (offset == 0 && size == sizeof header) {
                memcpy(buffer, header, sizeof header); /* studio_start */
                complete = true;
                break;
            }
        }
        complete = app_read_parts(offset, buffer, size);
        if (!complete) app_close_assets();
    }
@UNLOCK@    return complete;
}
)";

// Only for a project whose animations may be read ahead.
const char *const frameTaskSwitch =
    R"(/* 1: a task of its own reads the next frame of every animation, and the UI
   task never waits for the storage while one plays. Needs
   STUDIO_APP_USE_TASKS and the three functions marked TODO further down.
   0: the UI task reads each frame when it is due. */
#define STUDIO_APP_ASSET_TASK 0
)";

const char *const frameTask = R"(/* ---- Animation frames ----------------------------------------------------
 * The frame task of your application:
 *
 *     for (;;) {
 *         (wait until app_asset_pending() has run)
 *         studio_app_read_frames();
 *     }
 */
#if STUDIO_APP_ASSET_TASK
#if !STUDIO_APP_USE_TASKS
#error "STUDIO_APP_ASSET_TASK needs STUDIO_APP_USE_TASKS."
#endif
#error "Fill in the three frame task functions below, then remove this line."

/* The UI task and the frame task both read the file, one at a time. Use a
   mutex of its own: it is held for a whole read. */
static void board_asset_lock(void)
{
    /* TODO */
}

static void board_asset_unlock(void)
{
    /* TODO */
}

/* UI task: a frame is waiting. Wake the frame task and return at once. */
static void app_asset_pending(void *context)
{
    (void)context;
    /* TODO */
}
#else
static void board_asset_lock(void) {}
static void board_asset_unlock(void) {}
#endif

void studio_app_read_frames(void)
{
    while (studio_asset_service()) {}
}

)";

const char *const videoPump = R"(
/* ---- Video ---------------------------------------------------------------
 * The UI shows the poster until frames arrive. Implement the three board_
 * functions with your decoder. board_select() receives an empty id when
 * playback stops. board_take_frame() returns NULL when no frame is ready. */
void board_select(const char *id, uint32_t token, uint16_t width, uint16_t height);
const uint8_t *board_take_frame(uint32_t *token, uint32_t *size);
void board_release(const uint8_t *pixels);

static studio_status_t app_pump_video(void)
{
    static uint32_t active;
    studio_video_t video;
    studio_status_t status = studio_video_get(&video);
    if (status != STUDIO_OK && status != STUDIO_INVALID) return status;
    if (active != video.token) {
        board_select(video.id, video.token, video.width, video.height);
        active = video.token;
    }
    uint32_t token, size;
    const uint8_t *pixels = board_take_frame(&token, &size);
    if (!pixels) return STUDIO_OK;
    status = studio_video_frame(token, pixels, size);
    board_release(pixels);
    return status;
}
)";
} // namespace

QString emitIntegration(const QJsonObject &project, bool video, bool readImages, bool readAhead,
                        QMap<QString, QByteArray> &files) {
    QStringList pages;
    QList<Confirm> confirms;
    // The first control that reports each event, and how many do.
    struct Source {
        QString page, widget, type;
        int count = 0;
    };
    QMap<QString, Source> sources;
    QSet<QString> bound;
    for (const auto entry : project["pages"].toArray()) {
        const auto page = entry.toObject();
        pages.append(page["id"].toString());
        for (const auto item : page["widgets"].toArray()) {
            const auto w = item.toObject();
            for (const auto key : {"textSignal", "visibleSignal", "valueSignal"})
                bound.insert(w[key].toString());
            if (w["action"] == "confirm")
                confirms.append({pages.last(), w["id"].toString()});
            const auto event = w["event"].toString();
            if (!event.isEmpty()) {
                auto &source = sources[event];
                if (!source.count++)
                    source = {pages.last(), w["id"].toString(), w["type"].toString(), 1};
            }
        }
    }
    const bool lvgl8 = project["lvgl"] == "8.4.0";

    // One function per data point the project defines, and per built-in one
    // that a page shows.
    QByteArray inputs, setters;
    QStringList setterNames;
    for (const auto &point : dataPoints(project)) {
        if (point.builtin && !bound.contains(point.id))
            continue;
        const auto id = point.id.toLatin1();
        const QByteArray function = "studio_app_set_" + id, constant = "STUDIO_DATA_" + id.toUpper();
        setterNames.append(QString::fromLatin1(function));
        if (point.type == "text") {
            inputs += "/* Up to " + QByteArray::number(point.length) +
                      " bytes of UTF-8. The text is copied. */\n" + "studio_status_t " + function +
                      "(const char *text);\n";
            setters += "studio_status_t " + function +
                       "(const char *text)\n{\n    return studio_data_set_text(" + constant + ", text);\n}\n";
            continue;
        }
        const bool flag = point.type == "bool";
        const QByteArray argument = point.id == "temperature" ? "int32_t celsius"
                                    : point.id == "alarm"     ? "bool active"
                                    : point.id == "door"      ? "bool open"
                                    : flag                    ? "bool value"
                                                              : "int32_t value";
        if (!flag && !point.builtin)
            inputs += "/* " + QByteArray::number(point.minimum) + " to " + QByteArray::number(point.maximum) +
                      ". Outside that range: STUDIO_INVALID. */\n";
        inputs += "studio_status_t " + function + "(" + argument + ");\n";
        setters += "studio_status_t " + function + "(" + argument + ")\n{\n    return studio_data_set(" +
                   constant + ", " + argument.mid(argument.indexOf(' ') + 1) + ");\n}\n";
    }
    QByteArray list;
    for (const auto &page : pages) {
        // A page id is free text. Keep a comment terminator out of the comment.
        const auto next =
            (list.isEmpty() ? QByteArray() : QByteArray(", ")) + name(page).replace("*/", "*\\057");
        list += list.size() - list.lastIndexOf('\n') + next.size() > 72 ? "\n   " + next.mid(1) : next;
    }
    QByteArray header =
        "/* Integration starter for this project.\n"
        " *\n"
        " * Every export writes this file again, so it always lists the current pages,\n"
        " * data inputs and buttons. Leave the generated directory as it is: copy\n"
        " * studio_app_template.h and studio_app_template.c into your own source\n"
        " * directory, enable the copy of the .c file and edit the copies. */\n"
        "#ifndef STUDIO_APP_H\n#define STUDIO_APP_H\n\n#include \"studio_ui.h\"\n\n"
        "#ifdef __cplusplus\nextern \"C\" {\n#endif\n\n"
        "/* UI task. Call once LVGL is initialised and the display is registered. */\n"
        "studio_status_t studio_app_start(lv_obj_t *host);\n"
        "/* UI task. Call on every iteration, before lv_timer_handler(). */\n"
        "studio_status_t studio_app_process(void);\n"
        "/* UI task. First stop the tasks that call the functions below. */\n"
        "studio_status_t studio_app_stop(void);\n" +
        QByteArray(readAhead ? "/* Frame task, if STUDIO_APP_ASSET_TASK is 1. Reads the animation frames\n"
                               "   that are waiting, then returns. studio_app_stop() returns STUDIO_BUSY\n"
                               "   while it is in the middle of a read: call stop again a moment later. */\n"
                               "void studio_app_read_frames(void);\n"
                             : "") +
        "\n"
        "/* The functions below may be called by any task after start and before\n"
        "   stop, never by an interrupt. They are the only ones another task may\n"
        "   call. What they ask for is shown by the next studio_app_process(). */\n";
    if (!inputs.isEmpty())
        header += "\n/* Data shown by this project. The UI keeps the latest value of each and\n"
                  "   shows it on every page that uses it. Writing faster than the UI draws\n"
                  "   is fine: the values in between are skipped, and nothing queues up. */\n" +
                  inputs;
    header += "\n/* Page requests wait in a small queue and keep their order.\n"
              "   STUDIO_QUEUE_FULL asks the caller to retry.\n   Pages of this project:\n   " +
              list +
              ". */\n"
              "studio_status_t studio_app_show_page(const char *page_id);\n"
              "studio_status_t studio_app_back(void);\n"
              "studio_status_t studio_app_show_root(void);\n\n"
              "#ifdef __cplusplus\n}\n#endif\n#endif\n";

    QByteArray source = "/* Integration starter for this project. See studio_app_template.h.\n"
                        " *\n"
                        " * A typical UI task:\n"
                        " *\n"
                        " *     lv_init();\n"
                        " *     (register the display, the tick source and the input devices)\n"
                        " *     studio_app_start(" +
                        QByteArray(lvgl8 ? "lv_scr_act()" : "lv_screen_active()") +
                        ");\n"
                        " *     for (;;) {\n"
                        " *         studio_app_process();\n"
                        " *         lv_timer_handler();\n"
                        " *         (sleep for a few milliseconds)\n"
                        " *     }\n"
                        " */\n"
                        "\n"
                        "/* Set this to 1 in your copy. The generated file stays switched off. */\n"
                        "#if 0\n\n"
                        "#include \"studio_app_template.h\"\n";
    if (readImages)
        source += "#include \"assets/studio_assets.h\"\n";
    if (readImages || !confirms.isEmpty())
        source += "#include <string.h>\n";
    source += "\n"
              "/* ---- Platform ------------------------------------------------------------\n"
              " * Keep 0 while one loop calls every studio_app_ function. Set it to 1 when\n"
              " * other tasks call them, and fill in the four functions with the primitives\n"
              " * of your RTOS. */\n"
              "#define STUDIO_APP_USE_TASKS 0\n\n"
              "#if STUDIO_APP_USE_TASKS\n"
              "#error \"Fill in the four functions below, then remove this line.\"\n\n"
              "/* Guards the latest data values and the small page request queue. Held\n"
              "   for a few instructions only. */\n"
              "static void app_lock(void *context) { (void)context; }\n"
              "static void app_unlock(void *context) { (void)context; }\n"
              "/* True when the caller is the task that runs studio_app_process(). */\n"
              "static bool app_is_ui_task(void *context) { (void)context; return false; }\n"
              "/* Optional. Wakes the UI task after data or a page request arrived. */\n"
              "static void app_wake(void *context) { (void)context; }\n"
              "#endif\n";
    if (!confirms.isEmpty()) {
        source += "\n"
                  "/* ---- Buttons that ask the application to act -----------------------------\n"
                  " * Called by the UI task after a click. Hand the request to your application\n"
                  " * and return at once. Returning false reports STUDIO_EVENT_REJECTED. */\n"
                  "static bool app_on_confirm(void *context, const char *page_id, const char *widget_id)\n"
                  "{\n    (void)context;\n";
        for (const auto &c : confirms)
            source += "    if (strcmp(page_id, " + name(c.page) + ") == 0 && strcmp(widget_id, " +
                      name(c.widget) + ") == 0) {\n        /* TODO: button " + hint(c.widget) + " on page " +
                      hint(c.page) + ". */\n        return true;\n    }\n";
        source += "    return false;\n}\n";
    }
    if (!sources.isEmpty()) {
        source += "\n"
                  "/* ---- What the user did ---------------------------------------------------\n"
                  " * Called by the UI task while LVGL handles the touch. Hand the event to\n"
                  " * your application, for example through a queue, and return at once. Do\n"
                  " * not call studio_app_process() or studio_app_stop() here.\n"
                  " *\n"
                  " * The control already shows what the user set. The other widgets that show\n"
                  " * the same data change when your application writes the data point, and\n"
                  " * writing the old value again puts the control back. */\n"
                  "static void app_on_event(void *context, const studio_event_t *event)\n"
                  "{\n    (void)context;\n    switch (event->id) {\n";
        for (auto it = sources.cbegin(); it != sources.cend(); ++it) {
            const auto &type = it->type;
            const char *value = type == "button"                    ? "It carries no value."
                                : type == "slider" || type == "arc" ? "event->value is the new value. "
                                                                      "event->held is true while the\n"
                                                                      "           control is still being "
                                                                      "dragged."
                                : type == "switch" || type == "checkbox" ? "event->value is 1 when it is on."
                                : type == "spinbox"                      ? "event->value is the new value."
                                : type == "textarea"                     ? "event->text is what was entered. "
                                                                           "Copy it before returning."
                                                                         : "event->value is the chosen row, "
                                                                           "from 0.";
            source += "    case STUDIO_EVENT_" + it.key().toLatin1().toUpper() +
                      ":\n        /* TODO: " + type.toLatin1() + " " + hint(it->widget) + " on page " +
                      hint(it->page) +
                      (it->count > 1 ? " and " + QByteArray::number(it->count - 1) + " more" : QByteArray()) +
                      ".\n           " + value + " */\n        break;\n";
        }
        source += "    default:\n        break;\n    }\n}\n";
    }
    if (readImages)
        source += QByteArray(assetReader)
                      .replace("@TASK_SWITCH@", readAhead ? frameTaskSwitch : "")
                      .replace("@TASK@", readAhead ? frameTask : "")
                      .replace("@LOCK@", readAhead ? "    board_asset_lock();\n" : "")
                      .replace("@UNLOCK@", readAhead ? "    board_asset_unlock();\n" : "");
    if (video)
        source += videoPump;
    source +=
        "\n"
        "/* ---- Start, loop and stop ------------------------------------------------ */\n"
        "static const studio_port_t app_port = {\n"
        "    .context = NULL,\n"
        "#if STUDIO_APP_USE_TASKS\n"
        "    .lock = app_lock, .unlock = app_unlock, .is_ui_thread = app_is_ui_task, .wake = app_wake,\n"
        "#endif\n";
    if (!confirms.isEmpty())
        source += "    .on_confirm = app_on_confirm,\n";
    if (!sources.isEmpty())
        source += "    .on_event = app_on_event,\n";
    if (readImages)
        source += "    .read_asset = app_read_asset,\n";
    if (readAhead)
        source += "#if STUDIO_APP_ASSET_TASK\n    .asset_pending = app_asset_pending,\n#endif\n";
    source += "};\n\n";
    source += readImages
                  ? "studio_status_t studio_app_start(lv_obj_t *host)\n{\n"
                    "    const studio_status_t status = studio_start(host, &app_port);\n"
                    "    if (status == STUDIO_INVALID || status == STUDIO_BUILD_FAILED) app_close_assets();\n"
                    "    return status;\n}\n\n"
                  : "studio_status_t studio_app_start(lv_obj_t *host) { return studio_start(host, "
                    "&app_port); }\n\n";
    source += "studio_status_t studio_app_process(void)\n{\n";
    source += video ? "    const studio_status_t status = studio_process();\n"
                      "    const studio_status_t video = app_pump_video();\n"
                      "    return status != STUDIO_OK ? status : video;\n"
                    : "    return studio_process();\n";
    source += "}\n\n";
    source += readImages ? "studio_status_t studio_app_stop(void)\n{\n"
                           "    const studio_status_t status = studio_stop();\n"
                           "    if (status == STUDIO_OK) app_close_assets();\n"
                           "    return status;\n}\n"
                         : "studio_status_t studio_app_stop(void) { return studio_stop(); }\n";
    if (!inputs.isEmpty())
        source +=
            "\n/* ---- Data shown by this project ------------------------------------------ */\n" + setters;
    source += "\n"
              "/* ---- Pages --------------------------------------------------------------- */\n"
              "studio_status_t studio_app_show_page(const char *page_id)\n{\n"
              "    const uint16_t page = studio_page_index(page_id);\n"
              "    return page == STUDIO_PAGE_INVALID ? STUDIO_INVALID : studio_post(STUDIO_PUSH, page);\n"
              "}\n\n"
              "studio_status_t studio_app_back(void) { return studio_post(STUDIO_BACK, 0); }\n"
              "studio_status_t studio_app_show_root(void) { return studio_post(STUDIO_ROOT, 0); }\n\n"
              "#else\n"
              "/* A switched-off file is still a translation unit and needs a declaration. */\n"
              "typedef int studio_app_template_disabled;\n"
              "#endif\n";
    files.insert("firmware/port/studio_app_template.h", header);
    files.insert("firmware/port/studio_app_template.c", source);

    QString notes = QStringLiteral(
        "\n## 接入框架\n\n"
        "firmware/port 下的 studio_app_template.h 和 studio_app_template.c 是按本工程生成的接入模板，"
        "每次导出都会按最新的页面、数据和按钮重新生成。模板默认关闭，随 ui_sources 一起编译时不产生代码。\n\n"
        "1. 把这两个文件复制到生成目录之外，加入你自己的工程。\n"
        "2. 把副本 .c 文件开头的 #if 0 改为 #if 1。\n"
        "3. 按文件里的 TODO 填写业务代码，之后只修改你的副本。\n\n"
        "- 启动与循环：LVGL 初始化并注册显示后调用 studio_app_start，"
        "UI 循环里先调用 studio_app_process，再调用 lv_timer_handler。\n");
    if (!setterNames.isEmpty())
        notes += QStringLiteral("- 数据输入：%1。界面只保留每个数据点的最新值，"
                                "写入不排队，写得比界面刷新快时中间值自动合并。\n")
                     .arg(setterNames.join(QStringLiteral("、")));
    notes +=
        QStringLiteral(
            "- 页面切换：studio_app_show_page、studio_app_back、studio_app_show_root，本工程共 %1 个页面。\n")
            .arg(pages.size());
    if (!confirms.isEmpty())
        notes += QStringLiteral("- 按钮事件：本工程有 %1 个“确认”按钮，在 app_on_confirm 中各有一处 TODO。\n")
                     .arg(confirms.size());
    if (!sources.isEmpty())
        notes +=
            QStringLiteral("- 操作事件：本工程有 %1 种操作事件，在 app_on_event 的 switch 中各有一处 TODO。"
                           "回调在 UI 任务里、LVGL 处理触摸的过程中执行，把事件转交给业务后立即返回。\n")
                .arg(sources.size());
    if (readImages)
        notes += QStringLiteral(
            "- 图片读取：模板已写好读取中间层（首次读取时打开文件、可选分段读取、失败后重新打开再试一次）。"
            "把 STUDIO_APP_ASSET_ACCESS 设为 1 用 C 标准库文件接口，设为 2 用 FatFs，"
            "保持 0 时补全 board_asset_open、board_asset_read、board_asset_close 三个函数。\n");
    if (readAhead)
        notes += QStringLiteral(
            "- 动图后台预读：把 STUDIO_APP_ASSET_TASK 和 STUDIO_APP_USE_TASKS 设为 1，补全 "
            "board_asset_lock、board_asset_unlock、app_asset_pending，"
            "再建一个任务在被唤醒后调用 studio_app_read_frames。保持 0 时仍由 UI 任务逐帧读取。\n");
    if (video)
        notes += QStringLiteral("- 视频：模板已包含取帧循环，需要实现三个 board_ 函数。\n");
    notes += QStringLiteral(
        "- 多任务：只有数据输入和页面切换这两组函数可以由其他任务调用，其余都只在 UI 任务里调用。"
        "有其他任务调用时，把 STUDIO_APP_USE_TASKS 设为 1 并补全四个平台函数。\n"
        "\n重新导出后清单里这两个文件标为“更新”时，请对照差异同步到你的副本。\n");
    return notes;
}
} // namespace studio

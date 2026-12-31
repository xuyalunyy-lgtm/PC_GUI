#include "integration.h"
#include "c_literals.h"
#include "scene.h"

#include <QJsonArray>
#include <QSet>
#include <QStringList>

namespace studio {
namespace {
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


// ---- examples/storage_*.c: ready-made readers for studio_port_t ----
const char *const storageStdio = R"(/* Storage example: the image file through the C library (fopen, fseek,
 * fread). Works on Linux and on any board whose C library has files.
 * Use it as it is: add this file to your project and point studio_port_t at
 * the three functions, as examples/port_posix.c does. */
#include "examples/app_example.h"
#include <stdio.h>

/* Where assets/studio_assets.bin was copied to. */
#ifndef STUDIO_ASSET_PATH
#define STUDIO_ASSET_PATH "studio_assets.bin"
#endif

static FILE *asset_file;

bool storage_open(void *context)
{
    (void)context;
    asset_file = fopen(STUDIO_ASSET_PATH, "rb");
    return asset_file != NULL;
}

bool storage_read(void *context, uint32_t offset, void *buffer, uint32_t size)
{
    (void)context;
    return fseek(asset_file, (long)offset, SEEK_SET) == 0 && fread(buffer, 1, size, asset_file) == size;
}

void storage_close(void *context)
{
    (void)context;
    fclose(asset_file);
}
)";

const char *const storageFatfs = R"(/* Storage example: the image file on an SD card through FatFs (f_open,
 * f_lseek, f_read). Mount the volume before studio_start, or inside
 * storage_open. Use it as it is: add this file to your project and point
 * studio_port_t at the three functions, as examples/port_freertos.c does.
 *
 * A raw flash without a file system needs no open and no close: give
 * studio_port_t.read_asset alone, with a function that copies size bytes
 * from offset bytes into the region where the file was written. */
#include "examples/app_example.h"
#include "ff.h"

/* Where assets/studio_assets.bin was copied to. */
#ifndef STUDIO_ASSET_PATH
#define STUDIO_ASSET_PATH "studio_assets.bin"
#endif

static FIL asset_file;

bool storage_open(void *context)
{
    (void)context;
    return f_open(&asset_file, STUDIO_ASSET_PATH, FA_READ) == FR_OK;
}

bool storage_read(void *context, uint32_t offset, void *buffer, uint32_t size)
{
    UINT done = 0;
    (void)context;
    return f_lseek(&asset_file, offset) == FR_OK &&
           f_read(&asset_file, buffer, size, &done) == FR_OK && done == size;
}

void storage_close(void *context)
{
    (void)context;
    f_close(&asset_file);
}
)";

const char *const videoPump = R"(/* Video example: hands decoded frames to the UI. The UI shows the poster
 * until frames arrive. Implement the three board_ functions with your
 * decoder. board_select() receives an empty id when playback stops.
 * board_take_frame() returns NULL when no frame is ready.
 * Call app_video_step() in the UI loop, after studio_process(). */
#include "examples/app_example.h"

void board_select(const char *id, uint32_t token, uint16_t width, uint16_t height);
const uint8_t *board_take_frame(uint32_t *token, uint32_t *size);
void board_release(const uint8_t *pixels);

studio_status_t app_video_step(void)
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

// ---- examples/port_*.c ----
const char *const portBareMetal = R"(/* Platform example: bare metal. One main loop runs the UI, and interrupt
 * handlers write data.
 *
 * The UI needs two things from the board here, both optional:
 *   - a critical section, so that interrupt handlers may call studio_data_set
 *     and studio_post. Leave both out if only the main loop calls them.
 *   - a wake flag, so that the loop does not sleep on fresh data.
 * An example to copy from. Every export writes it again. */
#include "examples/app_example.h"

/* TODO: the interrupt mask of your MCU. For a Cortex-M with CMSIS:
 *   #define BOARD_IRQ_SAVE()         __get_PRIMASK(); __disable_irq()
 *   #define BOARD_IRQ_RESTORE(state) __set_PRIMASK(state)
 * The two below do nothing, which is right while no interrupt handler calls
 * a studio_ function. */
#ifndef BOARD_IRQ_SAVE
#define BOARD_IRQ_SAVE() 0u
#define BOARD_IRQ_RESTORE(state) ((void)(state))
#endif

static uint32_t irq_state;
static volatile bool ui_wanted;

static void port_lock(void *context)
{
    (void)context;
    /* Keep the state in a local until interrupts are off. */
    const uint32_t state = BOARD_IRQ_SAVE();
    irq_state = state;
}

static void port_unlock(void *context)
{
    (void)context;
    BOARD_IRQ_RESTORE(irq_state);
}

/* May run inside an interrupt handler. */
static void port_wake(void *context)
{
    (void)context;
    ui_wanted = true;
}

@LOG@static const studio_port_t port = {
    .context = NULL,
    .lock = port_lock,
    .unlock = port_unlock,
    .wake = port_wake,
@STORAGE@@LOG_PORT@};

/* Call from main() once the clocks, the display and the touch driver work. */
void board_ui_run(void)
{
    lv_init();
    /* TODO: register the display, the touch input and the LVGL tick. */
    if (app_ui_start(@SCREEN@, &port) != STUDIO_OK) return;
    for (;;) {
        ui_wanted = false;
        studio_process();
@VIDEO@        lv_timer_handler();
        /* TODO: sleep until the next tick. Skip the sleep while ui_wanted. */
    }
}

/* An interrupt handler may write data as it arrives, for example: */
void board_example_irq_handler(void)
{
    studio_data_set(@SAMPLE_DATA@, @SAMPLE_VALUE@);
}
)";

const char *const portFreeRtos = R"(/* Platform example: FreeRTOS. One task runs the UI, any other task writes
 * data and requests pages.
 *
 * taskENTER_CRITICAL is not for interrupt handlers. To write from one, hand
 * the value to a task, or build lock and unlock on the interrupt mask as
 * examples/port_baremetal.c does and wake with xTaskNotifyGiveFromISR.
 * An example to copy from. Every export writes it again. */
#include "examples/app_example.h"
#include "FreeRTOS.h"
#include "task.h"
@RTOS_INCLUDE@
static TaskHandle_t ui_task;

static void port_lock(void *context)
{
    (void)context;
    taskENTER_CRITICAL();
}

static void port_unlock(void *context)
{
    (void)context;
    taskEXIT_CRITICAL();
}

static bool port_is_ui_thread(void *context)
{
    (void)context;
    return xTaskGetCurrentTaskHandle() == ui_task;
}

/* Runs in the task that wrote the data. */
static void port_wake(void *context)
{
    (void)context;
    if (ui_task) xTaskNotifyGive(ui_task);
}
@RTOS_FRAMES@
@LOG@static const studio_port_t port = {
    .context = NULL,
    .lock = port_lock,
    .unlock = port_unlock,
    .is_ui_thread = port_is_ui_thread,
    .wake = port_wake,
@STORAGE@@RTOS_PORT@@LOG_PORT@};

static void ui_task_main(void *argument)
{
    (void)argument;
    ui_task = xTaskGetCurrentTaskHandle();
    lv_init();
    /* TODO: register the display, the touch input and the LVGL tick. */
    if (app_ui_start(@SCREEN@, &port) != STUDIO_OK) vTaskDelete(NULL);
    for (;;) {
        studio_process();
@VIDEO@        uint32_t idle = lv_timer_handler();
        if (idle < 1) idle = 1;
        if (idle > 50) idle = 50;
        /* Sleeps until LVGL is due, or until port_wake. */
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(idle));
    }
}

/* Call once before the scheduler starts. Size the stack for LVGL. */
void board_ui_create_tasks(void)
{
@RTOS_CREATE@    xTaskCreate(ui_task_main, "ui", 4096, NULL, tskIDLE_PRIORITY + 2, NULL);
}

/* Any other task writes data as it arrives, for example: */
void board_example_sensor_task(void *argument)
{
    (void)argument;
    for (;;) {
        studio_data_set(@SAMPLE_DATA@, @SAMPLE_VALUE@);
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}
)";

const char *const rtosFrames = R"(
/* Animation frames are read by a task of their own, so the UI task never
   waits for the card while an animation plays. */
static SemaphoreHandle_t frame_signal, storage_mutex;

static void port_asset_pending(void *context)
{
    (void)context;
    xSemaphoreGive(frame_signal);
}

static void port_asset_lock(void *context)
{
    (void)context;
    xSemaphoreTake(storage_mutex, portMAX_DELAY);
}

static void port_asset_unlock(void *context)
{
    (void)context;
    xSemaphoreGive(storage_mutex);
}

static void frame_task_main(void *argument)
{
    (void)argument;
    for (;;) {
        xSemaphoreTake(frame_signal, portMAX_DELAY);
        while (studio_asset_service()) {}
    }
}
)";

const char *const portPosix = R"(/* Platform example: Linux and other POSIX systems, with threads. It is a
 * whole program: the main thread runs the UI on a display that draws
 * nowhere, and a second thread writes data. Build it with every file of
 * ui_sources.txt, examples/app_example.c@STORAGE_FILE@ and LVGL, for example:
 *
 *   cc -std=c99 -I. -I<lvgl> -I<dir of lv_conf.h> \
 *      $(cat ui_sources.txt) examples/app_example.c@STORAGE_FILE@ \
 *      examples/port_posix.c <lvgl sources or library> -lpthread -lm
 *
 * Replace the display below with the driver of your screen (SDL, fbdev, DRM).
 * An example to copy from. Every export writes it again. */
#define _POSIX_C_SOURCE 200809L
#include "examples/app_example.h"
#include <pthread.h>
#include <stdio.h>
#include <time.h>

static pthread_mutex_t data_mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t wake_mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t wake_signal = PTHREAD_COND_INITIALIZER;
static bool ui_wanted;
static pthread_t ui_thread;

static void port_lock(void *context)
{
    (void)context;
    pthread_mutex_lock(&data_mutex);
}

static void port_unlock(void *context)
{
    (void)context;
    pthread_mutex_unlock(&data_mutex);
}

static bool port_is_ui_thread(void *context)
{
    (void)context;
    return pthread_equal(pthread_self(), ui_thread) != 0;
}

/* Runs in the thread that wrote the data. */
static void port_wake(void *context)
{
    (void)context;
    pthread_mutex_lock(&wake_mutex);
    ui_wanted = true;
    pthread_cond_signal(&wake_signal);
    pthread_mutex_unlock(&wake_mutex);
}

/* Sleeps until LVGL is due, or until port_wake. */
static void ui_sleep(uint32_t milliseconds)
{
    struct timespec until;
    clock_gettime(CLOCK_REALTIME, &until);
    until.tv_nsec += (long)(milliseconds % 1000u) * 1000000L;
    until.tv_sec += (time_t)(milliseconds / 1000u) + until.tv_nsec / 1000000000L;
    until.tv_nsec %= 1000000000L;
    pthread_mutex_lock(&wake_mutex);
    while (!ui_wanted && pthread_cond_timedwait(&wake_signal, &wake_mutex, &until) == 0) {}
    ui_wanted = false;
    pthread_mutex_unlock(&wake_mutex);
}
@POSIX_FRAMES@
@LOG@static const studio_port_t port = {
    .context = NULL,
    .lock = port_lock,
    .unlock = port_unlock,
    .is_ui_thread = port_is_ui_thread,
    .wake = port_wake,
@STORAGE@@POSIX_PORT@@LOG_PORT@};

/* ---- A display that draws nowhere ---- */
static uint8_t draw_buffer[STUDIO_WIDTH * 20 * 4];
#if LVGL_VERSION_MAJOR == 8
static lv_disp_draw_buf_t draw_state;
static lv_disp_drv_t driver;
static void flush(lv_disp_drv_t *display, const lv_area_t *area, lv_color_t *pixels)
{
    (void)area;
    (void)pixels;
    lv_disp_flush_ready(display);
}
#else
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels)
{
    (void)area;
    (void)pixels;
    lv_display_flush_ready(display);
}
#endif

static lv_obj_t *create_display(void)
{
#if LVGL_VERSION_MAJOR == 8
    lv_disp_draw_buf_init(&draw_state, draw_buffer, NULL, sizeof draw_buffer / sizeof(lv_color_t));
    lv_disp_drv_init(&driver);
    driver.hor_res = STUDIO_WIDTH;
    driver.ver_res = STUDIO_HEIGHT;
    driver.draw_buf = &draw_state;
    driver.flush_cb = flush;
    lv_disp_t *display = lv_disp_drv_register(&driver);
    return display ? lv_disp_get_scr_act(display) : NULL;
#else
    lv_display_t *display = lv_display_create(STUDIO_WIDTH, STUDIO_HEIGHT);
    if (!display) return NULL;
    lv_display_set_buffers(display, draw_buffer, NULL, sizeof draw_buffer, LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    return lv_display_get_screen_active(display);
#endif
}

/* ---- Another thread writes data ---- */
static volatile bool producing = true;

static void *producer_main(void *argument)
{
    const struct timespec pause = {0, 2000000L};
    (void)argument;
    for (int32_t step = 0; producing; ++step) {
        app_ui_demo_data(step);
        nanosleep(&pause, NULL);
    }
    return NULL;
}

int main(void)
{
    pthread_t producer;
    ui_thread = pthread_self();
    lv_init();
    lv_obj_t *screen = create_display();
    if (!screen) return 1;
@POSIX_CREATE@    const studio_status_t started = app_ui_start(screen, &port);
    if (started != STUDIO_OK) {
        printf("studio_start failed: %d\n", (int)started);
        return 2;
    }
    if (pthread_create(&producer, NULL, producer_main, NULL) != 0) return 3;
    /* A real program loops for ever. */
    for (int frame = 0; frame < 200; ++frame) {
        const studio_status_t status = studio_process();
        if (status != STUDIO_OK) printf("studio_process: %d\n", (int)status);
@VIDEO@        lv_tick_inc(5);
        lv_timer_handler();
        ui_sleep(5);
    }
    /* Stop the writers first, then the UI. */
    producing = false;
    pthread_join(producer, NULL);
@POSIX_STOP@    printf("page %u, %u on the stack\n", (unsigned)studio_current_page(), (unsigned)studio_stack_size());
    return 0;
}
)";

// ---- studio_port_t.log of the three platforms, for an export with diagnostics ----
const char *const logBoard = R"(/* Diagnostics: the lines of the UI, and what a fault does.
 * TODO: where a line goes, for example a UART or RTT:
 *   #define BOARD_LOG(text) board_uart_puts(text)
 * and what stops the program when the application called the UI against
 * its rules. In the debugger a breakpoint shows the caller, in the field a
 * reset is the usual answer. For a Cortex-M with CMSIS:
 *   #define BOARD_FAULT() __BKPT(0)
 *   #define BOARD_FAULT() NVIC_SystemReset()
 * The two below do nothing: the call that was wrong still returns its error. */
#ifndef BOARD_LOG
#define BOARD_LOG(text) ((void)(text))
#endif
#ifndef BOARD_FAULT
#define BOARD_FAULT() ((void)0)
#endif

/* @LOG_CALLER@ */
static void port_log(void *context, studio_log_level_t level, const char *message)
{
    (void)context;
    BOARD_LOG(message); /* one line, without a line end */
    if (level == STUDIO_LOG_FAULT) BOARD_FAULT();
}

)";

const char *const logPosix = R"(/* Diagnostics: the lines of the UI. Called by the UI thread only. */
static void port_log(void *context, studio_log_level_t level, const char *message)
{
    static const char *const levels[] = {"fault", "error", "warning", "info"};
    (void)context;
    fprintf(stderr, "studio %s: %s\n", levels[level], message);
    /* A fault means that the application called the UI against its rules.
     * To stop at the first one, where a debugger shows the caller, end the
     * program here: abort() from <stdlib.h>. */
}

)";

const char *const posixFrames = R"(
/* Animation frames are read by a thread of their own, so the UI thread
   never waits for the storage while an animation plays. */
static pthread_mutex_t storage_mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t frame_mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t frame_signal = PTHREAD_COND_INITIALIZER;
static bool frame_wanted, frames_running = true;

static void port_asset_pending(void *context)
{
    (void)context;
    pthread_mutex_lock(&frame_mutex);
    frame_wanted = true;
    pthread_cond_signal(&frame_signal);
    pthread_mutex_unlock(&frame_mutex);
}

static void port_asset_lock(void *context)
{
    (void)context;
    pthread_mutex_lock(&storage_mutex);
}

static void port_asset_unlock(void *context)
{
    (void)context;
    pthread_mutex_unlock(&storage_mutex);
}

static void *frame_main(void *argument)
{
    (void)argument;
    for (;;) {
        pthread_mutex_lock(&frame_mutex);
        while (!frame_wanted && frames_running) pthread_cond_wait(&frame_signal, &frame_mutex);
        const bool running = frames_running;
        frame_wanted = false;
        pthread_mutex_unlock(&frame_mutex);
        if (!running) return NULL;
        while (studio_asset_service()) {}
    }
}
)";
} // namespace

QString emitIntegration(const QJsonObject &project, bool video, bool readImages, bool readAhead,
                        QMap<QString, QByteArray> &files) {
    struct Page {
        QString id;
        QByteArray name;
    };
    QList<Page> pages;
    int confirms = 0;
    // The first control that reports each event, and how many do.
    struct Source {
        QString page, widget, type;
        int count = 0;
    };
    QMap<QString, Source> sources;
    QSet<QString> bound;
    const auto ids = files.value("firmware/studio_page_ids.h");
    for (const auto entry : project["pages"].toArray()) {
        const auto page = entry.toObject();
        const auto id = page["id"].toString();
        // The enumerator the exporter gave this page: the one whose comment is the ID.
        const auto marker = ", /* " + pageComment(id) + " */\n";
        const auto end = ids.indexOf(marker);
        const auto start = ids.lastIndexOf(' ', end) + 1;
        pages.append({id, end < 0 ? QByteArray() : ids.mid(start, end - start)});
        for (const auto item : page["widgets"].toArray()) {
            const auto w = item.toObject();
            for (const auto key : {"textSignal", "visibleSignal", "valueSignal", "enabledSignal", "colorSignal", "frameSignal"})
                bound.insert(w[key].toString());
            if (w["action"] == "confirm")
                ++confirms;
            const auto event = w["event"].toString();
            if (!event.isEmpty()) {
                auto &source = sources[event];
                if (!source.count++)
                    source = {id, w["id"].toString(), w["type"].toString(), 1};
            }
        }
    }
    const bool lvgl8 = studio::lvglMajor(project["lvgl"].toString()) == studio::LvglMajor::V8;
    const QByteArray screen = lvgl8 ? "lv_scr_act()" : "lv_screen_active()";

    // One line per data point the project defines, and per built-in one that
    // a page shows.
    QByteArray writes, sampleData, sampleValue;
    QStringList pointNames;
    for (const auto &point : dataPoints(project)) {
        if (point.builtin && !bound.contains(point.id))
            continue;
        const QByteArray constant = "STUDIO_DATA_" + point.id.toLatin1().toUpper();
        pointNames.append(QString::fromLatin1(constant));
        if (point.type == "text") {
            writes += "    /* Up to " + QByteArray::number(point.length) +
                      " bytes of UTF-8. The text is copied. */\n"
                      "    studio_data_set_text(" +
                      constant + ", step % 2 ? \"\" : \"-\");\n";
            continue;
        }
        const qint64 low = point.type == "bool" ? 0 : point.minimum;
        const qint64 high = point.type == "bool" ? 1 : point.maximum;
        // A value that is always inside the range, and moves when it can.
        const qint64 span = qMin<qint64>(high - low, 100);
        const qint64 base = low <= 0 && high >= span ? 0 : low;
        const QByteArray value = span > 0 ? QByteArray::number(base) + " + step % " + QByteArray::number(span + 1)
                                          : QByteArray::number(base);
        writes += point.type == "bool" ? QByteArray("    /* 0 or 1. */\n")
                  : point.builtin      ? QByteArray()
                                       : "    /* " + QByteArray::number(point.minimum) + " to " +
                                        QByteArray::number(point.maximum) + ". Outside that range: STUDIO_INVALID. */\n";
        writes += "    studio_data_set(" + constant + ", " + value + ");\n";
        if (sampleData.isEmpty()) {
            sampleData = constant;
            sampleValue = QByteArray::number(base);
        }
    }
    if (sampleData.isEmpty()) {
        sampleData = "STUDIO_DATA_TEMPERATURE";
        sampleValue = "0";
    }

    QByteArray header =
        "/* What the examples in this directory share. See app_example.c. */\n"
        "#ifndef STUDIO_APP_EXAMPLE_H\n#define STUDIO_APP_EXAMPLE_H\n\n#include \"studio_ui.h\"\n\n"
        "#ifdef __cplusplus\nextern \"C\" {\n#endif\n\n"
        "/* app_example.c */\n"
        "studio_status_t app_ui_start(lv_obj_t *host, const studio_port_t *port);\n"
        "void app_ui_demo_data(int32_t step);\n"
        "void app_ui_demo_pages(void);\n\n"
        "/* port_baremetal.c */\n"
        "void board_ui_run(void);\n"
        "void board_example_irq_handler(void);\n\n"
        "/* port_freertos.c */\n"
        "void board_ui_create_tasks(void);\n"
        "void board_example_sensor_task(void *argument);\n";
    if (readImages)
        header += "\n/* storage_stdio.c or storage_fatfs.c: one of the two */\n"
                  "bool storage_open(void *context);\n"
                  "bool storage_read(void *context, uint32_t offset, void *buffer, uint32_t size);\n"
                  "void storage_close(void *context);\n";
    if (video)
        header += "\n/* video_pump.c */\nstudio_status_t app_video_step(void);\n";
    header += "\n#ifdef __cplusplus\n}\n#endif\n#endif\n";

    QByteArray app =
        "/* Application example for this project: what to do when the user operates\n"
        " * the UI, and how to put data on it.\n"
        " *\n"
        " * Nothing in the generated directory needs this file, and every export\n"
        " * writes it again. Copy what you need into your own files and leave the\n"
        " * generated directory as it is. Your code then refers to the design by\n"
        " * STUDIO_EVENT_, STUDIO_DATA_ and STUDIO_PAGE_ names only, and the compiler\n"
        " * points at every line that uses one the design no longer has. */\n"
        "#include \"examples/app_example.h\"\n\n"
        "/* ---- What the user did ---------------------------------------------------\n"
        " * One function per event, called in the UI thread while LVGL handles the\n"
        " * touch. Keep it short. It may call studio_data_set and studio_post.\n"
        " *\n"
        " * The control already shows what the user set. The other widgets that show\n"
        " * the same data change when the application writes the data point, and\n"
        " * writing the old value again puts the control back. */\n";
    QByteArray registrations;
    for (auto it = sources.cbegin(); it != sources.cend(); ++it) {
        const auto &type = it->type;
        const char *value = type == "button"                    ? "It carries no value."
                            : type == "slider" || type == "arc" ? "event->value is the new value. event->held is true "
                                                                  "while the\n   control is still being dragged."
                            : type == "switch" || type == "checkbox" ? "event->value is 1 when it is on."
                            : type == "spinbox"                      ? "event->value is the new value."
                            : type == "textarea" ? "event->text is what was entered. Copy it before returning."
                                                 : "event->value is the chosen row, from 0.";
        const auto key = it.key().toLatin1();
        app += "\n/* " + type.toLatin1() + " " + hint(it->widget) + " on page " + hint(it->page) +
               (it->count > 1 ? " and " + QByteArray::number(it->count - 1) + " more" : QByteArray()) + ".\n   " +
               value + " */\nstatic void on_" + key +
               "(void *context, const studio_event_t *event)\n{\n    (void)context;\n    (void)event;\n"
               "    /* TODO */\n}\n";
        registrations += "    studio_on(STUDIO_EVENT_" + key.toUpper() + ", on_" + key + ", NULL);\n";
    }
    app += "\n/* ---- Which page is shown -------------------------------------------------\n"
           " * After studio_start and after every page change. Data written here is on\n"
           " * the page before it is drawn. STUDIO_EVENT_PAGE_LEAVE is its counterpart. */\n"
           "static void on_page_enter(void *context, const studio_event_t *event)\n"
           "{\n    (void)context;\n    switch ((studio_page_t)event->value) {\n";
    for (int i = 0; i < pages.size() && i < 8; ++i)
        if (!pages.at(i).name.isEmpty())
            app += "    case " + pages.at(i).name + ":\n        /* TODO: page " + hint(pages.at(i).id) +
                   " is shown. */\n        break;\n";
    if (pages.size() > 8)
        app += "    /* ... and " + QByteArray::number(pages.size() - 8) + " more: see studio_page_ids.h. */\n";
    app += "    default:\n        break;\n    }\n}\n\n"
           "/* ---- Start ---------------------------------------------------------------\n"
           " * UI thread, once LVGL is initialised and the display is registered. The\n"
           " * port is the platform part: see port_baremetal.c, port_freertos.c and\n"
           " * port_posix.c. A board with one main loop and nothing else may pass NULL"
           + QByteArray(readImages ? "\n * for everything but the storage members" : "") + ". */\n"
           "studio_status_t app_ui_start(lv_obj_t *host, const studio_port_t *port)\n{\n" +
           registrations +
           "    studio_on(STUDIO_EVENT_PAGE_ENTER, on_page_enter, NULL);\n"
           "    return studio_start(host, port);\n}\n\n"
           "/* ---- Data in -------------------------------------------------------------\n"
           " * Write a data point wherever the value arrives. The UI keeps the latest\n"
           " * value of each and shows it on every page that uses it. Writing faster\n"
           " * than the UI draws is fine: the values in between are skipped, and nothing\n"
           " * queues up. Who may write depends on studio_port_t.lock. */\n"
           "void app_ui_demo_data(int32_t step)\n{\n    if (step < 0) step = 0;\n" +
           writes +
           "}\n\n"
           "/* ---- Pages ---------------------------------------------------------------\n"
           " * Page requests wait in a small queue and keep their order.\n"
           " * STUDIO_QUEUE_FULL asks the caller to retry. */\n"
           "void app_ui_demo_pages(void)\n{\n";
    const auto other = pages.size() > 1 ? pages.at(1).name : pages.value(0).name;
    app += "    studio_post(STUDIO_PUSH, " + (other.isEmpty() ? QByteArray("0") : other) +
           "); /* show a page on top */\n"
           "    studio_post(STUDIO_BACK, 0); /* back to the page below */\n"
           "    studio_post(STUDIO_ROOT, 0); /* back to the first page */\n}\n";

    const QByteArray videoStep = video ? "        app_video_step();\n" : "";
    // An export without diagnostics keeps its examples as they were.
    const bool diagnostics = project["diagnostics"].toBool();
    auto fill = [&](const char *text, const QByteArray &storage) {
        return QByteArray(text)
            .replace("@LOG_PORT@", diagnostics ? "    .log = port_log,\n" : "")
            .replace("@SCREEN@", screen)
            .replace("@VIDEO@", videoStep)
            .replace("@SAMPLE_DATA@", sampleData)
            .replace("@SAMPLE_VALUE@", sampleValue)
            .replace("@STORAGE@", storage);
    };
    const QByteArray storage =
        readImages ? "    .read_asset = storage_read,\n    .asset_open = storage_open,\n    .asset_close = storage_close,\n"
                   : "";
    const QByteArray framePort = "    .asset_pending = port_asset_pending,\n    .asset_lock = port_asset_lock,\n"
                                 "    .asset_unlock = port_asset_unlock,\n";
    files.insert("firmware/examples/app_example.h", header);
    files.insert("firmware/examples/app_example.c", app);
    auto boardLog = [&](const char *caller) {
        return diagnostics ? QByteArray(logBoard).replace("@LOG_CALLER@", caller) : QByteArray();
    };
    files.insert("firmware/examples/port_baremetal.c",
                 fill(portBareMetal, storage)
                     .replace("@LOG@", boardLog("Called by the main loop only, never by an interrupt.")));
    files.insert("firmware/examples/port_freertos.c",
                 fill(portFreeRtos, storage)
                     .replace("@LOG@", boardLog("Called by the UI task only."))
                     .replace("@RTOS_INCLUDE@", readAhead ? "#include \"semphr.h\"\n" : "")
                     .replace("@RTOS_FRAMES@", readAhead ? rtosFrames : "")
                     .replace("@RTOS_PORT@", readAhead ? framePort : QByteArray())
                     .replace("@RTOS_CREATE@",
                              readAhead ? "    frame_signal = xSemaphoreCreateBinary();\n"
                                          "    storage_mutex = xSemaphoreCreateMutex();\n"
                                          "    xTaskCreate(frame_task_main, \"frames\", 1024, NULL, tskIDLE_PRIORITY + 1, NULL);\n"
                                        : ""));
    files.insert("firmware/examples/port_posix.c",
                 fill(QByteArray(portPosix).replace("@VIDEO@", "").constData(), storage)
                     .replace("@LOG@", diagnostics ? logPosix : "")
                     .replace("@STORAGE_FILE@", readImages ? " examples/storage_stdio.c" : "")
                     .replace("@POSIX_FRAMES@", readAhead ? posixFrames : "")
                     .replace("@POSIX_PORT@", readAhead ? framePort : QByteArray())
                     .replace("@POSIX_CREATE@",
                              readAhead ? "    pthread_t frames;\n"
                                          "    if (pthread_create(&frames, NULL, frame_main, NULL) != 0) return 3;\n"
                                        : "")
                     .replace("@POSIX_STOP@",
                              readAhead ? "    /* A frame may be in the middle of its read. */\n"
                                          "    while (studio_stop() == STUDIO_BUSY) ui_sleep(1);\n"
                                          "    pthread_mutex_lock(&frame_mutex);\n"
                                          "    frames_running = false;\n"
                                          "    pthread_cond_signal(&frame_signal);\n"
                                          "    pthread_mutex_unlock(&frame_mutex);\n"
                                          "    pthread_join(frames, NULL);\n"
                                        : "    studio_stop();\n"));
    if (readImages) {
        files.insert("firmware/examples/storage_stdio.c", storageStdio);
        files.insert("firmware/examples/storage_fatfs.c", storageFatfs);
    }
    if (video)
        files.insert("firmware/examples/video_pump.c", videoPump);

    QString notes = QStringLiteral(
        "\n## 接入方式\n\n"
        "生成目录整体只读，不需要复制或修改其中任何文件。业务代码写在你自己的文件里，"
        "只通过 studio_ui.h 里的函数和 STUDIO_EVENT_、STUDIO_DATA_、STUDIO_PAGE_ 这三组名字与界面打交道。"
        "设计里删掉或改名一个事件、数据点或页面后，用到它的那一行会直接编译报错。\n\n"
        "- 启动与循环：LVGL 初始化并注册显示后调用 studio_start，"
        "UI 循环里先调用 studio_process，再调用 lv_timer_handler。\n"
        "- 操作事件：用 studio_on(事件, 函数, 上下文) 给每个事件注册一个函数，studio_on_any 接收全部事件。"
        "函数在 UI 线程里执行，可以直接调用 studio_data_set 和 studio_post。本工程有 %1 种控件事件，"
        "另有页面进入 STUDIO_EVENT_PAGE_ENTER 和离开 STUDIO_EVENT_PAGE_LEAVE 两个事件。\n")
                        .arg(sources.size());
    if (!pointNames.isEmpty())
        notes += QStringLiteral("- 数据输入：studio_data_set、studio_data_set_text，数据点为 %1。"
                                "界面只保留每个数据点的最新值，写入不排队，写得比界面刷新快时中间值自动合并。\n")
                     .arg(pointNames.join(QStringLiteral("、")));
    notes += QStringLiteral("- 页面切换：studio_post(STUDIO_PUSH, 页面)、STUDIO_BACK、STUDIO_ROOT，"
                            "本工程共 %1 个页面，名字见 studio_page_ids.h。\n")
                 .arg(pages.size());
    if (confirms)
        notes += QStringLiteral("- “确认”按钮：本工程有 %1 个，点击后经 studio_port_t.on_confirm 交给业务。\n").arg(confirms);
    notes += QStringLiteral(
        "- 平台适配：studio_port_t 里的成员全部可选。只有一个主循环时传 NULL 即可。"
        "需要在中断或其他任务里写数据时，提供 lock 和 unlock 这一对临界区函数："
        "用关中断实现，数据写入和页面请求就可以在中断里调用；用互斥量实现，就可以在其他任务里调用。"
        "临界区只保护几条指令，不会跨越 LVGL 调用和存储读取。\n");
    notes += lvgl8 ? QStringLiteral("- LVGL 版本：本次按 LVGL 8 导出，可用于 8.3 和 8.4。")
                   : QStringLiteral("- LVGL 版本：本次按 LVGL 9 导出，可用于 9.1 至 9.5。");
    notes += QStringLiteral("版本之间的差异集中在 core/studio_lvgl.h，其他版本在编译时报错，"
                            "定义 STUDIO_LVGL_UNCHECKED 后可以自行尝试。两个大版本的接口不同，换大版本要重新导出。"
                            "lv_conf.h 里缺少界面需要的开关时，core/studio_check.h 会在编译时指出是哪一个。\n");
    if (project.contains("target"))
        notes += QStringLiteral("- 导出目标：这是目标 %1 的代码，其他目标在相邻的子目录里，各自独立。\n")
                     .arg(project["target"].toObject()["name"].toString());
    if (readImages)
        notes += QStringLiteral(
            "- 图片读取：提供 read_asset 一个函数即可。再提供 asset_open 和 asset_close 时，"
            "界面会在首次读取时打开文件、校验是否属于本次导出，读取失败后关闭重开再试一次；"
            "asset_chunk 限制单次读取长度。examples/storage_stdio.c（C 标准库文件接口）和 "
            "examples/storage_fatfs.c（FatFs）是可直接加入工程的现成实现。\n");
    if (readAhead)
        notes += QStringLiteral(
            "- 动图后台预读：提供 asset_pending 并另建一个任务，在被唤醒后循环调用 studio_asset_service。"
            "同时使用 asset_open 时还要提供 asset_lock 和 asset_unlock。不提供 asset_pending 时仍由 UI 线程逐帧读取。\n");
    if (video)
        notes += QStringLiteral("- 视频：examples/video_pump.c 是取帧循环的示例，需要实现三个 board_ 函数。\n");
    if (diagnostics)
        notes += QStringLiteral(
            "- 诊断信息：三个 port_ 示例里的 port_log 就是 studio_port_t.log 的写法，"
            "说明见下面的“诊断信息”一节。\n");
    notes += QStringLiteral(
        "\nexamples 目录是示例，不在 ui_sources 里，也不需要加入工程：\n\n"
        "- app_example.c：本工程每个事件一个处理函数、每个数据点一行写入、页面切换的写法。\n"
        "- port_baremetal.c：裸机主循环，中断里写数据。\n"
        "- port_freertos.c：FreeRTOS，UI 任务加其他任务写数据。\n"
        "- port_posix.c：Linux 等 POSIX 系统，可直接编译运行的完整程序。\n"
        "\n这些示例每次导出都会按最新设计重写，需要的部分请抄到自己的文件里。\n");
    return notes;
}
} // namespace studio

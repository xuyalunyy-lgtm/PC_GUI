#include "integration_notes.h"

namespace studio {
QString integrationNotes(const QJsonObject &project, const IntegrationInfo &info) {
    QString notes =
        QStringLiteral(
            "\n## 接入方式\n\n"
            "生成目录整体只读，不需要复制或修改其中任何文件。业务代码写在你自己的文件里，"
            "只通过 studio_ui.h 里的函数和 STUDIO_EVENT_、STUDIO_DATA_、STUDIO_PAGE_ 这三组名字与界面打交道。"
            "设计里删掉或改名一个事件、数据点或页面后，用到它的那一行会直接编译报错。\n\n"
            "- 启动与循环：LVGL 初始化并注册显示后调用 studio_start，"
            "UI 循环里先调用 studio_process，再调用 lv_timer_handler。\n"
            "- 操作事件：用 studio_on(事件, 函数, 上下文) 给每个事件注册一个函数，studio_on_any "
            "接收全部事件。"
            "函数在 UI 线程里执行，可以直接调用 studio_data_set 和 studio_post。本工程有 %1 种控件事件，"
            "另有页面进入 STUDIO_EVENT_PAGE_ENTER 和离开 STUDIO_EVENT_PAGE_LEAVE 两个事件。\n")
            .arg(info.events);
    if (!info.pointNames.isEmpty())
        notes +=
            QStringLiteral("- 数据输入：studio_data_set、studio_data_set_text，数据点为 %1。"
                           "界面只保留每个数据点的最新值，写入不排队，写得比界面刷新快时中间值自动合并。\n")
                .arg(info.pointNames.join(QStringLiteral("、")));
    notes += QStringLiteral("- 页面切换：studio_post(STUDIO_PUSH, 页面)、STUDIO_BACK、STUDIO_ROOT，"
                            "本工程共 %1 个页面，名字见 studio_page_ids.h。\n")
                 .arg(info.pages);
    if (info.confirms)
        notes +=
            QStringLiteral("- “确认”按钮：本工程有 %1 个，点击后经 studio_port_t.on_confirm 交给业务。\n")
                .arg(info.confirms);
    notes += QStringLiteral(
        "- 平台适配：studio_port_t 里的成员全部可选。只有一个主循环时传 NULL 即可。"
        "需要在中断或其他任务里写数据时，提供 lock 和 unlock 这一对临界区函数："
        "用关中断实现，数据写入和页面请求就可以在中断里调用；用互斥量实现，就可以在其他任务里调用。"
        "临界区只保护几条指令，不会跨越 LVGL 调用和存储读取。\n");
    notes += info.lvgl8 ? QStringLiteral("- LVGL 版本：本次按 LVGL 8 导出，可用于 8.3 和 8.4。")
                        : QStringLiteral("- LVGL 版本：本次按 LVGL 9 导出，可用于 9.1 至 9.5。");
    notes +=
        QStringLiteral("版本之间的差异集中在 core/studio_lvgl.h，其他版本在编译时报错，"
                       "定义 STUDIO_LVGL_UNCHECKED 后可以自行尝试。两个大版本的接口不同，换大版本要重新导出。"
                       "lv_conf.h 里缺少界面需要的开关时，core/studio_check.h 会在编译时指出是哪一个。\n");
    if (project.contains("target"))
        notes += QStringLiteral("- 导出目标：这是目标 %1 的代码，其他目标在相邻的子目录里，各自独立。\n")
                     .arg(project["target"].toObject()["name"].toString());
    if (info.readImages)
        notes +=
            QStringLiteral("- 图片读取：提供 read_asset 一个函数即可。再提供 asset_open 和 asset_close 时，"
                           "界面会在首次读取时打开文件、校验是否属于本次导出，读取失败后关闭重开再试一次；"
                           "asset_chunk 限制单次读取长度。examples/storage_stdio.c（C 标准库文件接口）和 "
                           "examples/storage_fatfs.c（FatFs）是可直接加入工程的现成实现。\n");
    if (info.readAhead)
        notes += QStringLiteral(
            "- 动图后台预读：提供 asset_pending 并另建一个任务，在被唤醒后循环调用 studio_asset_service。"
            "同时使用 asset_open 时还要提供 asset_lock 和 asset_unlock。不提供 asset_pending 时仍由 UI "
            "线程逐帧读取。\n");
    if (info.video)
        notes +=
            QStringLiteral("- 视频：examples/video_pump.c 是取帧循环的示例，需要实现三个 board_ 函数。\n");
    if (info.diagnostics)
        notes += QStringLiteral("- 诊断信息：三个 port_ 示例里的 port_log 就是 studio_port_t.log 的写法，"
                                "说明见下面的“诊断信息”一节。\n");
    notes +=
        QStringLiteral("\nexamples 目录是示例，不在 ui_sources 里，也不需要加入工程：\n\n"
                       "- app_example.c：本工程每个事件一个处理函数、每个数据点一行写入、页面切换的写法。\n"
                       "- port_baremetal.c：裸机主循环，中断里写数据。\n"
                       "- port_freertos.c：FreeRTOS，UI 任务加其他任务写数据。\n"
                       "- port_posix.c：Linux 等 POSIX 系统，可直接编译运行的完整程序。\n"
                       "\n这些示例每次导出都会按最新设计重写，需要的部分请抄到自己的文件里。\n");
    return notes;
}

QString dictionaryNotes(int coded, const QStringList &bare) {
    QString notes = QStringLiteral(
        "\n## 数据字典\n\n"
        "本工程开启了“导出数据字典”。数据从哪条链路来都用同一组函数，按标识或编号找到数据点，"
        "不需要知道枚举值：\n\n"
        "- studio_data_find(\"标识\") 和 studio_data_from_code(编号) 返回数据点，找不到时返回 "
        "STUDIO_DATA_COUNT。studio_data_info 给出标识、编号、类型和范围，studio_event_name 给出事件名称。\n"
        "- studio_data_set_from_text(数据点, \"文本\") 把以文本形式收到的值写入：整数和开关是十进制数，"
        "开关另可用 true、false、on、off，文本数据点原样写入。格式不对或超出范围返回 STUDIO_INVALID。\n"
        "- 枚举值跟随设计里的顺序，增删或移动数据点后会变。编号在“管理数据点…”里填写，"
        "不改就不会变：链路上只传标识或编号。\n\n"
        "与 firmware 目录并列的三个文件交给链路另一端，不加入本机固件：\n\n"
        "- studio_dictionary.csv：数据点、事件和页面清单，可用表格软件打开。\n"
        "- studio_dictionary.json：同样的内容，供脚本和上位机程序读取。\n"
        "- studio_dictionary.h：不依赖 LVGL 的头文件，另一颗 MCU 的固件可以直接包含。"
        "STUDIO_CODE_<标识> 是编号，STUDIO_MIN_、STUDIO_MAX_ 是整数的范围，STUDIO_BYTES_ "
        "是文本的字节数，STUDIO_EVENTID_<事件> 是事件序号。\n\n");
    notes += QStringLiteral("本工程有 %1 个数据点带编号。").arg(coded);
    if (!bare.isEmpty())
        notes += QStringLiteral("没有编号的 %1 个只能按标识访问：%2%3。")
                     .arg(bare.size())
                     .arg(bare.mid(0, 8).join(QStringLiteral("、")),
                          bare.size() > 8 ? QStringLiteral(" 等") : QString());
    notes += QStringLiteral(
        "temperature、alarm、door 三个内置数据点没有编号。事件序号按事件名称排序，"
        "增删事件后会变，链路另一端要用新的 studio_dictionary.h 重新编译。"
        "page_enter、page_leave 两个事件的值是页面序号，按设计里的页面顺序排列，增删或移动页面后会变："
        "清单里列出了每个页面的序号，对端固件可以直接包含 firmware/studio_page_ids.h，它同样不依赖 LVGL。\n\n"
        "examples/bridge_text.c（文本行）和 examples/bridge_binary.c（8 字节定长帧）是与链路无关的示例，"
        "声明在 examples/bridge.h，不在 ui_sources 里：用哪一个，就把那个 .c 文件加入固件工程。"
        "把收到的字节交给 bridge_text_feed 或 bridge_binary_feed，"
        "事件经 bridge_text_start 或 bridge_binary_start 登记的发送函数送出：\n\n"
        "- HTTP：在请求处理函数里把请求体交给 bridge_text_feed，每行一条“标识=值”，末尾补一个换行。"
        "返回值是被拒绝的行数，可据此回 200 或 400。事件行在发送函数里先存起来，"
        "等客户端来取，或经 WebSocket、SSE 推送。\n"
        "- BLE：在写特征值的回调里把收到的字节交给 bridge_binary_feed，在发送函数里用通知发出事件帧。"
        "一帧 8 字节，默认 MTU 下不用分包。也可以用 bridge_text_feed 收发文本行。\n"
        "- 串口（另一颗 MCU）：在接收任务里把收到的字节交给 bridge_binary_feed 或 "
        "bridge_text_feed，发送函数把字节放进发送队列。对端固件包含 studio_dictionary.h，"
        "用 STUDIO_CODE_ 填帧。\n"
        "- 同一颗芯片上的代码不需要字典，直接调用 studio_data_set(STUDIO_DATA_<标识>, 值)。\n\n"
        "feed 函数同一时间只由一个任务调用，并遵守 studio_data_set 的线程规则："
        "studio_port_t.lock 用关中断实现时才可以在接收中断里调用。"
        "发送函数在 UI 线程里被调用，只做入队，不要等待链路。"
        "三个字典文件每次导出都会重写，请不要直接修改。\n");
    return notes;
}
} // namespace studio

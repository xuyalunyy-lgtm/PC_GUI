#include "page_inspector.h"
#include "document.h"
#include "window_controls.h"
#include "../../export/firmware_assets.h"
#include <QCheckBox>
#include <QFormLayout>
#include <QLabel>
#include <QScopedValueRollback>
#include <QScrollArea>
#include <QStackedWidget>

namespace studio {
using namespace controls;

QWidget *PageInspector::setup(QStackedWidget *stack) {
    auto page = new QWidget;
    page->setObjectName("pageInspector");
    auto layout = new QVBoxLayout(page);
    auto title = new QLabel("当前页面");
    title->setObjectName("pageTitle");
    layout->addWidget(title);
    auto form = new QFormLayout;
    form->setFieldGrowthPolicy(QFormLayout::AllNonFixedFieldsGrow);
    form->setLabelAlignment(Qt::AlignLeft | Qt::AlignVCenter);
    form->setSpacing(8);
    layout->addLayout(form);
    pageName = new QLineEdit;
    pageName->setObjectName("pageName");
    pageColor = colorField("页面背景色");
    pageColor->setObjectName("pageColor");
    pageInitial = new QCheckBox("设为起始页");
    pageInitial->setObjectName("pageInitial");
    form->addRow("页面名称", pageName);
    form->addRow("背景色", pageColor);
    form->addRow("", pageInitial);
    auto settings = new QLabel("所有页面");
    settings->setProperty("caption", true);
    form->addRow(settings);
    pageWidth = integer(1, 2048);
    pageHeight = integer(1, 2048);
    pageWidth->setObjectName("pageWidth");
    pageHeight->setObjectName("pageHeight");
    pageWidth->setSuffix(" px");
    pageHeight->setSuffix(" px");
    form->addRow("屏幕宽度", pageWidth);
    form->addRow("屏幕高度", pageHeight);
    depth = integer(0, 16);
    depth->setObjectName("keepParents");
    form->addRow("保留父页层数", depth);
    depth->setToolTip("切页后保留在内存里的父页面层数，0 表示不保留");
    imageFormat = new QComboBox; // one list per LVGL version, see refresh
    imageFormat->setObjectName("imageFormat");
    form->addRow("图片格式", imageFormat);
    imageFormat->setToolTip(
        "图片、动图和视频封面导出成什么像素格式。没有透明像素且控件透明度为 255 的图用不透明格式，"
        "其余的用带透明度的格式。\n"
        "RGB565：每像素 2 字节，透明图 3 字节（RGB565 + A8）。16 位屏选它，Flash、RAM 和绘制耗时都最少。\n"
        "RGB565（透明图用 ARGB8888）：透明图每像素 4 字节，半透明边缘按 8 位颜色混合。\n"
        "RGB888：每像素 3 字节，透明图 4 字节。24 位或 32 位屏选它，保留 8 位颜色。\n"
        "ARGB8888：所有图每像素 4 字节。\n"
        "LVGL 8.4 的图片格式跟随 LV_COLOR_DEPTH，只有 RGB565。预览会按所选格式绘制");
    imageAccess = choices({{"直接寻址 Flash", "direct"},
                           {"读入 RAM（SD 卡 / 外部 Flash）", "read"},
                           {"读入 RAM，动图后台预读", "readahead"}});
    imageAccess->setObjectName("imageAccess");
    form->addRow("图片读取", imageAccess);
    imageAccess->setToolTip(
        "图片放在 SD 卡或不能直接寻址的外部 Flash 时选“读入 RAM”：导出一个图片文件和读取回调，"
        "片内 Flash 只放代码和字库。页面创建时把图片读入 RAM，动图逐帧读取，设备 RAM 估算随之变化。\n"
        "“动图后台预读”由另一个任务提前读好下一帧，播放动图时界面不等存储，每个动图多占一帧 RAM，"
        "需要 RTOS");
    imageCompression = choices({{"不压缩", "none"}, {"LZ4 无损压缩", "lz4"}});
    imageCompression->setObjectName("imageCompression");
    imageCompression->setToolTip(
        "仅用于读入 RAM。图片、动图各帧和视频封面独立压缩，节省不足 1/8 的帧保留原样。");
    form->addRow("图片压缩", imageCompression);
    imageSwap = choices({{"先读完再替换（不花屏）", "staged"}, {"原地读取（最省 RAM）", "inplace"}});
    imageSwap->setObjectName("imageSwap");
    form->addRow("换帧方式", imageSwap);
    imageSwap->setToolTip(
        "图片读入 RAM 时，动图换帧和恢复视频封面如何读取。\n"
        "“先读完再替换”把新画面读到临时缓冲，读完整才显示，读取失败时保留上一幅完整画面，"
        "换帧瞬间多占一帧 RAM 并多一次拷贝。\n"
        "“原地读取”直接读进正在显示的缓冲，不多占内存也不拷贝，读取失败时可能短暂出现半帧画面。"
        "RAM 紧张、存储可靠的板子选这一项");
    fontBpp = choices({{"8 位（256 级）", "8"}, {"4 位（16 级，字库约减半）", "4"}});
    fontBpp->setObjectName("fontBpp");
    form->addRow("字库灰度", fontBpp);
    fontBpp->setToolTip(
        "导出的字形每个像素占多少位。\n"
        "8 位：256 级灰度，文字边缘最平滑。\n"
        "4 位：16 级灰度，字形数据约为 8 位的一半，文字边缘的过渡略粗，小字号和细笔画上更容易看出来。"
        "格式与 LVGL 自带的 4 位字体相同，LVGL 8 和 9 都能直接绘制。\n"
        "预览、逐页核对和 Flash 估算都按所选的灰度计算");
    diagnostics = new QCheckBox("导出日志和运行统计");
    diagnostics->setObjectName("diagnostics");
    form->addRow("诊断信息", diagnostics);
    diagnostics->setToolTip(
        "板子上出问题时，让生成的界面说出原因：平台回调 studio_port_t.log 逐行收到英文文本，"
        "包括启动失败、页面创建失败、存储读取失败和重试、请求被丢弃、数据被拒绝，以及业务代码违反接口约定"
        "（级别 FAULT，可在回调里打断点或复位）。studio_stats 读取数据写入、事件、页面创建、队列、存储读取、"
        "最长耗时和 LVGL 堆峰值的计数。\n"
        "勾选后生成代码约多 4 KB、RAM 约多 0.3 "
        "KB（Cortex-M，-Os）。不勾选时这些代码、文本和计数器都不参与编译；"
        "已经导出的代码也可以用编译选项 -DSTUDIO_DIAGNOSTICS=1 临时打开。所有导出目标共用这一项");
    bindSettings();
    auto targets = button("导出目标…", layout);
    targets->setObjectName("manageTargets");
    targets->setToolTip(
        "同一份设计导出给多块板子：每个目标可以有自己的屏幕尺寸、LVGL 版本、图片格式、读取方式和字库灰度，"
        "导出时各占一个子目录");
    connect(targets, &QPushButton::clicked, this, &PageInspector::editTargets);
    auto hint = new QLabel("点选画布上的控件可编辑属性，按住 Ctrl 可多选。");
    hint->setWordWrap(true);
    hint->setProperty("muted", true);
    layout->addSpacing(8);
    layout->addWidget(hint);
    layout->addStretch();
    auto scroll = new QScrollArea;
    scroll->setWidgetResizable(true);
    scroll->setWidget(page);
    stack->addWidget(scroll);
    return page;
}

void PageInspector::bindSettings() {
    auto apply = [this] {
        if (updating || !doc.selection().isEmpty())
            return;
        if (pageName->text().trimmed().isEmpty()) {
            status("页面名称不能为空。");
            refresh();
            return;
        }
        if (!doc.configurePage(pageName->text(), pageColor->text(), pageInitial->isChecked(),
                               {pageWidth->value(), pageHeight->value()}))
            refresh();
    };
    for (auto edit : {pageName, pageColor})
        connect(edit, &QLineEdit::editingFinished, this, apply);
    for (auto box : {pageWidth, pageHeight})
        connect(box, &QSpinBox::valueChanged, this, apply);
    connect(pageInitial, &QCheckBox::clicked, this, apply);
    connect(depth, &QSpinBox::valueChanged, this, [this](int n) {
        if (!updating && !doc.changeProject({{"keepParents", n}}))
            refresh();
    });
    connect(imageFormat, &QComboBox::activated, this, [this] {
        const auto value = imageFormat->currentData().toString();
        // Against what is shown, like the font depth below.
        if (value != firmware::imageFormat(doc.shownProject()).id &&
            !doc.changeProject({{"imageFormat", value}}))
            refresh();
    });
    connect(imageAccess, &QComboBox::activated, this, [this] {
        const auto value = imageAccess->currentData().toString();
        if (value != doc.shownProject()["imageAccess"].toString("direct") &&
            !doc.changeProject({{"imageAccess", value}}))
            refresh();
    });
    connect(imageCompression, &QComboBox::activated, this, [this] {
        const auto value = imageCompression->currentData().toString();
        if (!updating && value != readSettings(doc.shownProject()).imageCompression &&
            !doc.changeProject(
                {{"imageCompression", value == "none" ? QJsonValue(QJsonValue::Null) : QJsonValue(value)}}))
            refresh();
    });
    connect(imageSwap, &QComboBox::activated, this, [this] {
        const auto value = imageSwap->currentData().toString();
        // The default is not written, so older projects stay as they are.
        if (value != doc.shownProject()["imageSwap"].toString("staged") &&
            !doc.changeProject(
                {{"imageSwap", value == "staged" ? QJsonValue(QJsonValue::Null) : QJsonValue(value)}}))
            refresh();
    });
    connect(fontBpp, &QComboBox::activated, this, [this] {
        const int value = fontBpp->currentData().toInt();
        // The default is not written, so older projects stay as they are.
        // Against what is shown: a choice made in the view of an export target
        // reaches the document, which refuses it, and the box shows the target again.
        if (value != firmware::glyphBits(doc.shownProject()) &&
            !doc.changeProject({{"fontBpp", value == 8 ? QJsonValue(QJsonValue::Null) : QJsonValue(value)}}))
            refresh();
    });
    connect(diagnostics, &QCheckBox::clicked, this, [this](bool on) {
        // Off is not written, so a project that never used it stays as it is.
        if (!updating && on != doc.project()["diagnostics"].toBool() &&
            !doc.changeProject({{"diagnostics", on ? QJsonValue(true) : QJsonValue(QJsonValue::Null)}}))
            refresh();
    });
}

void PageInspector::refresh() {
    QScopedValueRollback<bool> guard(updating, true);
    pageName->setText(doc.page()["name"].toString());
    pageColor->setText(doc.page()["bg"].toString());
    pageInitial->setChecked(doc.pageId() == doc.project()["initialPage"].toString());
    pageInitial->setEnabled(!pageInitial->isChecked());
    pageWidth->setValue(doc.size().width());
    pageHeight->setValue(doc.size().height());
    depth->setValue(doc.project()["keepParents"].toInt());
    // What is shown: an export target can have image settings of its own.
    const auto &project = doc.shownProject();
    const auto settings = readSettings(project);
    // An older project can have a layout that is no longer offered.
    auto formats = firmware::imageFormats(doc.version());
    const auto format = firmware::imageFormat(project);
    const bool listed = std::any_of(formats.cbegin(), formats.cend(),
                                    [&](const firmware::ImageFormat &f) { return f.id == format.id; });
    if (!listed)
        formats.append(format);
    bool same = imageFormat->count() == formats.size();
    for (int i = 0; same && i < formats.size(); ++i)
        same = imageFormat->itemData(i) == formats.at(i).id;
    if (!same) {
        imageFormat->clear();
        for (const auto &choice : formats)
            imageFormat->addItem(choice.label, choice.id);
    }
    choose(imageFormat, format.id);
    imageFormat->setEnabled(formats.size() > 1);
    choose(imageAccess, settings.imageAccess);
    choose(imageCompression, settings.imageCompression);
    imageCompression->setEnabled(settings.readsImages());
    choose(imageSwap, settings.imageSwap);
    // Pixels that the display reads straight from Flash are never replaced.
    imageSwap->setEnabled(imageAccess->currentData() != "direct");
    choose(fontBpp, QString::number(settings.fontBpp));
    diagnostics->setChecked(settings.diagnostics);
}
} // namespace studio

#include "catalog.h"
#include "document.h"
#include "scene.h"
#include <QRect>
#include <QImage>
#include <QPainter>

namespace studio {
const QList<Control> &catalog() {
    static const QList<Control> items{
        {"label", "文字", "基础", {104, 30}, "设备状态"},
        {"button", "按钮", "基础", {112, 36}, "确定"},
        {"box", "卡片", "基础", {132, 64}, ""},
        {"line", "分隔线", "基础", {136, 4}, ""},
        {"image", "图片", "基础", {52, 52}, ""},
        {"spangroup", "富文本", "基础", {170, 46}, "设备\t在线"},
        {"bar", "进度条", "指示", {156, 16}, "", 65},
        {"led", "指示灯", "指示", {32, 32}, "", 90},
        {"arc", "圆弧", "指示", {92, 92}, "", 72},
        {"spinner", "加载动画", "指示", {54, 54}, ""},
        {"scale", "刻度盘", "指示", {112, 112}, "", 73},
        {"meter", "指针仪表", "指示", {112, 112}, "", 43},
        {"switch", "开关", "输入", {58, 30}, "", 1},
        {"checkbox", "复选框", "输入", {146, 32}, "自动模式", 1},
        {"slider", "滑动条", "输入", {152, 18}, "", 48},
        {"dropdown", "下拉列表", "输入", {142, 36}, "自动\n手动\n休眠"},
        {"roller", "滚轮选择", "输入", {120, 96}, "慢速\n正常\n快速", 1},
        {"spinbox", "数值输入", "输入", {124, 38}, "", 25},
        {"textarea", "文本输入", "输入", {166, 48}, "设备 01"},
        {"keyboard", "键盘", "输入", {288, 128}, ""},
        {"list", "列表", "数据与导航", {164, 120},
         "设备概览\n运行记录\n系统设置\n传感器\n网络连接\n电源管理\n显示设置\n声音设置\n日期与时间\n诊断信息\n固件版本\n关于设备"},
        {"table", "表格", "数据与导航", {202, 120}, "通道\t温度\n一号\t36 °C\n二号\t42 °C"},
        {"chart", "折线图", "数据与导航", {188, 106}, "16,24,12,47,64,41,62,89,65,78"},
        {"tabview", "选项卡", "数据与导航", {224, 122}, "首页\n详情\n设置"},
        {"tileview", "平铺视图", "数据与导航", {212, 108}, "温度\n湿度\n记录"},
        {"container", "容器", "布局", {224, 132}, ""},
        {"custom_container", "自定义容器", "布局", {224, 132}, ""}};
    return items;
}
QString controlName(const QString &type) {
    if (type == "component")
        return "组件";
    for (auto &c : catalog())
        if (c.type == type)
            return c.name;
    return type;
}
QString layerName(const QJsonObject &node) {
    if (node.isEmpty())
        return {};
    const auto name = node.value("name").toString().simplified();
    if (!name.isEmpty())
        return name;
    const auto type = kindOf(node);
    QString label = controlName(type);
    if (type == "image") {
        if (!node.value("videoId").toString().isEmpty())
            label = "视频";
        else if (!node.value("frames").toArray().isEmpty())
            label = "动图";
    }
    // Keep the serial number of generated IDs, without exposing the storage
    // path or replacing the ID used for binding, selection and export.
    const auto id = node.value("id").toString();
    auto first = id.size();
    while (first > 0 && id.at(first - 1).isDigit())
        --first;
    if (first < id.size())
        label += " " + id.mid(first);
    if (type == "label" || type == "button" || type == "box" || type == "checkbox" || type == "textarea" ||
        type == "spangroup") {
        auto title = node.value("text").toString().section('\n', 0, 0).simplified();
        if (!title.isEmpty())
            return first < id.size() ? label + " · " + title : title;
    }
    return label;
}
QJsonObject newControl(QString type, const QString &id) {
    for (auto &c : catalog()) {
        if (type != c.type)
            continue;
        auto w = makeWidget(id, type, QRect({0, 0}, c.size), c.content, "#e0eaf8", "#2162cc", 16);
        if (type == "label" || type == "spangroup" || type == "textarea" || type == "table")
            w["fg"] = "#172b49";
        if (type == "button") {
            w["bg"] = "#2366d4";
            w["fg"] = "#ffffff";
        }
        if (type == "led")
            w["fg"] = "#18a875";
        if (type == "image") {
            QImage image(c.size, QImage::Format_RGBA8888);
            image.fill(Qt::transparent);
            {
                QPainter p(&image);
                p.setRenderHint(QPainter::Antialiasing);
                p.setPen(Qt::NoPen);
                p.setBrush(QColor("#296ce2"));
                p.drawEllipse(2, 2, 48, 48);
                p.setPen(QPen(Qt::white, 4, Qt::SolidLine, Qt::RoundCap));
                p.drawLine(15, 26, 23, 34);
                p.drawLine(23, 34, 38, 18);
            }
            w["pixels"] = QString::fromLatin1(
                QByteArray(reinterpret_cast<const char *>(image.constBits()), image.sizeInBytes())
                    .toBase64());
            w["imageWidth"] = image.width();
            w["imageHeight"] = image.height();
        }
        if (isGroup(type)) {
            w["layout"] = "absolute";
            w["widgets"] = QJsonArray{};
            w["columns"] = 2;
            w["gap"] = 6;
            w["padding"] = 8;
            if (type == "custom_container")
                w["opacity"] = 0;
        }
        if (usesRange(type)) {
            w["min"] = 0;
            w["max"] = 100;
        }
        if (type != "label" && type != "box" && type != "button")
            w["value"] = c.value;
        return w;
    }
    return {};
}
QJsonObject blankProject() {
    auto project = exampleProject();
    QJsonObject page{{"id", "home"}, {"name", "首页"}, {"bg", "#f7f9fd"}, {"widgets", QJsonArray{}}};
    project["pages"] = QJsonArray{page};
    return project;
}
QJsonObject galleryProject() {
    auto project = blankProject();
    project["width"] = 640;
    project["height"] = 480;
    QJsonArray pages;
    auto page = [&](QString id, QString name, QJsonArray widgets) {
        pages.append(QJsonObject{{"id", id}, {"name", name}, {"bg", "#f5f8fc"}, {"widgets", widgets}});
    };
    auto item = [](QString type, int x, int y, QString id = {}) {
        auto w = newControl(type, id.isEmpty() ? type : id);
        w["x"] = x;
        w["y"] = y;
        return w;
    };
    auto heading = [&](QString title) {
        auto w = item("label", 16, 12, "heading");
        w["w"] = 608;
        w["text"] = title;
        w["fontSize"] = 22;
        return w;
    };
    auto nav = [&](QString dest) {
        auto w = item("button", -48, -23, "next");
        w["anchorX"] = "end";
        w["anchorY"] = "end";
        w["action"] = dest == "back" ? "back" : "push";
        w["target"] = dest == "back" ? "" : dest;
        w["text"] = dest == "back" ? "返回" : "下一页";
        return w;
    };
    auto image = item("image", 56, 72);
    image["w"] = 67;
    image["h"] = 67;
    image["opacity"] = 198;
    auto card = item("box", 38, 56);
    card["w"] = 558;
    card["h"] = 102;
    card["bg"] = "#e4edfb";
    card["radius"] = 16;
    page("home", "指示与反馈",
         {heading("设备监控"), card, image, item("spangroup", 154, 88), item("bar", 342, 86),
          item("led", 532, 80), item("line", 358, 124), item("arc", 43, 230), item("spinner", 184, 245),
          item("scale", 300, 215), item("meter", 465, 215), nav("input")});
    auto keyboard = item("keyboard", 56, 230);
    keyboard["inputId"] = "textarea";
    keyboard["value"] = 2;
    page("input", "输入与选择",
         {heading("设备设置"), item("switch", 58, 85), item("checkbox", 166, 86), item("slider", 385, 92),
          item("textarea", 45, 151), item("dropdown", 250, 151), item("spinbox", 442, 151),
          item("roller", 435, 236), keyboard, nav("data")});
    page("data", "数据与导航",
         {heading("采集记录"), item("table", 35, 68), item("list", 254, 68), item("chart", 432, 75),
          item("tabview", 56, 232), item("tileview", 366, 238), nav("layout")});
    auto a = item("label", 0, 0, "caption");
    a["text"] = "一号通道";
    auto b = item("bar", 0, 0, "level");
    b["grow"] = 1;
    auto c = item("switch", 0, 0, "power");
    auto def = QJsonObject{{"id", "channel"}, {"name", "通道状态"}, {"widgets", QJsonArray{a, b, c}}};
    auto stack = item("container", 32, 65, "channels");
    stack["layout"] = "column";
    stack["align"] = "stretch";
    stack["padding"] = 12;
    stack["gap"] = 12;
    stack["w"] = 576;
    stack["h"] = 165;
    auto first = item("box", 0, 0, "first");
    first["type"] = "component";
    first["componentId"] = "channel";
    first["layout"] = "row";
    first["bg"] = "#ffffff";
    first["align"] = "center";
    first["gap"] = 14;
    first["padding"] = 16;
    first["w"] = 552;
    auto root = first;
    root["type"] = "container";
    root.remove("componentId");
    def["root"] = root;
    project["components"] = QJsonArray{def};
    stack["name"] = "通道列表";
    first["name"] = "一号通道";
    auto second = first;
    second["id"] = "second";
    second["overrides"] = QJsonObject{{"caption", QJsonObject{{"text", "二号通道"}}},
                                      {"level", QJsonObject{{"value", 28}, {"fg", "#13a880"}}}};
    second["name"] = "二号通道";
    stack["widgets"] = QJsonArray{first, second};
    auto grid = item("custom_container", 32, 250, "grid");
    grid["w"] = 576;
    grid["h"] = 134;
    grid["layout"] = "grid";
    grid["columns"] = 2;
    grid["gap"] = 12;
    auto button = item("button", 0, 0, "open");
    button["text"] = "查看记录";
    button["action"] = "push";
    button["target"] = "data";
    auto back = button;
    back["text"] = "返回首页";
    back["target"] = "home";
    back["id"] = "home";
    grid["widgets"] = QJsonArray{button, back};
    page("layout", "组件与布局", {heading("通道管理"), stack, grid, nav("back")});
    project["pages"] = pages;
    return project;
}
} // namespace studio

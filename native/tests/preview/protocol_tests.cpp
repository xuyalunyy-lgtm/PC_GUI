#include <QCoreApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QSet>
#include <cstdio>
#include <stdexcept>

#define CHECK(expr)                                                                                          \
    do {                                                                                                     \
        if (!(expr))                                                                                         \
            throw std::runtime_error(std::string("line ") + std::to_string(__LINE__) + ": " + #expr);        \
    } while (0)

namespace {

QJsonObject send(QProcess &worker, const QString &version, QJsonObject request, bool success) {
    const auto data = QJsonDocument(request).toJson(QJsonDocument::Compact) + '\n';
    CHECK(worker.write(data) == data.size());
    while (!worker.canReadLine())
        CHECK(worker.waitForReadyRead(5000));
    auto reply = QJsonDocument::fromJson(worker.readLine()).object();
    CHECK(reply["ok"].isBool() && reply["ok"].toBool() == success);
    for (auto key : {"op", "session", "seq", "revision", "page"})
        CHECK(reply[key] == request[key]);
    CHECK(reply["version"] == version && reply["depth"] == 16);
    if (!success) {
        CHECK(!reply["error"].toString().isEmpty());
        CHECK(!reply.contains("rgba") && !reply.contains("clicked"));
    }
    return reply;
}

void exercise(QProcess &worker, const QString &version, const QString &fontPath) {
    int seq = 0;
    const int width = 151, height = 57;
    QJsonObject context{{"session", "test"}, {"revision", 1}, {"page", "home"}};
    auto request = [&](QString op, QJsonObject args, bool ok = true) {
        for (auto i = context.begin(); i != context.end(); ++i)
            args[i.key()] = i.value();
        args["op"] = op;
        args["seq"] = ++seq;
        return send(worker, version, args, ok);
    };
    auto pixels = [](const QJsonObject &reply) {
        CHECK(reply.contains("clicked") && reply["clicked"].isString());
        const auto bytes = QByteArray::fromBase64(reply["rgba"].toString().toLatin1(),
                                                  QByteArray::AbortOnBase64DecodingErrors);
        CHECK(bytes.size() == width * height * 4);
        return bytes;
    };
    auto pointer = [&](bool pressed, int x = 40) {
        return request("pointer", {{"x", x}, {"y", 22}, {"pressed", pressed}});
    };
    request("hello", {});
    request("tick", {{"ms", 1}}, false);
    request("video", {{"id", "container/poster"}, {"pixels", "/wAA/w=="}}, false);
    QJsonObject item{{"type", "button"}, {"id", "confirm"}, {"x", 8},         {"y", 5},     {"w", 136},
                     {"h", 46},          {"visible", true}, {"fontSize", 20}, {"text", ""}, {"bg", "#0000ff"},
                     {"fg", "#ffffff"},  {"opacity", 255},  {"radius", 8}};
    auto render = [&](QJsonArray items, bool ok = true) {
        return request("render",
                       {{"widgets", items},
                        {"bg", "#000000"},
                        {"fontPath", fontPath},
                        {"width", width},
                        {"height", height}},
                       ok);
    };
    const auto staticFrame = render({item});
    CHECK(staticFrame["animating"] == false);
    const auto plain = pixels(staticFrame);
    item["text"] = QString::fromUtf8(u8"设备温度");
    const auto labelled = pixels(render({item}));
    int ink = 0;
    for (int offset = 0; offset < labelled.size(); offset += 4)
        if (labelled[offset] != plain[offset])
            ++ink;
    CHECK(ink > 100);
    CHECK(pixels(pointer(true)) != labelled);
    item["text"] = QString::fromUtf8(u8"确认告警");
    CHECK(pixels(render({item})) != labelled);
    CHECK(request("tick", {{"ms", 37}})["clicked"] == "");
    CHECK(pointer(false)["clicked"] == "confirm");
    CHECK(pointer(false)["clicked"] == "");
    CHECK(pointer(true)["clicked"] == "");
    request("render", {{"widgets", QJsonArray{item}},
                       {"bg", "#000000"},
                       {"fontPath", fontPath},
                       {"width", width},
                       {"height", height},
                       {"resetPointer", true}});
    CHECK(pointer(false)["clicked"] == "");
    CHECK(pointer(true)["clicked"] == "");
    CHECK(pointer(false, width + 3)["clicked"] == "");
    CHECK(pointer(true)["clicked"] == "");
    item["visible"] = false;
    const auto hidden = pixels(render({item}));
    item["visible"] = true;
    render({item});
    CHECK(pointer(false)["clicked"] == "");
    CHECK(hidden == pixels(render({})));
    render({item});
    render({item, item}, false);
    CHECK(pointer(true)["clicked"] == "");
    context["page"] = "detail";
    request("pointer", {{"pressed", false}, {"x", 40}, {"y", 22}}, false);
    render({item});
    CHECK(pointer(false)["clicked"] == "");
    context["revision"] = 2;
    render({item});
    context["revision"] = 1;
    render({item}, false);
    context["session"] = "old";
    request("tick", {{"ms", 5}}, false);
    context["session"] = "test";
    context["revision"] = 2;
    request("tick", {{"ms", 5}});
    --seq;
    request("tick", {{"ms", 5}}, false);
    // Create every control through the real worker, including the 8/9 gauge
    // counterparts. Check that its visible pixels survive a protocol round trip.
    auto control = item;
    control["id"] = "control";
    control["fontSize"] = 12;
    control["min"] = 0;
    control["max"] = 100;
    {
        auto list = control;
        list["type"] = "list";
        QStringList rows;
        for (int i = 0; i < 128; ++i)
            rows.append(QString::number(i));
        list["text"] = rows.join('\n');
        const auto top = pixels(render({list}));
        auto wheel = [&](int dy, int x = 40) {
            const auto reply = request("wheel", {{"x", x}, {"y", 22}, {"dy", dy}});
            CHECK(reply["clicked"] == "");
            return pixels(reply);
        };
        CHECK(wheel(-80, 1) == top);
        CHECK(wheel(80) == top);
        const auto bottom = wheel(-4096);
        CHECK(bottom != top && wheel(-80) == bottom);
        CHECK(wheel(4096) == top);
        request("wheel", {{"x", 40}, {"y", 22}, {"dy", -4097}}, false);
        request("pointer", {{"x", 40}, {"y", 45}, {"pressed", true}});
        request("pointer", {{"x", 40}, {"y", 24}, {"pressed", true}});
        request("pointer", {{"x", 40}, {"y", 9}, {"pressed", true}});
        const auto release = request("pointer", {{"x", 40}, {"y", 9}, {"pressed", false}});
        CHECK(release["clicked"] == "");
        auto settled = release;
        for (int i = 0; i < 150 && settled["animating"].toBool(); ++i)
            settled = request("tick", {{"ms", 20}});
        CHECK(settled["animating"] == false && pixels(settled) != top);
        CHECK(wheel(4096) == top);
    }
    for (auto type : {"bar",      "slider",   "switch",  "checkbox", "arc",       "led",   "spinbox",
                      "textarea", "dropdown", "roller",  "spinner",  "line",      "list",  "table",
                      "chart",    "keyboard", "tabview", "tileview", "spangroup", "scale", "meter"}) {
        const QString name = QString::fromLatin1(type);
        control["type"] = name;
        control["text"] = name == "chart" ? "8,35,20,80,100" : name == "table" ? "A\t01\nB\t02" : "A\nB\nC";
        control["value"] = 1;
        const auto result = render({control});
        const auto initial = pixels(result);
        CHECK(initial != hidden);
        if (name == "switch" || name == "checkbox") {
            pointer(true);
            const auto release = pointer(false);
            CHECK(release["clicked"] == "");
            CHECK(pixels(release) != initial);
            CHECK(pixels(render({control})) == pixels(release));
        }
        if (name == "spinner") {
            CHECK(result["animating"] == true);
            CHECK(pixels(request("tick", {{"ms", 133}})) != initial);
        }
        if (name == "bar" || name == "slider" || name == "led" || name == "arc") {
            control["value"] = 95;
            CHECK(pixels(render({control})) != initial);
        }
    }
    control["type"] = "dropdown";
    control["w"] = 67;
    auto second = item;
    second["x"] = 80;
    second["w"] = 60;
    render({control, second});
    // A dropdown has a separate popup on the screen. It must not consume
    // the button's sibling index or remain visible after its origin is hidden.
    pointer(true);
    pointer(false);
    control["visible"] = false;
    const auto withoutPopup = pixels(render({control, second}));
    CHECK(pointer(true, 110)["clicked"] == "");
    CHECK(pointer(false, 110)["clicked"] == "confirm");
    CHECK(withoutPopup == pixels(render({second})));
    auto image = item;
    image["type"] = "image";
    image["w"] = 2;
    image["h"] = 1;
    image["pixels"] = "bad";
    render({image}, false);
    image["pixels"] = QString::fromLatin1(QByteArray::fromHex("ff0000ff00ff0000").toBase64());
    const auto rgba = pixels(render({image}));
    CHECK(rgba.mid((5 * width + 8) * 4, 8) == QByteArray::fromHex("ff0000ff000000ff"));
    {
        auto poster = image;
        poster["id"] = "container/poster";
        poster["x"] = 0;
        poster["y"] = 0;
        const auto initial = pixels(render({item, poster}));
        const auto frame = QByteArray::fromHex("00ff00ff0000ffff");
        const QJsonObject patch{{"id", poster["id"]}, {"pixels", QString::fromLatin1(frame.toBase64())}};
        const auto pressed = pixels(pointer(true));
        const auto updated = request("video", patch);
        CHECK(updated["clicked"] == "" && updated["animating"] == false);
        const auto shown = pixels(updated);
        CHECK(shown == frame + pressed.mid(8));
        CHECK(pixels(request("tick", {{"ms", 0}})) == shown);
        CHECK(pixels(render({item, poster})) == shown); // Unchanged data refresh.

        for (const auto &invalid :
             QJsonArray{7, "", "invalid", "!!!!!!!!!!!!", "AAAAAAAAAAAA", "AAAAAAAAAA=="})
            request("video", {{"id", poster["id"]}, {"pixels", invalid}}, false);
        for (const auto &invalid : QJsonArray{7, "", "confirm", "poster"})
            request("video", {{"id", invalid}, {"pixels", patch["pixels"]}}, false);
        request("video", {{"id", poster["id"]}}, false);
        request("video", {{"pixels", patch["pixels"]}}, false);
        context["page"] = "other";
        request("video", patch, false);
        context["page"] = "detail";
        context["revision"] = 3;
        request("video", patch, false);
        context["revision"] = 2;
        context["session"] = "other";
        request("video", patch, false);
        context["session"] = "test";
        request("video", patch);
        --seq;
        request("video", patch, false);
        CHECK(pixels(request("tick", {{"ms", 0}})) == shown);
        const auto release = pointer(false);
        CHECK(release["clicked"] == "confirm");
        CHECK(pixels(release) == frame + initial.mid(8));
        CHECK(pixels(request("render", {{"widgets", QJsonArray{item, poster}},
                                        {"width", width},
                                        {"height", height},
                                        {"bg", "#000000"},
                                        {"fontPath", fontPath},
                                        {"resetPointer", true}})) == initial);

        // Runtime state on unrelated widgets must survive frame replacement.
        auto toggle = item;
        toggle["type"] = "checkbox";
        toggle["text"] = "check";
        const auto unchecked = pixels(render({toggle, poster}));
        pointer(true);
        const auto checked = pixels(pointer(false));
        CHECK(unchecked != checked);
        CHECK(pixels(request("video", patch)) == frame + checked.mid(8));
        CHECK(pixels(request("video", {{"id", poster["id"]}, {"pixels", poster["pixels"]}})) == checked);
        render({item});
        request("video", patch, false);
    }
    image["w"] = 1;
    image["h"] = 2;
    const auto column = pixels(render({image}));
    CHECK(column.mid((5 * width + 8) * 4, 4) == QByteArray::fromHex("ff0000ff"));
    CHECK(column.mid((6 * width + 8) * 4, 4) == QByteArray::fromHex("000000ff"));
    image["h"] = 1;
    image["pixels"] = QString::fromLatin1(QByteArray::fromHex("00ff00ff").toBase64());
    const auto green = pixels(render({image}));
    CHECK(green.mid((5 * width + 8) * 4, 4) == QByteArray::fromHex("00ff00ff"));
    image["frames"] = QJsonArray{};
    image["frameMs"] = 0;
    const auto still = render({image});
    CHECK(still["animating"] == false && pixels(still) == green);
    const auto redPixel = QString::fromLatin1(QByteArray::fromHex("ff0000ff").toBase64());
    const auto clearPixel = QString::fromLatin1(QByteArray::fromHex("ff000000").toBase64());
    image["frames"] = QJsonArray{redPixel, clearPixel};
    image.remove("frameMs");
    render({image}, false);
    for (const auto &invalid : QJsonArray{0, 19, 20.25, 5001, "40"}) {
        image["frameMs"] = invalid;
        render({image}, false);
    }
    image["frameMs"] = 40;
    const auto sequence = render({image});
    CHECK(sequence["animating"] == true && pixels(sequence) == green);
    request("video", {{"id", image["id"]}, {"pixels", clearPixel}}, false);
    auto tick = [&](int ms) {
        return pixels(request("tick", {{"ms", ms}}));
    };
    CHECK(tick(39) == green);
    const auto red = tick(1);
    CHECK(red.mid((5 * width + 8) * 4, 4) == QByteArray::fromHex("ff0000ff"));
    CHECK(pixels(render({image})) == red); // A sample refresh preserves the playback position.
    CHECK(tick(40) == hidden);             // Transparent frame clears the preceding one.
    CHECK(tick(40) == green);
    CHECK(tick(3 * 120 + 51) == red);
    CHECK(tick(29) == hidden); // Late callbacks do not accumulate timing drift.
    auto invalidSequence = image;
    for (const auto &invalid : QJsonArray{redPixel, QJsonArray{"bad"}, QJsonArray{7}, QJsonArray{"AAAA"}}) {
        invalidSequence["frames"] = invalid;
        render({invalidSequence}, false);
    }
    CHECK(tick(40) == green); // Failed requests leave the live scene intact.
    CHECK(tick(40) == red);
    image["frameMs"] = 20;
    CHECK(pixels(render({image})) == green);
    CHECK(tick(20) == red);
    image["visible"] = false;
    const auto invisible = render({image});
    CHECK(invisible["animating"] == false && pixels(invisible) == hidden);
    image["visible"] = true;
    CHECK(pixels(render({image})) == red);
    context["page"] = "sequence";
    CHECK(pixels(render({image})) == green);
    CHECK(tick(20) == red);
    context["page"] = "detail";
    const auto removed = render({});
    CHECK(removed["animating"] == false && pixels(removed) == hidden);
    CHECK(tick(5000) == hidden); // A deleted sequence cannot update a stale object.
    QJsonArray extraFrames;
    for (int i = 0; i < 31; ++i)
        extraFrames.append(redPixel);
    image["frames"] = extraFrames;
    image["frameMs"] = 5000;
    CHECK(pixels(render({image})) == green);
    CHECK(tick(31 * 5000) == red);
    CHECK(tick(5000) == green);
    extraFrames.append(clearPixel);
    image["frames"] = extraFrames;
    render({image}, false);
    control["min"] = 100;
    render({control}, false);
    control["type"] = "unknown";
    control["min"] = 0;
    render({control}, false);
    if (version == "8.4.0") {
        control["type"] = "scale";
        control["visible"] = true;
        control["w"] = 3;
        render({control}, false);
        control["w"] = 8;
        pixels(render({control}));
    }
    auto keyboard = item;
    keyboard["id"] = "keypad";
    keyboard["type"] = "keyboard";
    keyboard["value"] = 2;
    keyboard["x"] = 10;
    keyboard["y"] = 60;
    keyboard["w"] = 300;
    keyboard["h"] = 120;
    keyboard["text"] = "";
    auto input = item;
    input["type"] = "textarea";
    input["text"] = "";
    auto keyboardScene = [&](QJsonArray items, bool valid = true) {
        return request(
            "render",
            {{"widgets", items}, {"width", 320}, {"height", 190}, {"fontPath", fontPath}, {"bg", "#000000"}},
            valid);
    };
    auto inputPixels = [](const QJsonObject &reply) {
        const auto bytes = QByteArray::fromBase64(reply["rgba"].toString().toLatin1(),
                                                  QByteArray::AbortOnBase64DecodingErrors);
        CHECK(bytes.size() == 320 * 190 * 4);
        return bytes.left(320 * 55 * 4);
    };
    auto pressOne = [&] {
        request("pointer", {{"pressed", true}, {"x", 40}, {"y", 75}});
        const auto release = request("pointer", {{"pressed", false}, {"x", 40}, {"y", 75}});
        CHECK(release["clicked"] == "");
        return inputPixels(release);
    };
    const auto unbound = inputPixels(keyboardScene({keyboard, input}));
    CHECK(pressOne() == unbound);
    keyboard["inputIndex"] = 1; // Target after the keyboard in layer order.
    const auto empty = inputPixels(keyboardScene({keyboard, input}));
    const auto typed = pressOne();
    CHECK(typed != empty);
    CHECK(inputPixels(keyboardScene({keyboard, input})) == typed);

    // Updating the simulated level must not reconstruct the textarea or
    // keyboard. Exercise both the worker's scene comparison and LVGL.
    auto level = item;
    level["type"] = "slider";
    level["id"] = "level";
    level["text"] = "";
    level["x"] = 180;
    level["y"] = 16;
    level["w"] = 110;
    level["h"] = 12;
    level["value"] = 10;
    const auto original = inputPixels(keyboardScene({keyboard, input, level}));
    const auto withInput = pressOne();
    CHECK(withInput != original);
    level["value"] = 85;
    const auto changed = inputPixels(keyboardScene({keyboard, input, level}));
    CHECK(changed != withInput);
    for (int y = 0; y < 55; ++y)
        CHECK(changed.mid(y * 320 * 4, 160 * 4) == withInput.mid(y * 320 * 4, 160 * 4));
    level["value"] = 10;
    CHECK(inputPixels(keyboardScene({keyboard, input, level})) == withInput);

    // Samples during a drag are coalesced and applied on release.
    const auto dragging = inputPixels(request("pointer", {{"pressed", true}, {"x", 192}, {"y", 22}}));
    level["value"] = 30;
    CHECK(inputPixels(keyboardScene({keyboard, input, level})) == dragging);
    level["value"] = 85;
    CHECK(inputPixels(keyboardScene({keyboard, input, level})) == dragging);
    CHECK(inputPixels(request("pointer", {{"pressed", false}, {"x", 192}, {"y", 22}})) == changed);

    // Live tables, rows, charts and gauges share the page with an editor.
    // A bad first sample must leave the design intact, as on the device.
    for (const QString kind : {"list", "table", "chart", "meter", "scale"}) {
        auto live = level;
        live["type"] = kind;
        live["y"] = 2;
        live["w"] = 52;
        live["h"] = 52;
        live["value"] = 0;
        live["text"] = kind == "chart" ? "10,90" : "A";
        auto picture = [&] { return inputPixels(keyboardScene({keyboard, input, live})); };
        const auto initial = picture();
        if (kind == "chart") {
            live["contentSample"] = "not a series";
            CHECK(picture() == initial);
        }
        const auto edited = pressOne();
        CHECK(edited != initial);
        if (kind == "meter" || kind == "scale")
            live["value"] = 80;
        else
            live["contentSample"] = kind == "chart" ? "90,20,50" : "B\nC";
        const auto updated = picture();
        CHECK(updated != edited);
        for (int y = 0; y < 55; ++y)
            CHECK(updated.mid(y * 320 * 4, 160 * 4) == edited.mid(y * 320 * 4, 160 * 4));
        if (kind == "chart") {
            live["contentSample"] = "120,130";
            CHECK(picture() == updated);
        }
    }

    keyboard["inputIndex"] = 0; // Same binding in reversed layer order.
    keyboardScene({input, keyboard});
    CHECK(pressOne() == typed);
    keyboard["inputIndex"] = -1;
    keyboardScene({input, keyboard});
    CHECK(pressOne() == unbound);
    for (const auto &invalid : QJsonArray{-2, 0, 2, 0.5, "1"}) {
        keyboard["inputIndex"] = invalid;
        keyboardScene({keyboard, input}, false);
    }
    keyboard["inputIndex"] = 1;
    keyboardScene({keyboard, item}, false);
    QJsonArray large;
    item["w"] = 20;
    item["h"] = 18;
    for (int i = 0; i < 2000; ++i) {
        item["x"] = (i % 50) * 20;
        item["y"] = (i / 50) * 18;
        item["id"] = "btn" + QString::number(i);
        item["text"] = QString::number(i);
        large.append(item);
    }
    CHECK(pixels(render(large)) == pixels(render(large)));
    CHECK(pointer(true, 2)["clicked"] == "");
    CHECK(pointer(false, 2)["clicked"] == "btn50");
}

void exerciseBinary(QProcess &worker, const QString &version) {
    constexpr int w = 640, h = 480;
    int seq = 0;
    const auto exchange = [&](QString op, QJsonObject args, QByteArray raw = {}, bool ok = true) {
        args["session"] = "binary";
        args["seq"] = ++seq;
        args["op"] = op;
        args["revision"] = 1;
        if (!args.contains("page"))
            args["page"] = "home";
        if (op == "video")
            args["rgbaBytes"] = int(raw.size());
        auto line = QJsonDocument(args).toJson(QJsonDocument::Compact) + '\n';
        CHECK(worker.write(line) == line.size());
        if (!raw.isEmpty()) {
            CHECK(worker.write(raw.constData(), 1) == 1);
            CHECK(worker.write(raw.constData() + 1, raw.size() - 1) == raw.size() - 1);
        }
        while (!worker.canReadLine())
            CHECK(worker.waitForReadyRead(5000));
        const auto header = QJsonDocument::fromJson(worker.readLine()).object();
        for (auto key : {"op", "session", "seq", "revision", "page"})
            CHECK(header[key] == args[key]);
        CHECK(header["version"] == version && !header.contains("rgba") && header["ok"] == ok);
        QByteArray data;
        if (!ok || op == "hello") {
            CHECK(!header.contains("rgbaBytes"));
            if (op == "hello")
                CHECK(header.value("rawRgba") == args.value("rawRgba"));
        } else {
            CHECK(header["rgbaBytes"] == w * h * 4 && header["clicked"] == "");
            while (worker.bytesAvailable() < w * h * 4)
                CHECK(worker.waitForReadyRead(5000));
            data = worker.read(w * h * 4);
        }
        return data;
    };
    exchange("hello", {{"rawRgba", true}});
    const auto poster = QByteArray::fromHex("ff0000ff").repeated(w * 360);
    QJsonObject image{{"id", "screen"},  {"type", "image"},
                      {"w", w},          {"h", 360},
                      {"x", 0},          {"y", 0},
                      {"bg", "#000000"}, {"fg", "#ffffff"},
                      {"radius", 0},     {"opacity", 255},
                      {"visible", true}, {"text", ""},
                      {"fontSize", 16},  {"pixels", QString::fromLatin1(poster.toBase64())}};
    const auto start =
        exchange("render", {{"widgets", QJsonArray{image}}, {"bg", "#000000"}, {"width", w}, {"height", h}});
    CHECK(start.startsWith(poster));
    const auto pixels = QByteArray::fromHex("00ff00ff").repeated(w * 360);
    const auto shown = exchange("video", {{"id", "screen"}}, pixels);
    CHECK(shown == pixels + start.mid(pixels.size()));
    const QByteArray bad("x\n\r\0", 4);
    exchange("video", {{"id", "screen"}}, bad, false);
    exchange("video", {{"id", "screen"}, {"page", "other"}}, poster, false);
    --seq;
    exchange("video", {{"id", "screen"}}, poster, false);
    CHECK(exchange("tick", {{"ms", 1}}) == shown);
    CHECK(exchange("video", {{"id", "screen"}}, poster) == start);
    exchange("hello", {});
}

// A project with 4-bit fonts ("fontBpp": 4): the glyphs are drawn with the 16
// levels of coverage the export stores.
void exerciseGlyphDepth(QProcess &worker, const QString &version, const QString &fontPath) {
    int seq = 0;
    const int width = 220, height = 48;
    auto request = [&](QString op, QJsonObject args, bool ok = true) {
        args["session"] = "glyphs";
        args["revision"] = 1;
        args["page"] = "home";
        args["op"] = op;
        args["seq"] = ++seq;
        return send(worker, version, args, ok);
    };
    request("hello", {});
    // White on black: the colour of a pixel says how much of it the glyph covers.
    QJsonObject label{{"type", "label"}, {"id", "text"},    {"x", 0},          {"y", 0},
                      {"w", width},      {"h", height},     {"visible", true}, {"fontSize", 28},
                      {"bg", "#000000"}, {"fg", "#ffffff"}, {"opacity", 0},    {"radius", 0}};
    label["text"] = QString::fromUtf8(u8"灰度 48 级 0123");
    auto frame = [&](const QJsonValue &depth, bool ok = true) {
        QJsonObject args{{"widgets", QJsonArray{label}},
                         {"bg", "#000000"},
                         {"fontPath", fontPath},
                         {"width", width},
                         {"height", height}};
        if (!depth.isUndefined())
            args["fontBpp"] = depth;
        const auto reply = request("render", args, ok);
        return QByteArray::fromBase64(reply["rgba"].toString().toLatin1());
    };
    auto shades = [&](const QByteArray &rgba) {
        CHECK(rgba.size() == width * height * 4);
        QSet<QByteArray> colours;
        for (qsizetype at = 0; at < rgba.size(); at += 4)
            colours.insert(rgba.mid(at, 4));
        return int(colours.size());
    };
    const auto plain = frame(QJsonValue::Undefined);
    // Smooth edges take more levels than a 4-bit glyph has.
    CHECK(shades(plain) > 16);
    CHECK(frame(8) == plain);
    const auto half = frame(4);
    CHECK(half != plain);
    CHECK(shades(half) > 4 && shades(half) <= 16);
    // The same text: no pixel moves further than rounding to a level takes it.
    int moved = 0;
    for (qsizetype at = 0; at < half.size(); at += 4) {
        CHECK(qAbs(int(uchar(plain[at])) - int(uchar(half[at]))) <= 32);
        moved += plain[at] != half[at];
    }
    CHECK(moved > 50);
    // Neither 4 nor 8: refused, and the scene stays.
    for (const auto &invalid : QJsonArray{0, 2, 5, 16, 4.5, "4", true, QJsonValue::Null})
        frame(invalid, false);
    CHECK(frame(4) == half);
    CHECK(frame(8) == plain);
    CHECK(frame(4) == half);
    request("hello", {});
}
} // namespace

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    if (argc != 4)
        return 2;
    QProcess worker;
    worker.setProcessChannelMode(QProcess::ForwardedErrorChannel);
    worker.start(app.arguments()[1], QStringList{});
    try {
        CHECK(worker.waitForStarted());
        exerciseBinary(worker, app.arguments()[2]);
        exercise(worker, app.arguments()[2], app.arguments()[3]);
        exerciseGlyphDepth(worker, app.arguments()[2], app.arguments()[3]);
        worker.closeWriteChannel();
        CHECK(worker.waitForFinished());
        CHECK(worker.exitStatus() == QProcess::NormalExit && worker.exitCode() == 0);
        CHECK(worker.readAllStandardOutput().isEmpty());
    } catch (const std::exception &e) {
        std::fprintf(stderr, "%s\n", e.what());
        worker.kill();
        worker.waitForFinished();
        return 1;
    }
    return 0;
}

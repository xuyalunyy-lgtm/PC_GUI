#include "resource_estimate.h"

#include <QJsonArray>
#include <QTest>

using namespace studio;
namespace {
QJsonObject page(const QString &id, QJsonArray widgets = {}) {
    return {{"id", id}, {"name", "页面" + id}, {"widgets", widgets}};
}

QJsonObject scene(QJsonArray pages, int keep = 1) {
    return {{"pages", pages}, {"lvgl", "9.5.0"}, {"initialPage", "A"}, {"keepParents", keep}};
}

QJsonObject push(const QString &id) {
    return {{"type", "button"}, {"action", "push"}, {"target", id}};
}

QJsonObject video(int side) {
    return {{"type", "image"}, {"w", side}, {"h", side}, {"videoId", "clip"}};
}
} // namespace

class ResourceRamTests : public QObject {
    Q_OBJECT
private slots:
    void profileAndMedia() {
        for (bool v8 : {true, false}) {
            auto picture = QJsonObject{{"type", "image"}, {"w", 40}, {"h", 60}};
            auto sequence = picture;
            sequence["frames"] = QJsonArray{"second"};
            auto longer = sequence;
            longer["frames"] = QJsonArray{"second", "third"};
            auto doc = scene({page("A", {picture, sequence, longer}), page("B")});
            doc["lvgl"] = v8 ? "8.4.0" : "9.5.0";
            const auto report = estimateRam(doc, {});
            QCOMPARE(report.staticBytes, 580);
            QVERIFY(report.resident > 0 && report.resident < 8192);
            QCOMPARE(report.video, 0);
            QCOMPARE(report.pages.size(), 2);
            const auto &items = report.pages[0].widgets;
            QCOMPARE(items.size(), 3);
            QVERIFY(items[0].bytes < items[1].bytes);
            QCOMPARE(items[1].bytes, items[2].bytes);
            QCOMPARE(report.current, report.pages[1].objects + items[0].bytes + 2 * items[1].bytes);
            QCOMPARE(report.peak, report.total());
            doc["pages"] = QJsonArray{page("A", {video(20)}), page("B", {video(50)})};
            RamSettings nativeApi;
            nativeApi.video = RamSettings::Video::NativeOpaque;
            const auto native = estimateRam(doc, {"B"}, nativeApi);
            QCOMPARE(native.staticBytes, 588);
            QCOMPARE(native.video, 2500 * (v8 ? 2 : 4));
            QCOMPARE(native.current, native.pages[1].objects);
            QCOMPARE(native.peak, native.total());
            doc["example"] = "album";
            QCOMPARE(estimateRam(doc, {"A"}, nativeApi).video, 800);
            doc["imageStorage"] = "native";
            QCOMPARE(estimateRam(doc, {"A"}, nativeApi).video, 400 * (v8 ? 3 : 4));
            // The chosen layout replaces the older setting: opaque frames of
            // the ordinary interface are kept in the layout of opaque images.
            doc["imageFormat"] = "rgb888";
            QCOMPARE(estimateRam(doc, {"A"}, nativeApi).video, 400 * (v8 ? 2 : 3));
            doc["imageFormat"] = "rgb565";
            QCOMPARE(estimateRam(doc, {"A"}, nativeApi).video, 800);
            auto alphaApi = nativeApi;
            alphaApi.video = RamSettings::Video::NativeAlpha;
            QCOMPARE(estimateRam(doc, {"A"}, alphaApi).video, 400 * 3);
            doc["imageFormat"] = "rgb565-argb8888";
            QCOMPARE(estimateRam(doc, {"A"}, alphaApi).video, 400 * (v8 ? 3 : 4));
            doc.remove("imageFormat");
            auto transparent = video(20);
            transparent["opacity"] = 120;
            doc["imageStorage"] = "rgb565";
            doc["pages"] = QJsonArray{page("A", {transparent})};
            QCOMPARE(estimateRam(doc, {}, nativeApi).video, 400 * (v8 ? 3 : 4));
            QCOMPARE(estimateRam(doc, {}).video, 800);
        }
    }

    void imagesReadIntoRam() {
        for (bool v8 : {true, false}) {
            const auto picture = QJsonObject{{"type", "image"}, {"w", 40}, {"h", 60}};
            auto sequence = picture;
            sequence["frames"] = QJsonArray{"second", "third"};
            auto doc = scene({page("A", {picture, sequence, push("B")}), page("B", {video(20)})});
            doc["lvgl"] = v8 ? "8.4.0" : "9.5.0";
            doc["imageStorage"] = "rgb565";
            const auto direct = estimateRam(doc, {});
            doc["imageAccess"] = "read";
            const auto read = estimateRam(doc, {});
            QVERIFY(read.readImages && !direct.readImages);
            auto extra = [&](const RamReport &r, int p, int w) {
                return r.pages[p].widgets[w].bytes - direct.pages[p].widgets[w].bytes;
            };
            // Without the Flash report an image is opaque where RGB565 is allowed.
            QCOMPARE(extra(read, 0, 0), 40 * 60 * 2);
            QCOMPARE(extra(read, 0, 1), 40 * 60 * 2); // one frame, not three
            QCOMPARE(extra(read, 1, 0), 20 * 20 * 2); // the poster
            // An RGB565 frame is stored where the poster was read to.
            QCOMPARE(direct.pages[1].video, 20 * 20 * 2);
            QCOMPARE(read.pages[1].video, 0);
            QCOMPARE(read.pages[1].input, direct.pages[1].input);
            QCOMPARE(estimateRam(doc, {"A", "B"}).device.input, direct.pages[1].input);
            // A frame with alpha does not fit an RGB565 poster.
            RamSettings alpha;
            alpha.video = RamSettings::Video::NativeAlpha;
            QCOMPARE(estimateRam(doc, {}, alpha).pages[1].video, 20 * 20 * (v8 ? 3 : 4));
            QCOMPARE(read.current - direct.current, 2 * 40 * 60 * 2);
            // The pixels belong to their page: a kept parent keeps them, and
            // a push holds both pages at once.
            QCOMPARE(estimateRam(doc, {"A", "B"}).parents - estimateRam(scene({}), {}).parents,
                     read.pages[0].objects);
            // A's in-place animation update stages a whole frame. This
            // costs more than B's small poster and its own temporary copy.
            QCOMPARE(read.peak, read.total() + 40 * 60 * 2);
            QVERIFY(read.peakPath.contains("动图换帧"));
            QCOMPARE(read.devicePeak.heap - direct.devicePeak.heap, read.peak - direct.peak);
            // Reading ahead keeps a second frame of the animation only.
            doc["imageAccess"] = "readahead";
            const auto ahead = estimateRam(doc, {});
            QVERIFY(ahead.readImages);
            QCOMPARE(extra(ahead, 0, 0), 40 * 60 * 2);
            QCOMPARE(extra(ahead, 0, 1), 2 * 40 * 60 * 2);
            QCOMPARE(ahead.pages[1].objects, read.pages[1].objects);
            // Reading ahead retains that spare even on B. Restoring B's
            // video also needs a temporary copy of its poster.
            QCOMPARE(ahead.peak, ahead.total() + ahead.pages[1].objects + 20 * 20 * 2);
            doc["imageAccess"] = "read";
            doc["imageStorage"] = "native";
            QCOMPARE(estimateRam(doc, {}).pages[0].widgets[0].bytes - direct.pages[0].widgets[0].bytes,
                     40 * 60 * (v8 ? 3 : 4));
            // The Flash report knows the packed size of every frame.
            FlashReport flash;
            flash.pages.resize(2);
            flash.pages[0].widgets.resize(3);
            flash.pages[1].widgets.resize(1);
            flash.pages[0].widgets[0].media = 7000;
            flash.pages[0].widgets[1].media = 3 * 9000;
            flash.pages[1].widgets[0].media = 1100;
            const auto exact = estimateRam(doc, {}, {}, true, &flash);
            QCOMPARE(extra(exact, 0, 0), 7000);
            QCOMPARE(extra(exact, 0, 1), 9000);
            QCOMPARE(extra(exact, 1, 0), 1100);
            QCOMPARE(exact.peak, exact.total() + 9000);
            doc["imageAccess"] = "direct";
            QCOMPARE(estimateRam(doc, {}, {}, true, &flash).peak, direct.peak);
        }
    }

    void temporaryPixelBuffers() {
        auto small = QJsonObject{{"type", "image"}, {"w", 13}, {"h", 10}, {"frames", QJsonArray{"second"}}};
        auto large = small;
        large["w"] = 40;
        auto doc = scene({page("A", {small, large, video(15)})});
        doc["imageStorage"] = "rgb565";
        doc["imageAccess"] = "read";
        const auto read = estimateRam(doc, {});
        // Neither the second animation nor the video is read concurrently.
        QCOMPARE(read.peak, read.total() + 40 * 10 * 2);
        QCOMPARE(read.devicePeak.heap, read.device.heap + 40 * 10 * 2);
        doc["imageAccess"] = "readahead";
        const auto ahead = estimateRam(doc, {});
        QCOMPARE(ahead.peak, ahead.total() + 15 * 15 * 2);
        QVERIFY(ahead.peak >= read.peak); // also covers synchronous fallback
        doc["imageAccess"] = "read";
        doc["pages"] = QJsonArray{page("A", {video(20), push("B")}), page("B", {small})};
        // A push reads the poster of A back before it builds B, so that
        // buffer is gone again when B takes its memory. Afterwards the
        // animation of B changes frames while A is kept below.
        const auto transition = estimateRam(doc, {});
        QCOMPARE(transition.peak, transition.total() + transition.pages[1].objects + 13 * 10 * 2);
        QVERIFY(transition.peakPath.contains("动图换帧"));
        QVERIFY(transition.total() + 20 * 20 * 2 < transition.peak);
        // An alpha frame is held outside the RGB565 poster. The poster's
        // unused inline area can take the read without another allocation,
        // and the frame is given back before B is built.
        RamSettings alpha;
        alpha.video = RamSettings::Video::NativeAlpha;
        const auto separate = estimateRam(doc, {}, alpha);
        QCOMPARE(separate.video, 20 * 20 * 4);
        QCOMPARE(separate.peak, separate.total());
        // Reading in place takes no temporary buffer anywhere.
        doc["imageSwap"] = "inplace";
        const auto bare = estimateRam(doc, {});
        QCOMPARE(bare.peak, bare.total() + bare.pages[1].objects);
        QVERIFY(!bare.peakPath.contains("临时缓冲") && bare.note.contains("原地读取"));
        doc["pages"] = QJsonArray{page("A", {small, large, video(15)})};
        const auto still = estimateRam(doc, {});
        QCOMPARE(still.peak, still.total());
        QCOMPARE(still.total(), read.total());
        QVERIFY(still.pages[0].widgets[0].detail.contains("原地读取"));
        doc["imageAccess"] = "direct"; // nothing is read, so the choice changes nothing
        const auto mapped = estimateRam(doc, {});
        doc.remove("imageSwap");
        QCOMPARE(mapped.peak, estimateRam(doc, {}).peak);
    }

    void retainedStackAndPeak() {
        // A -> B -> C -> D. B plays the largest video while A is kept below.
        // Its frame is given back before C is built, so building C needs
        // less than playing on B does. D is smaller still.
        const auto doc = scene({page("A", {video(2), push("B")}), page("B", {video(90), push("C")}),
                                page("C", {video(20), push("D")}), page("D")});
        const auto r = estimateRam(doc, {"A", "B", "C"});
        QCOMPARE(r.parents, r.pages[1].objects);
        QCOMPARE(r.current, r.pages[2].objects);
        QCOMPARE(r.video, 800);
        QCOMPARE(r.total(), r.staticBytes + r.resident + r.parents + r.current + r.video);
        QCOMPARE(r.peak, r.staticBytes + r.resident + r.pages[0].objects + r.pages[1].total());
        QVERIFY(r.peakPath.contains("页面A → 页面B") && r.peakPath.contains("停留"));
        QVERIFY(r.pages[1].video > r.pages[2].objects);
        // A previously discarded parent must not be resurrected on Back.
        auto back = estimateRam(doc, {"B"});
        QCOMPARE(back.parents, 0);
        QCOMPARE(back.peak, r.peak);
        auto inFlight = estimateRam(doc, {"A", "B"});
        QCOMPARE(inFlight.peak, inFlight.total());
        QCOMPARE(inFlight.peak, r.peak);
    }

    void zeroRetentionRebuildsOnBack() {
        auto back = QJsonObject{{"type", "button"}, {"action", "back"}};
        const auto doc = scene({page("A", {push("B")}), page("B", {video(100), back})}, 0);
        const auto r = estimateRam(doc, {"A", "B"});
        QCOMPARE(r.parents, 0);
        QCOMPARE(r.peak, r.total() + r.pages[0].objects);
        QVERIFY(r.peakPath.contains("页面B → 页面A"));
        QVERIFY(r.peakPath.contains("返回"));
    }

    void repeatedPagesAreSeparateInstances() {
        auto doc = scene({page("A", {push("A"), video(40)})}, 16);
        auto r = estimateRam(doc, {"A", "A", "A"});
        QCOMPARE(r.parents, 2 * r.current);
        QCOMPARE(r.peak, r.staticBytes + r.resident + 18 * r.current + r.video);
        QCOMPARE(r.peakPath.count("页面A"), 18);
        doc["keepParents"] = 0;
        r = estimateRam(doc, {"A"});
        QCOMPARE(r.peak, r.total() + r.current);
    }

    void hiddenAndUnreachable() {
        auto clip = video(100);
        clip["initialHidden"] = true;
        auto button = push("B");
        button["initialHidden"] = true;
        auto doc = scene({page("A", {clip, button, push("missing")}), page("B")});
        const auto hidden = estimateRam(doc, {"unknown"});
        QCOMPARE(hidden.video, 0);
        QVERIFY(hidden.current > hidden.pages[1].objects);
        QCOMPARE(hidden.peak, hidden.total());
        clip["visibleSignal"] = "door";
        button["visibleSignal"] = "alarm";
        doc["pages"] = QJsonArray{page("A", {clip, button}), page("B")};
        const auto bound = estimateRam(doc, {"A"});
        QCOMPARE(bound.video, 20000);
        // Playing needs more than the push to B, which gives the frame back first.
        QCOMPARE(bound.peak, bound.total());
        const auto paused = estimateRam(doc, {"B", "A"});
        QCOMPARE(paused.peak, paused.total());
        const auto empty = estimateRam(scene({}), {});
        QCOMPARE(empty.total(), empty.peak);
    }

    void boardAndFrameFormats() {
        auto clip = video(640);
        clip["h"] = 360;
        auto doc = scene({page("A", {clip})});
        doc["width"] = 640;
        doc["height"] = 480;
        doc["imageStorage"] = "rgb565";
        for (bool v8 : {true, false}) {
            doc["lvgl"] = v8 ? "8.4.0" : "9.5.0";
            RamSettings s;
            const auto rgb = estimateRam(doc, {}, s);
            QCOMPARE(rgb.device.display, 614400);
            QCOMPARE(rgb.video, 460800);
            QCOMPARE(rgb.device.input, 460800);
            QCOMPARE(rgb.device.total(), rgb.total() + 614400 + 460800);
            QCOMPARE(rgb.devicePeak.total(), rgb.device.total());
            QCOMPARE(rgb.device.heap, rgb.current + rgb.video + (v8 ? 3448 : 6068));
            s.depth = 32;
            s.display = RamSettings::Display::FullDouble;
            const auto full = estimateRam(doc, {}, s);
            QCOMPARE(full.device.display, 2457600);
            QCOMPARE(full.video, 460800); // display depth never changes video storage
            s.display = RamSettings::Display::PartialSingle;
            s.rows = 32;
            QCOMPARE(estimateRam(doc, {}, s).device.display, 81920);
            s.display = RamSettings::Display::PartialDouble;
            QCOMPARE(estimateRam(doc, {}, s).device.display, 163840);
            s.rows = 900;
            QCOMPARE(estimateRam(doc, {}, s).device.display, full.device.display);
            s.video = RamSettings::Video::NativeOpaque;
            const auto opaque = estimateRam(doc, {}, s);
            QCOMPARE(opaque.device.input, v8 ? 691200 : 921600);
            QCOMPARE(opaque.video, 460800);
            s.video = RamSettings::Video::NativeAlpha;
            const auto alpha = estimateRam(doc, {}, s);
            QCOMPARE(alpha.device.input, opaque.device.input);
            QCOMPARE(alpha.video, alpha.device.input);
            QCOMPARE(alpha.device.total() - opaque.device.total(), alpha.video - opaque.video);
            s.decoder = 65536;
            s.stacks = 20480;
            s.reserve = 8192;
            const auto hidden = estimateRam(doc, {}, s, false);
            QCOMPARE(hidden.video, 0);
            QCOMPARE(hidden.device.input, 0);
            QCOMPARE(hidden.device.decoder, 0);
            QCOMPARE(hidden.devicePeak.total(), alpha.device.total() + 65536 + 20480 + 8192);
            QCOMPARE(hidden.device.total(), hidden.total() + full.device.display + 20480 + 8192);
        }
    }
    void fixedPoolAndDifferentPeakPages() {
        QJsonObject list{{"type", "list"}, {"text", QString(40, '\n')}};
        auto doc = scene({page("A", {list}), page("B", {video(40)})});
        for (auto version : {"8.4.0", "9.5.0"}) {
            doc["lvgl"] = version;
            RamSettings s;
            s.decoder = 65536;
            auto r = estimateRam(doc, {}, s);
            QCOMPARE(r.peak, r.total());
            QVERIFY(r.peakPath.contains("页面A"));
            QVERIFY(r.devicePeakPath.contains("页面B"));
            QCOMPARE(r.devicePeak.ui, r.staticBytes + r.resident + r.pages[1].total());
            QCOMPARE(r.devicePeak.total(), r.devicePeak.ui + 65536 + 3200);
            QVERIFY(r.devicePeak.total() < r.peak + 65536 + 3200);
            s.pool = 512 * 1024;
            auto fixed = estimateRam(doc, {}, s);
            QCOMPARE(fixed.poolMissing(), 0);
            QCOMPARE(fixed.device.total(), s.pool + r.staticBytes + r.lvglStatic);
            QCOMPARE(fixed.devicePeak.total(), fixed.device.total() + 65536 + 3200);
            QCOMPARE(fixed.peak, r.peak);
            s.pool = 1024;
            auto small = estimateRam(doc, {}, s);
            QCOMPARE(small.poolMissing(), r.heapPeak() - 1024);
            QVERIFY(small.poolMissing() > 0);
            QCOMPARE(small.device.total(), r.device.total());
        }
    }
    void firmwareReturnToRoot() {
        auto doc = scene({page("A", {push("B")}), page("B", {push("C")}), page("C", {push("D")}),
                          page("D", {video(400)})});
        const auto r = estimateRam(doc, {"C", "D"});
        QCOMPARE(r.peak, r.total() + r.pages[0].objects);
        QCOMPARE(r.devicePeak.total(), r.device.total() + r.pages[0].objects);
        QVERIFY(r.peakPath.contains("STUDIO_ROOT"));
        QVERIFY(r.devicePeakPath.contains("STUDIO_ROOT"));
        doc["keepParents"] = 3;
        const auto all = estimateRam(doc, {"A", "B", "C", "D"});
        QCOMPARE(all.peak, all.total());
        QVERIFY(!all.peakPath.contains("STUDIO_ROOT"));
        doc["keepParents"] = 1;
        doc["pages"] = QJsonArray{page("A"), page("B", {push("C")}), page("C", {video(300)})};
        QVERIFY(!estimateRam(doc, {}).peakPath.contains("STUDIO_ROOT"));
    }

    void demandListStorage() {
        for (bool v8 : {true, false}) {
            auto cost = [v8](int height, int maximum, int length) {
                QJsonObject list{{"type", "list"}, {"textSignal", "queue"}, {"fontSize", 16}, {"h", height}};
                auto doc = scene({page("A", {list})});
                doc["lvgl"] = v8 ? "8.4.0" : "9.5.0";
                doc["data"] = QJsonArray{QJsonObject{{"type", "rows"}, {"id", "queue"},
                                                     {"max", maximum}, {"length", length}}};
                return estimateRam(doc, {"A"}).pages[0].widgets[0].bytes;
            };
            const auto small = cost(106, 20, 31);
            QCOMPARE(small, cost(106, v8 ? 910 : 10000, 31));
            QCOMPARE(cost(106, 20, 63) - small, 4 * 32);
            QVERIFY(cost(160, 20, 31) > small);
        }
    }

    void textAndRowStorage() {
        const auto cost = [](const QString &type, const QString &text) {
            QJsonObject w{{"type", type}, {"text", text}};
            return estimateRam(scene({page("A", {w})}), {}).pages[0].widgets[0].bytes;
        };
        const QString longText(128, QChar(0x4e00));
        QCOMPARE(cost("label", "A"), cost("label", longText));
        QVERIFY(cost("label", "") < cost("label", "A"));
        for (const auto type : {"textarea", "checkbox", "dropdown", "roller"})
            QVERIFY(cost(type, longText) > cost(type, "A") + 350);
        for (const auto type : {"list", "tileview", "tabview", "spangroup", "table"})
            QVERIFY(cost(type, "a\nb\nc") > cost(type, "abc"));
        QVERIFY(cost("table", "a\tb\nc\td") > cost("table", "ab\ncd"));
        QCOMPARE(cost("chart", "1,2,3,4") - cost("chart", "1,2"), 8);
    }

    // Measured on 32-bit builds of both versions with the LVGL allocator.
    void dataCenterBindingsAndEvents() {
        for (bool v8 : {true, false}) {
            auto estimate = [v8](QJsonArray widgets, QJsonArray data = {}) {
                auto doc = scene({page("A", widgets)});
                doc["lvgl"] = v8 ? "8.4.0" : "9.5.0";
                if (!data.isEmpty())
                    doc["data"] = data;
                return estimateRam(doc, {"A"});
            };
            auto bytes = [&](QJsonObject widget, QJsonArray data = {}) {
                return estimate({widget}, data).pages[0].widgets[0];
            };
            const QJsonArray data{QJsonObject{{"id", "speed"}, {"type", "int"}},
                                  QJsonObject{{"id", "title"}, {"type", "text"}, {"length", 31}}};
            // One value and one state byte per data point, plus the text.
            QCOMPARE(estimate({}).staticBytes, 580);
            QCOMPARE(estimate({}, data).staticBytes, 620);
            const QJsonObject slider{{"type", "slider"}, {"w", 100}, {"h", 20}};
            auto reporting = slider;
            reporting["event"] = "volume";
            QCOMPARE(estimate({reporting}, data).staticBytes, 624);
            QJsonObject stepper{{"type", "spinbox"}, {"w", 100}, {"h", 40}, {"event", "volume"}};
            QCOMPARE(estimate({stepper}, data).staticBytes, 636);
            // Diagnostics keep their counters and waiting reports in static memory.
            {
                auto doc = scene({page("A", {})});
                doc["lvgl"] = v8 ? "8.4.0" : "9.5.0";
                doc["diagnostics"] = true;
                QCOMPARE(estimateRam(doc, {"A"}).staticBytes, 580 + 320);
                doc["diagnostics"] = false;
                QCOMPARE(estimateRam(doc, {"A"}).staticBytes, 580);
            }

            // A listener is one entry in an event list the control has
            // already, or the first entry of a new one.
            const qint64 entry = v8 ? 16 : 24, list = v8 ? 56 : 76;
            QCOMPARE(bytes(reporting, data).bytes - bytes(slider).bytes, entry);
            QVERIFY(bytes(reporting, data).detail.contains("含事件监听"));
            auto driven = slider;
            driven["valueSignal"] = "speed";
            QCOMPARE(bytes(driven, data).bytes, bytes(reporting, data).bytes);
            driven["event"] = "volume"; // still one listener
            QCOMPARE(bytes(driven, data).bytes, bytes(reporting, data).bytes);
            const QJsonObject bar{{"type", "bar"}, {"w", 100}, {"h", 20}};
            auto filled = bar;
            filled["valueSignal"] = "speed";
            QCOMPARE(bytes(filled, data).bytes - bytes(bar).bytes, list);
            auto silent = bar;
            silent["event"] = "volume"; // a bar reports nothing
            QCOMPARE(bytes(silent, data).bytes, bytes(bar).bytes);

            // A bound label owns a copy of the longest text it can show.
            const QJsonObject label{{"type", "label"}, {"w", 100}, {"h", 20}, {"text", "x"}};
            auto number = label;
            number["textSignal"] = "speed";
            number["textFormat"] = "{} km/h";
            QCOMPARE(bytes(number, data).bytes - bytes(label).bytes, 24); // 5 + 11 + NUL, in words, + header
            QVERIFY(bytes(number, data).detail.contains("数据绑定"));
            number["textDecimals"] = 2;
            QCOMPARE(bytes(number, data).bytes - bytes(label).bytes, 24);
            auto words = label;
            words["textSignal"] = "title";
            QCOMPARE(bytes(words, data).bytes - bytes(label).bytes, 36);
            auto empty = words;
            empty.remove("text"); // the child label exists for the binding alone
            QCOMPARE(bytes(empty, data).bytes, bytes(words, data).bytes);

            const QJsonObject plain{{"type", "button"}, {"w", 100}, {"h", 20}};
            auto pressed = plain;
            pressed["event"] = "start";
            QCOMPARE(bytes(pressed).bytes - bytes(plain).bytes, v8 ? 60 : 92);
            QCOMPARE(estimate({pressed}).staticBytes, 584);
        }
    }
};

QTEST_APPLESS_MAIN(ResourceRamTests)
#include "resource_ram_tests.moc"

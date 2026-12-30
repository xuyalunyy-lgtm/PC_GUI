// Local Qt paint timings only. This is not a packaged desktop presentation benchmark.
#include "window.h"

#include <QApplication>
#include <QEventLoop>
#include <QJsonDocument>
#include <QSettings>
#include <QStyleFactory>
#include <QTemporaryDir>
#include <QTest>
#include <algorithm>
#include <iostream>
#include <stdexcept>

using namespace studio;

namespace {
void check(bool condition, const QString &message) {
    if (!condition)
        throw std::runtime_error(message.toStdString());
}

// Time the end of actual Qt paint handlers. Never force a repaint or grab a
// screenshot: doing so would change the update coalescing under measurement.
class Probe : public QApplication {
public:
    using QApplication::QApplication;
    QElapsedTimer clock;
    QEventLoop paintLoop;
    Canvas *canvas = nullptr;
    QLabel *name = nullptr;
    QLineEdit *text = nullptr;
    qint64 canvasPaint = 0, namePaint = 0, textPaint = 0;
    qint64 framePaint = 0;
    bool framePending = false;

    bool notify(QObject *object, QEvent *event) override {
        const bool paint = event->type() == QEvent::Paint;
        const bool result = QApplication::notify(object, event);
        if (paint && object == canvas) {
            const auto now = clock.nsecsElapsed();
            if (!canvasPaint)
                canvasPaint = now;
            if (framePending) {
                framePaint = now;
                framePending = false;
            }
        } else if (paint && object == name && !namePaint) {
            namePaint = clock.nsecsElapsed();
        } else if (paint && object == text && !textPaint) {
            textPaint = clock.nsecsElapsed();
        }
        if (paint && (object == canvas || object == name || object == text) && paintLoop.isRunning())
            paintLoop.quit();
        return result;
    }
};

QJsonObject summarize(const QList<qint64> &samples) {
    QJsonArray raw;
    for (auto ns : samples)
        raw.append(ns / 1000.0);
    auto ordered = samples;
    std::sort(ordered.begin(), ordered.end());
    const auto rank = (ordered.size() - 1) * 95;
    const auto low = rank / 100, high = (rank + 99) / 100;
    const double p95 = ordered[low] + (ordered[high] - ordered[low]) * (rank % 100) / 100.0;
    return {{"count", ordered.size()},
            {"p95_us", p95 / 1000.0},
            {"max_us", ordered.last() / 1000.0},
            {"samples_us", raw}};
}

void run(Probe &app, const QString &file, int rounds, QJsonObject &report) {
    QString fault, framePage;
    quint64 frameRevision = 0;
    Window window;
    auto &doc = window.doc;
    auto &preview = window.preview;
    auto pages = window.findChild<QListWidget *>("pages");
    auto layers = window.findChild<QListWidget *>("layers");
    app.canvas = window.findChild<Canvas *>("designCanvas");
    app.name = window.findChild<QLabel *>("documentName");
    app.text = window.findChild<QLineEdit *>("text");
    check(pages && layers && app.canvas && app.name && app.text, "Missing editor widgets");
    QObject::connect(&preview, &Preview::fault, &window, [&](QString reason) {
        fault = reason;
        app.paintLoop.quit();
    });
    QObject::connect(&preview, &Preview::presented, &window, [&] {
        // The worker response passed Preview's session, sequence, revision,
        // page and LVGL release checks. A subsequent canvas paint is required.
        framePage = doc.pageId();
        frameRevision = doc.revision();
        app.framePending = true;
    });
    QString error;
    if (!doc.open(file, &error))
        throw std::runtime_error(error.toStdString());
    const bool multi = pages->count() == 4;
    check((multi || pages->count() == 1) && doc.pageId() == "page_0", "Expected a scale fixture");
    for (const auto &page : doc.project()["pages"].toArray())
        check(page.toObject()["widgets"].toArray().size() == (multi ? 500 : 2000), "Wrong fixture size");
    report["lvgl"] = doc.version();
    report["layout"] = multi ? "4x500" : "1x2000";
    report["rounds"] = rounds;
    window.show();

    auto wait = [&](auto ready, const QString &description) {
        QTimer timeout;
        QObject::connect(&timeout, &QTimer::timeout, &app.paintLoop, &QEventLoop::quit);
        timeout.setSingleShot(true);
        timeout.start(15000);
        while (!ready()) {
            check(fault.isEmpty(), fault);
            check(timeout.isActive(), "Timed out waiting for " + description);
            app.paintLoop.exec();
        }
        check(fault.isEmpty(), fault);
    };
    auto waitFrame = [&] {
        wait([&] { return app.framePaint > 0; }, "LVGL paint on " + doc.pageId());
        check(preview.ready() && preview.pid() > 0 && preview.version() == doc.version() &&
                  preview.image().size() == doc.size() && framePage == doc.pageId() &&
                  frameRevision == doc.revision(),
              "Stale or invalid LVGL frame");
        return app.framePaint;
    };
    waitFrame();
    report["window_px"] = QJsonArray{window.width(), window.height()};

    auto changePage = [&](int index) {
        const auto expected = QString("page_%1").arg(index);
        auto item = pages->item(index);
        check(item && doc.pageId() != expected, "Unexpected page before navigation");
        pages->scrollToItem(item);
        const auto point = pages->visualItemRect(item).center();
        check(pages->viewport()->rect().contains(point), "Page row is not visible");
        app.framePaint = 0;
        app.framePending = false;
        const auto start = app.clock.nsecsElapsed();
        QTest::mouseClick(pages->viewport(), Qt::LeftButton, Qt::NoModifier, point);
        check(doc.pageId() == expected, "Page click missed " + expected);
        return start;
    };
    auto click = [&](int page, int index) {
        const auto target = QString("p%1_btn_%2").arg(page).arg(index);
        const auto widget = doc.widgets().at(index).toObject();
        check(widget["id"] == target && doc.selection() != target, "Unexpected target " + target);
        // Exposed strip on the rightmost button of this overlapping grid.
        const auto pos = app.canvas->fromDevice({widget["x"].toInt() + 36, widget["y"].toInt() + 5});
        check(app.canvas->visibleRegion().contains(pos), "Canvas target is not visible");
        app.canvasPaint = app.namePaint = app.textPaint = 0;
        const auto start = app.clock.nsecsElapsed();
        QTest::mouseClick(app.canvas, Qt::LeftButton, Qt::NoModifier, pos);
        check(doc.selection() == target, "Canvas click missed " + target);
        wait([&] { return app.canvasPaint && app.namePaint && app.textPaint; }, "selection " + target);
        check(doc.selection() == target && app.name->text() == target &&
                  app.text->text() == widget["text"].toString() && layers->currentItem() &&
                  layers->currentItem()->data(Qt::UserRole).toString() == target,
              "Selection and inspector disagree on " + target);
        return std::max({app.canvasPaint, app.namePaint, app.textPaint}) - start;
    };

    QList<qint64> same, first, follow, switches;
    for (int round = 0; round < rounds; ++round) {
        report["active_round"] = round + 1;
        const int page = multi ? 1 + round % 3 : 0;
        if (multi) {
            const auto start = changePage(page);
            // Intentionally overlap these two selections with the first render.
            first.append(click(page, 59));
            follow.append(click(page, 119));
            switches.append(waitFrame() - start);
        }
        same.append(click(page, 89));
        same.append(click(page, 149));
        if (multi) {
            const auto start = changePage(0);
            switches.append(waitFrame() - start);
        }
        check(!doc.dirty(), "Interaction changed the fixture");
    }
    report.remove("active_round");
    report["same_page"] = summarize(same);
    if (multi) {
        report["after_page"] = summarize(first);
        report["page_followup"] = summarize(follow);
        report["switch"] = summarize(switches);
    }
}
} // namespace

int main(int argc, char **argv) {
    Probe app(argc, argv);
    app.clock.start();
    QTemporaryDir settings;
    QJsonObject report{{"schema", "lvgl-studio-local-smoke-1"},
                       {"official", false},
                       {"platform", app.platformName()},
                       {"complete", false}};
    try {
        check(settings.isValid(), "Cannot create isolated settings directory");
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, settings.path());
        app.setOrganizationName("LVGLStudioTests");
        app.setApplicationName("LocalPaintSmoke");
        app.setStyle(QStyleFactory::create("Fusion"));
        const auto args = app.arguments();
        const int rounds = args.size() == 3 ? args.at(2).toInt() : 60;
        check((args.size() == 2 || args.size() == 3) && rounds > 0,
              "Usage: studio_bench.exe <native.json> [rounds]");
        run(app, args.at(1), rounds, report);
        report["complete"] = true;
    } catch (const std::exception &error) {
        report["error"] = QString::fromUtf8(error.what());
    }
    std::cout << QJsonDocument(report).toJson(QJsonDocument::Compact).constData() << std::endl;
    return report["complete"].toBool() ? 0 : 1;
}

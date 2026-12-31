#include "window.h"
#include "project_dialogs.h"

namespace studio {
void Window::editDataPoints() {
    if (doc.mode() == Document::Running) {
        status("请先暂停仿真。");
        return;
    }
    auto apply = [this](const QJsonObject &patch) {
        QString issue;
        const auto listen =
            connect(&doc, &Document::message, this, [&issue](const QString &text) { issue = text; });
        const bool done = doc.changeProject(patch);
        disconnect(listen);
        if (!done && issue.isEmpty())
            issue = "未能应用数据点。";
        return issue;
    };
    if (editDataTable(this, doc.project(), apply))
        status("已更新数据点。导出后 studio_ui.h 的 studio_data_t 随之变化。");
}

void Window::editTargets() {
    if (doc.mode() == Document::Running) {
        status("请先暂停仿真。");
        return;
    }
    editTargetTable(this, doc.project(), [this](const QJsonObject &patch) {
        return doc.changeProject(patch) ? QString() : QString("无法应用导出目标。");
    });
}
} // namespace studio

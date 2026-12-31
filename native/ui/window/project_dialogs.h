#pragma once
#include <QJsonObject>
#include <functional>

class QWidget;

namespace studio {
// The editor applies one atomic patch on acceptance. An error keeps the
// user's input in the dialog and is shown next to the offending table.
using ApplyProjectPatch = std::function<QString(const QJsonObject &)>;
bool editDataTable(QWidget *parent, const QJsonObject &project, const ApplyProjectPatch &apply);
void editTargetTable(QWidget *parent, const QJsonObject &project, const ApplyProjectPatch &apply);
} // namespace studio

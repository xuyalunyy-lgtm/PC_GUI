#pragma once
#include <QJsonObject>
#include <QList>
#include <QSize>
namespace studio {
struct Control {
    QString type, name, category;
    QSize size;
    QString content;
    int value = 0;
};
const QList<Control> &catalog();
QJsonObject newControl(QString type, const QString &id);
QJsonObject galleryProject();
QJsonObject blankProject();
QString controlName(const QString &type);
QString layerName(const QJsonObject &node);
} // namespace studio

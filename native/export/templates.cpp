#include "templates.h"
#include <QFile>
#include <QRegularExpression>

// The templates live in a static library, so explicitly retain its resources.
static void registerTemplates() {
    Q_INIT_RESOURCE(templates);
}

namespace studio::firmware {
QByteArray load(const QString &name) {
    static const bool ready = (registerTemplates(), true);
    Q_UNUSED(ready);
    QFile f(QStringLiteral(":/studio/export/runtime/") + name);
    if (!f.open(QIODevice::ReadOnly))
        return {};
    return f.readAll().replace("\r\n", "\n");
}

bool expand(QByteArray &text, const Substitutions &values, QString *error) {
    // Latin-1 keeps byte offsets one-to-one even for UTF-8 comments. Read only
    // the input, so user data containing @TOKEN@ cannot trigger substitution.
    static const QRegularExpression token(QStringLiteral("@[A-Za-z_][A-Za-z_0-9]*@"));
    const auto input = QString::fromLatin1(text);
    auto matches = token.globalMatch(input);
    auto unused = values;
    qsizetype pos = 0;
    QByteArray result;
    while (matches.hasNext()) {
        const auto match = matches.next();
        const auto key = match.captured().toLatin1();
        const auto value = values.constFind(key);
        if (value == values.cend()) {
            if (error)
                *error = QStringLiteral("模板占位符 %1 缺少替换值。").arg(match.captured());
            return false;
        }
        unused.remove(key);
        result.append(text.constData() + pos, match.capturedStart() - pos);
        result += *value;
        pos = match.capturedEnd();
    }
    if (!unused.isEmpty()) {
        if (error)
            *error = QStringLiteral("模板中没有占位符 %1。").arg(QString::fromLatin1(unused.firstKey()));
        return false;
    }
    if (pos) {
        result.append(text.constData() + pos, text.size() - pos);
        text.swap(result);
    }
    return true;
}

bool render(const QString &name, const Substitutions &values, QByteArray &out, QString *error) {
    auto input = load(name);
    if (input.isEmpty()) {
        if (error) {
            if (name == "studio_ui.h.in" || name == "studio_lvgl.h.in")
                *error = QStringLiteral("缺少固件代码模板。");
            else if (name == "video.h.in" || name == "video.c.in")
                *error = QStringLiteral("缺少视频接口模板。");
            else
                *error = QStringLiteral("缺少固件模板 %1。").arg(name);
        }
        return false;
    }
    if (!expand(input, values, error)) {
        if (error)
            error->prepend(name + "：");
        return false;
    }
    out = std::move(input);
    return true;
}
} // namespace studio::firmware

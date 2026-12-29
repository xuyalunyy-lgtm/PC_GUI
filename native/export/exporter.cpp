#include "exporter.h"
#include "c_literals.h"
#include "font_export.h"
#include "firmware_assets.h"
#include "../src/scene.h"

#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLockFile>
#include <QMap>
#include <QRegularExpression>
#include <QScopeGuard>
#include <QSet>
#include <QTemporaryDir>

// The templates live in a static library, so explicitly retain its resources.
static void registerTemplates()
{
    Q_INIT_RESOURCE(templates);
}

namespace studio {
namespace {
using Files = QMap<QString, QByteArray>;
const QString manifest = QStringLiteral(".studio-export.json");
const QString checklist = QStringLiteral("更新清单.md");
const QString headerName = QStringLiteral("firmware/studio_ui.h");
const QString sourceName = QStringLiteral("firmware/studio_ui.c");

bool fail(QString *error, const QString &reason)
{
    if (error) *error = reason;
    return false;
}

QByteArray literal(const QString &s)
{
    // Emit UTF-8 independently of the firmware compiler's input encoding.
    // Fixed-width octal escapes cannot consume digits from the next character.
    QByteArray result("\"");
    for (unsigned char ch : s.toUtf8()) {
        if (ch >= 32 && ch <= 126 && ch != '"' && ch != '\\' && ch != '?')
            result += char(ch);
        else {
            result += '\\';
            result += char('0' + (ch >> 6));
            result += char('0' + ((ch >> 3) & 7));
            result += char('0' + (ch & 7));
        }
    }
    return result + '"';
}

QByteArray color(const QJsonValue &input, const QString &fallback)
{
    static const QRegularExpression re(QStringLiteral("\\A#[0-9A-Fa-f]{6}\\z"));
    const QString value = input.isUndefined() ? fallback : input.toString();
    if (!re.match(value).hasMatch()) return {};
    return "0x" + value.mid(1).toLatin1().toLower() + "u";
}

QByteArray load(const QString &name)
{
    QFile f(QStringLiteral(":/studio/export/runtime/") + name);
    if (!f.open(QIODevice::ReadOnly)) return {};
    return f.readAll().replace("\r\n", "\n");
}

bool emitFactory(const QStringList &controls, bool images, bool sequences, QByteArray &out, QString *error)
{
    if (images) {
        const auto code = load("widget_image.h");
        if (code.isEmpty()) return fail(error, QStringLiteral("缺少图片控件模板。"));
        if (sequences) out += "#define STUDIO_USE_SEQUENCE 1\n";
        out += "#define STUDIO_USE_IMAGE 1\n#define STUDIO_IMAGE_NATIVE 1\n" + code + "\n";
    }
    if (controls.isEmpty()) return true;
    auto factory = load("widget_factory.h");
    const auto advanced = load("widget_advanced.h");
    if (factory.isEmpty() || advanced.isEmpty())
        return fail(error, QStringLiteral("缺少 LVGL 控件模板。"));
    out += "#define STUDIO_USE_CONTROLS 1\n";
    for (const auto &kind : controls)
        out += "#define STUDIO_USE_" + kind.toLatin1().toUpper() + " 1\n";
    factory.replace("#include \"widget_advanced.h\"", advanced);
    out += factory + "\n";
    return true;
}

// A sequence uses one descriptor and a single stride. If any frame has alpha
// we must keep the original channels for *all* frames, including earlier ones.
QByteArray imagePixels(const QJsonObject &w, int count, bool v8, bool compact)
{
    const auto frames = w["frames"].toArray();
    QByteArray packed(count * (compact ? 2 : v8 ? 3 : 4) * (frames.size() + 1), Qt::Uninitialized);
    auto *out = reinterpret_cast<uchar *>(packed.data());
    // Decode one frame at a time directly into the contiguous native array.
    for (qsizetype frame = 0; frame <= frames.size(); ++frame) {
        const auto value = frame == 0 ? w["pixels"] : frames.at(frame - 1);
        const auto bytes = QByteArray::fromBase64Encoding(value.toString().toLatin1(),
                                                          QByteArray::AbortOnBase64DecodingErrors);
        if (!bytes || bytes.decoded.size() != count * 4) return {};
        const auto *src = reinterpret_cast<const uchar *>(bytes.decoded.constData());
        for (int i = 0; i < count; ++i, src += 4) {
            if (compact && src[3] != 255) return {};
            if (compact || v8) {
                *out++ = ((src[1] & 28u) << 3) | (src[2] >> 3);
                *out++ = (src[0] & 248u) | (src[1] >> 5);
            } else {
                *out++ = src[2];
                *out++ = src[1];
                *out++ = src[0];
            }
            if (!compact) *out++ = src[3];
        }
    }
    return packed;
}

} // namespace

bool firmware::compactImages(const QJsonObject &project)
{
    const auto storage = project["imageStorage"];
    return storage.isUndefined() ? project["lvgl"] == "8.4.0" || project["example"] == "album"
                                 : storage == "rgb565";
}

firmware::PackedImage firmware::packImage(const QJsonObject &w, bool v8, bool allowCompact)
{
    const int width = w["w"].toInt(), height = w["h"].toInt();
    if (width < 1 || height < 1 || width > 2047 || height > 2047) return {};
    const auto count = width * height;
    if (allowCompact && w["opacity"].toInt(255) == 255) {
        auto packed = imagePixels(w, count, v8, true);
        if (!packed.isEmpty()) return {packed, true};
    }
    return {imagePixels(w, count, v8, false), false};
}

void firmware::collectGlyphs(const QJsonObject &w, const QJsonArray &siblings, CharacterSets &sets)
{
    const auto type = w["type"].toString();
    if (type == "image") return;
    const int size = w["fontSize"].toInt(16);
    auto displayed = w["text"].toString();
    if (w["textSignal"] == "temperature") displayed += QStringLiteral("-0123456789 °C");
    if (type == "spinbox" || type == "scale" || type == "meter" || type == "chart")
        displayed += QStringLiteral("+-0123456789. ");
    for (uint cp : displayed.toUcs4())
        if (cp >= 32) sets[size].insert(cp);
    const int input = w["inputIndex"].toInt(-1);
    if (type == "keyboard" && input >= 0 && input < siblings.size()) {
        // Keyboard input is drawn with the target textarea's font.
        const int pixels = siblings.at(input).toObject()["fontSize"].toInt(16);
        for (uint cp = 32; cp <= 126; ++cp) sets[pixels].insert(cp);
    }
}

namespace {
// Repeated instances share one const array even across component boundaries.
QByteArray imageSymbol(const QByteArray &packed, bool simulator, QHash<QByteArray, int> &indices)
{
    if (packed.isEmpty()) return {};
    const auto found = indices.constFind(packed);
    const int index = found == indices.cend() ? indices.size() : found.value();
    const QByteArray symbol = (simulator || packed.size() < imageStringThreshold ? "image_" : "&image_") +
                              QByteArray::number(index);
    if (found == indices.cend()) indices.insert(packed, index);
    return symbol;
}

// MinGW x64 only. Keep the *same* native image bytes and frame boundaries as
// the C99 exporter, but let the assembler map one binary into read-only data.
// No project names or user-selected paths enter the assembly source.
bool simulatorImages(const QList<QByteArray> &images, QFile &file, QByteArray &source, QString *error)
{
    if (images.isEmpty()) return true;
    if (!file.open(QIODevice::WriteOnly | QIODevice::NewOnly))
        return fail(error, QStringLiteral("无法创建模拟器图片数据。") + file.errorString());
    source += "extern const uint8_t studio_sim_pixels[];\n";
    for (qsizetype i = 0; i < images.size(); ++i) {
        const auto &bytes = images.at(i);
        const qint64 pad = (4 - file.pos() % 4) % 4;
        if (pad && file.write("\0\0\0", pad) != pad)
            return fail(error, QStringLiteral("无法写入模拟器图片数据。") + file.errorString());
        source += "#define image_" + QByteArray::number(i) + " (studio_sim_pixels + " +
                  QByteArray::number(file.pos()) + ")\n";
        if (file.write(bytes) != bytes.size())
            return fail(error, QStringLiteral("无法写入模拟器图片数据。") + file.errorString());
    }
    const auto length = file.pos();
    if (!file.flush()) return fail(error, QStringLiteral("模拟器图片数据保存失败。") + file.errorString());
    file.close();
    source += "__asm__(\".section .rdata,\\\"dr\\\"\\n\"\n"
              "        \".balign 4\\n\"\n"
              "        \"studio_sim_pixels:\\n\"\n"
              "        \".incbin \\\"output/firmware/studio_pixels.bin\\\"\\n\"\n"
              "        \".if (. - studio_sim_pixels) != " + QByteArray::number(length) + "\\n\"\n"
              "        \".error \\\"Invalid simulator image size\\\"\\n\"\n"
              "        \".endif\\n\"\n"
              "        \".text\\n\");\n";
    return true;
}

struct VideoInfo {
    QString name;
    int durationMs = 0;
};

// Names are display-only metadata in the handoff notes. Never treat a name
// as a path, C identifier, Markdown link or instruction to read a file.
QString displayFilename(QString value)
{
    value = value.replace('\\', '/').section('/', -1).left(255);
    QString result;
    for (const auto cp : value.toUcs4()) {
        if (QChar::isSpace(cp)) result += ' ';
        else if (!QChar::isPrint(cp) || cp == '`' || cp == '<' || cp == '>') result += '_';
        else result += QChar::fromUcs4(cp);
    }
    result = result.trimmed();
    return result.isEmpty() ? QStringLiteral("未提供文件名") : result;
}

struct MediaInfo {
    bool images = false, compact = false;
    QMap<QString, VideoInfo> videos;
};

bool emitLayout(const QJsonObject &project, Files &files, const QString &fontPath, MediaInfo &media,
                QString *error, QFile *simulatorAssets = nullptr)
{
    static const bool ready = (registerTemplates(), true);
    Q_UNUSED(ready);
    const auto version = project["lvgl"].toString();
    if (project["format"].toInt() != 1 || (version != "8.4.0" && version != "9.5.0"))
        return fail(error, QStringLiteral("仅支持格式 1 和 LVGL 8.4.0 或 9.5.0。"));
    // The album targets the RGB565 preview. Other LVGL 9 projects may drive
    // a higher-depth screen, so retain full channel precision unless opted in.
    const auto storage = project["imageStorage"];
    if (!storage.isUndefined() && storage != "native" && storage != "rgb565")
        return fail(error, QStringLiteral("图片存储格式 imageStorage 应为 native 或 rgb565。"));
    media.compact = firmware::compactImages(project);
    const int width = project["width"].toInt(), height = project["height"].toInt();
    const int keep = project["keepParents"].toInt(1);
    const QJsonArray pages = project["pages"].toArray();
    if (width < 1 || height < 1 || width > 32767 || height > 32767 ||
        keep < 0 || keep > 65534 || pages.isEmpty() || pages.size() >= 65535)
        return fail(error, QStringLiteral("画布尺寸、父页保留层数或页数无效。"));

    QMap<QString, int> indices;
    const QStringList supported = controlTypes();
    QSet<QString> used;
    bool sequences = false;
    for (int i = 0; i < pages.size(); ++i) {
        const auto page = pages.at(i).toObject();
        const auto id = page["id"].toString();
        if (id.isEmpty() || id.contains(QChar::Null) || indices.contains(id))
            return fail(error, QStringLiteral("页面标识无效或重复。"));
        indices.insert(id, i);
        for (auto item : page["widgets"].toArray()) {
            const auto widget = item.toObject();
            const auto type = widget["type"].toString();
            if (!supported.contains(type))
                return fail(error, QStringLiteral("页面 %1 包含不支持的控件 %2。").arg(id, type));
            used.insert(type);
            if (type == "image") {
                const auto frames = widget["frames"];
                const auto count = frames.toArray().size();
                const auto period = widget["frameMs"].isUndefined() ? 0 : widget["frameMs"].toInt(-1);
                if ((!frames.isUndefined() && !frames.isArray()) || count > 31 ||
                    (count ? period < 20 || period > 5000 : period != 0))
                    return fail(error, QStringLiteral("页面 %1 的图片帧数或播放间隔无效。").arg(id));
                sequences |= count > 0;
                const auto clip = widget["videoId"].toString();
                if (!clip.isEmpty()) media.videos.insert(clip, VideoInfo{});
            }
        }
    }
    media.images = used.remove("image");
    const bool buttons = used.contains("button");
    for (auto basic : {"box", "button", "label"}) used.remove(basic);
    auto controls = used.values();
    controls.sort();
    const int initial = indices.value(project["initialPage"].toString(), -1);
    if (initial < 0) return fail(error, QStringLiteral("起始页面不存在。"));

    QByteArray header = load("studio_ui.h.in"), source = load("studio_ui.c.in");
    if (header.isEmpty() || source.isEmpty())
        return fail(error, QStringLiteral("缺少固件代码模板。"));
    header.replace("@MAJOR@", version.left(1).toLatin1())
          .replace("@MINOR@", version.mid(2, 1).toLatin1())
          .replace("@WIDTH@", QByteArray::number(width))
          .replace("@HEIGHT@", QByteArray::number(height))
          .replace("@PAGE_COUNT@", QByteArray::number(pages.size()))
          .replace("@KEEP@", QByteArray::number(keep))
          .replace("@STACK@", QByteArray::number(qMax(32, keep + 1)));
    QByteArray api, video;
    if (!media.videos.isEmpty()) {
        // resolveProject validates references. Never decode or emit mp4 here.
        for (const auto &entry : project["videos"].toArray()) {
            const auto asset = entry.toObject();
            auto it = media.videos.find(asset["id"].toString());
            if (it != media.videos.end())
                it.value() = {displayFilename(asset["name"].toString()), asset["durationMs"].toInt()};
        }
        api = load("video.h.in");
        video = load("video.c.in");
        if (api.isEmpty() || video.isEmpty()) return fail(error, QStringLiteral("缺少视频接口模板。"));
        api.replace("@VIDEO_BYTES@", version == "8.4.0" ? "3" : "4")
           .replace("@COMPACT_VIDEO@", media.compact ? "1" : "0")
           .replace("@VIDEO_FORMAT@", version == "8.4.0" ? "little-endian RGB565 + A8" : "BGRA8888");
        video.replace("@COMPACT_VIDEO@", media.compact ? "1" : "0");
    }
    header.replace("@VIDEO_API@", api);
    source.replace("@VIDEO_RUNTIME@", video);
    QByteArray factory;
    if (!emitFactory(controls, media.images, sequences, factory, error)) return false;
    if (buttons) factory += "#define STUDIO_HAS_BUTTON 1\n";
    QHash<QByteArray, int> imageIds;
    bool labels = false;
    CharacterSets sets;
    QByteArray layout = "#define INITIAL_PAGE " + QByteArray::number(initial) + "\n";
    QByteArray pageData = "static const page_t pages[STUDIO_PAGE_COUNT] = {\n";
    for (int pi = 0; pi < pages.size(); ++pi) {
        const auto page = pages.at(pi).toObject();
        const auto id = page["id"].toString();
        const auto bg = color(page["bg"], "#ffffff");
        const auto widgets = page["widgets"].toArray();
        if (bg.isEmpty() || !page["widgets"].isArray() || widgets.size() >= 65535)
            return fail(error, QStringLiteral("页面 %1 的背景色或控件列表无效。").arg(id));
        const QByteArray symbol = "widgets_" + QByteArray::number(pi);
        pageData += "    {" + literal(id) + ", " + (widgets.isEmpty() ? QByteArray("NULL") : symbol)
                  + ", " + bg + ", " + QByteArray::number(widgets.size()) + "},\n";
        if (widgets.isEmpty()) continue;
        layout += "static const widget_t " + symbol + "[] = {\n";
        QSet<QString> seen;
        for (const auto entry : widgets) {
            const auto w = entry.toObject();
            const auto name = w["id"].toString(), type = w["type"].toString();
            const auto text = w["text"].toString(), action = w["action"].toString();
            const auto signal = w["visibleSignal"].toString(), binding = w["textSignal"].toString();
            const auto background = color(w["bg"], "#ffffff"), foreground = color(w["fg"], "#18283d");
            const int x = w["x"].toInt(), y = w["y"].toInt();
            const int ww = w["w"].toInt(), wh = w["h"].toInt();
            const int opacity = w["opacity"].toInt(255), radius = w["radius"].toInt();
            const int size = w["fontSize"].toInt(16);
            const bool button = type == "button", image = type == "image", control = used.contains(type);
            // Control-specific ranges and option counts were checked by resolveProject.
            const int value = w["value"].toInt(), minimum = w["min"].toInt(), maximum = w["max"].toInt(100);
            int target = action == "push" ? indices.value(w["target"].toString(), -1) : 0;
            if (type == "keyboard") {
                const int input = w["inputIndex"].toInt(-1);
                target = input < 0 ? UINT16_MAX : input;
                if (input >= 0) {
                    if (input >= widgets.size() || widgets.at(input).toObject()["type"] != "textarea")
                        return fail(error, QStringLiteral("键盘 %1 关联的输入框无效。").arg(name));
                }
            }
            if (name.isEmpty() || name.contains(QChar::Null) || seen.contains(name) ||
                text.contains(QChar::Null) ||
                x < -32768 || x > 32767 || y < -32768 || y > 32767 || ww < 1 || ww > 32767 ||
                wh < 1 || wh > 32767 || opacity < 0 || opacity > 255 || radius < 0 || radius > 65535 ||
                size < 1 || size > 128 || background.isEmpty() || foreground.isEmpty() ||
                (!signal.isEmpty() && signal != "alarm" && signal != "door") ||
                (!binding.isEmpty() && (binding != "temperature" || control || image)) || target < 0 ||
                (!action.isEmpty() && (!button || (action != "push" && action != "back" && action != "confirm"))))
                return fail(error, QStringLiteral("页面 %1 的控件 %2 包含无效属性、绑定或动作。").arg(id, name));
            seen.insert(name);
            const auto packed = image ? firmware::packImage(w, version == "8.4.0", media.compact)
                                      : firmware::PackedImage{};
            const auto payload = image ? imageSymbol(packed.bytes, simulatorAssets != nullptr, imageIds)
                                       : literal(text);
            if (payload.isEmpty())
                return fail(error, QStringLiteral("页面 %1 的图片 %2 缺少有效 RGBA 像素。").arg(id, name));
            if (!image && !control && (!text.isEmpty() || !binding.isEmpty())) labels = true;
            firmware::collectGlyphs(w, widgets, sets);
            QByteArray flags = button ? "BUTTON" : image ? "IMAGE_ASSET" : "0";
            if (packed.rgb565) flags += " | IMAGE_RGB565";
            if (w["initialHidden"].toBool()) flags += " | INITIAL_HIDDEN";
            if (!binding.isEmpty()) flags += " | TEMPERATURE";
            const auto key = image ? w["videoId"].toString() : action == "confirm" ? name : QString{};
            layout += "    {" + payload + ", " + (key.isEmpty() ? QByteArray("NULL") : literal(key))
                    + ", " + background + ", " + foreground + ", ";
            // Images have no navigation target or font. Reuse those slots so
            // one sequence adds no metadata cost to all other controls.
            const int extraFrames = image ? int(w["frames"].toArray().size()) : 0;
            for (int field : {x, y, ww, wh, extraFrames ? extraFrames + 1 : target,
                              extraFrames ? w["frameMs"].toInt() : size, radius, opacity})
                layout += QByteArray::number(field) + ", ";
            if (!controls.isEmpty()) {
                for (int field : {value, minimum, maximum}) layout += QByteArray::number(field) + ", ";
                layout += "STUDIO_WIDGET_" + (control ? type.toLatin1().toUpper() : QByteArray("BASIC")) + ", ";
            }
            layout += flags + ", " + (signal == "alarm" ? "ALARM_SIGNAL" : signal == "door" ? "DOOR_SIGNAL" : "NO_SIGNAL")
                    + ", " + (action == "push" ? "PUSH_PAGE" : action == "back" ? "GO_BACK" :
                              action == "confirm" ? "CONFIRM" : "NO_ACTION") + "},\n";
        }
        layout += "};\n";
    }
    QByteArray fonts;
    if (labels) factory += "#define STUDIO_HAS_TEXT 1\n";
    if ((labels || !controls.isEmpty()) && !emitFonts(sets, fontPath, fonts, error)) return false;
    source.replace("@FACTORY@", factory);
    source.replace("@FONTS@", fonts);
    // An initializer for several large pictures may occupy hundreds of MB.
    // Write it straight into the final source in deterministic project order.
    const auto marker = source.indexOf("@LAYOUT@");
    if (marker < 0) return fail(error, QStringLiteral("固件模板缺少布局插入点。"));
    const auto suffix = source.mid(marker + 8);
    source.truncate(marker);
    QList<QByteArray> assets(imageIds.size());
    qsizetype capacity = source.size() + layout.size() + pageData.size() + suffix.size() + 2;
    for (auto it = imageIds.cbegin(); it != imageIds.cend(); ++it) {
        assets[it.value()] = it.key();
        if (!simulatorAssets) capacity += imageSourceSize(it.key().size());
    }
    source.reserve(capacity);
    if (simulatorAssets) {
        if (!simulatorImages(assets, *simulatorAssets, source, error)) return false;
    } else {
        for (qsizetype i = 0; i < assets.size(); ++i) {
            source += "STUDIO_IMAGE_ALIGN ";
            appendImageArray(source, "image_" + QByteArray::number(i), assets.at(i));
        }
    }
    source.append(layout).append(pageData).append("};").append(suffix);
    files.insert(headerName, header);
    files.insert(sourceName, source);
    return true;
}

QString digest(const QByteArray &data)
{
    return QString::fromLatin1(QCryptographicHash::hash(data, QCryptographicHash::Sha256).toHex());
}

bool unchanged(const QString &path, const QString &expected)
{
    QFile f(path);
    const QFileInfo info(f);
    if (expected.isEmpty() || !info.isFile() || info.isSymLink() || !f.open(QIODevice::ReadOnly))
        return false;
    QCryptographicHash sha(QCryptographicHash::Sha256);
    return sha.addData(&f) && QString::fromLatin1(sha.result().toHex()) == expected;
}

bool ownedFiles(const QDir &out, const Files &files, QJsonObject &hashes, QString *error)
{
    const QDir firmware(out.filePath("firmware"));
    const QFileInfo folder(firmware.path());
    if (folder.isSymLink() || folder.isJunction())
        return fail(error, QStringLiteral("固件输出目录不能是符号链接。"));
    const auto names = firmware.entryList(QDir::AllEntries | QDir::Hidden | QDir::System | QDir::NoDotAndDotDot);
    for (const auto &name : names)
        if (!files.contains("firmware/" + name))
            return fail(error, QStringLiteral("固件输出目录含其他文件，请另选空目录。"));
    QFile record(out.filePath(manifest));
    if (record.exists()) {
        if (QFileInfo(record).isSymLink() || record.size() > 65536)
            return fail(error, QStringLiteral("上一次交付记录无效。%1").arg(record.fileName()));
        if (!record.open(QIODevice::ReadOnly))
            return fail(error, QStringLiteral("无法读取交付记录 %1，%2").arg(record.fileName(), record.errorString()));
        const auto data = record.readAll();
        hashes = QJsonDocument::fromJson(data).object()["files"].toObject();
        if (hashes.keys() != files.keys()) return fail(error, QStringLiteral("交付记录无效。"));
        hashes.insert(manifest, digest(data));
    }
    for (const auto &name : files.keys()) {
        const auto path = out.filePath(name);
        if (QFile::exists(path) && !unchanged(path, hashes.value(name).toString()))
            return fail(error, QStringLiteral("文件已修改或归属未知，已停止导出。%1").arg(name));
    }
    return true;
}

// Keep backups private, but stage new files beside their final destination.
// On Windows a rename from QTemporaryDir would carry its owner-only ACL into
// the export, preventing another account with access to this folder from
// reading the generated files.
bool publish(const QDir &out, const Files &files, const QJsonObject &previous, QString *error)
{
    QTemporaryDir stage(out.filePath(".studio-XXXXXX"));
    if (!stage.isValid() || !QDir(stage.path()).mkpath("old/firmware"))
        return fail(error, QStringLiteral("无法建立临时导出目录。"));
    if (!out.mkpath("firmware")) return fail(error, QStringLiteral("无法创建 firmware 目录。"));
    const auto suffix = QFileInfo(stage.path()).fileName() + ".part";
    QStringList staged;
    const auto cleanup = qScopeGuard([&] {
        for (const auto &path : staged) QFile::remove(path);
    });
    for (auto it = files.cbegin(); it != files.cend(); ++it) {
        QFile f(out.filePath(it.key()) + suffix);
        if (!f.open(QIODevice::WriteOnly | QIODevice::NewOnly)) return fail(error, f.errorString());
        staged.append(f.fileName());
        if (f.write(it.value()) != it.value().size() || !f.flush())
            return fail(error, f.errorString());
    }
    QStringList backed, published;
    auto paths = files.keys();
    paths.removeOne(manifest);
    paths.append(manifest);
    for (const auto &name : paths) {
        const auto dest = out.filePath(name);
        if (QFile::exists(dest)) {
            const auto backup = stage.filePath("old/" + name);
            if (!previous.contains(name) || !QFile::rename(dest, backup)) break;
            backed.append(name);
            // A different application may have edited the file during staging.
            if (!unchanged(backup, previous.value(name).toString())) break;
        }
        if (!QFile::rename(dest + suffix, dest)) break;
        published.append(name);
    }
    if (published.size() == paths.size()) return true;
    bool restored = true;
    for (const auto &name : published)
        restored &= QFile::rename(out.filePath(name), out.filePath(name) + suffix);
    for (const auto &name : backed)
        restored &= QFile::rename(stage.filePath("old/" + name), out.filePath(name));
    if (!restored) {
        stage.setAutoRemove(false);
        return fail(error, QStringLiteral("导出中断，未完全恢复，请核对备份。%1").arg(stage.path()));
    }
    return fail(error, QStringLiteral("导出未完成，原文件已保留。请检查文件权限或占用。"));
}
} // namespace

bool exportSimulatorFirmware(const QJsonObject &project, const QString &outputDir, QString *error,
                             const QString &fontPath)
{
    if (error) error->clear();
    const QDir out(outputDir);
    if (out.dirName() != "output" || !out.mkpath(".") || !out.mkdir("firmware"))
        return fail(error, QStringLiteral("模拟器需要全新的临时目录 output/firmware。"));
    QString reason;
    const auto expanded = resolveProject(project, &reason);
    if (expanded.isEmpty() || !reason.isEmpty())
        return fail(error, reason.isEmpty() ? QStringLiteral("无法展开工程。") : reason);
    Files files;
    MediaInfo media;
    QFile assets(out.filePath("firmware/studio_pixels.bin"));
    if (!emitLayout(expanded, files, fontPath, media, error, &assets)) return false;
    for (auto it = files.cbegin(); it != files.cend(); ++it) {
        QFile file(out.filePath(it.key()));
        if (!file.open(QIODevice::WriteOnly | QIODevice::NewOnly) ||
            file.write(it.value()) != it.value().size() || !file.flush())
            return fail(error, QStringLiteral("写入模拟器代码失败。") + file.errorString());
    }
    return true;
}

bool exportFirmware(const QJsonObject &project, const QString &outputDir, QString *error, const QString &fontPath)
{
    if (error) error->clear();
    if (outputDir.trimmed().isEmpty()) return fail(error, QStringLiteral("请选择独立的导出目录。"));
    Files files;
    QString reason;
    const auto expanded = resolveProject(project, &reason);
    if (expanded.isEmpty() || !reason.isEmpty())
        return fail(error, reason.isEmpty() ? QStringLiteral("无法展开工程。") : reason);
    MediaInfo media;
    if (!emitLayout(expanded, files, fontPath, media, error)) return false;
    QDir out(outputDir);
    if (!out.mkpath(".")) return fail(error, QStringLiteral("无法创建导出目录。"));
    QLockFile lock(out.filePath(".studio-export.lock"));
    if (!lock.tryLock()) return fail(error, QStringLiteral("无法锁定导出目录。"));
    files.insert(checklist, {});
    QJsonObject previous;
    if (!ownedFiles(out, files, previous, error)) return false;
    QString notes = QStringLiteral("# LVGL %1 交付清单\n\n将 firmware 目录内的文件复制到独立 UI 目录。"
        "首次接入时将 studio_ui.c 加入编译，平台同步与业务逻辑放在生成目录之外。\n\n")
        .arg(project["lvgl"].toString());
    QJsonObject hashes;
    for (const auto &name : {headerName, sourceName}) {
        const auto hash = digest(files[name]);
        const auto change = !QFile::exists(out.filePath(name)) ? QStringLiteral("新增") :
            (previous[name].toString() == hash ? QStringLiteral("未变") : QStringLiteral("更新"));
        notes += QStringLiteral("- %1  %2\n").arg(change, name);
        hashes.insert(name, hash);
    }
    if (media.images) {
        if (media.compact)
            notes += QStringLiteral("\n全不透明的图片和动图使用小端 RGB565，每像素 2 字节。"
                                    "含透明像素或控件透明度低于 255 时，整段保留透明通道。");
        else notes += QStringLiteral("\n本工程按原生精度保存所有图片、动图和常规接口提交的视频帧。");
        if (project["lvgl"] == "8.4.0")
            notes += QStringLiteral("透明格式为 RGB565 加逐像素透明度。请在 lv_conf.h 设置 "
                                    "LV_COLOR_DEPTH 为 16、LV_COLOR_16_SWAP 为 0。\n");
        else notes += media.compact
            ? QStringLiteral("透明格式为 BGRA8888。请启用 RGB565 和 ARGB8888 绘制支持。\n")
            : QStringLiteral("图片使用 BGRA8888 字节顺序。请启用 ARGB8888 绘制支持。\n");
    }
    notes += QStringLiteral("\n初始化 LVGL 后调用 studio_start，在 UI 循环中调用 studio_process。"
                            "按 studio_ui.h 配置平台回调，使用 studio_post 投递数据与页面请求。"
                            "文字所需的字形已随代码生成，可选用自定义字库。\n");
    if (!media.videos.isEmpty()) {
        notes += QStringLiteral("\n## 视频接入\n\n默认显示封面，生成目录不含 MP4 文件或解码器。"
                               "板端需按下列 ID 提供媒体文件和解码服务。\n\n");
        for (auto it = media.videos.cbegin(); it != media.videos.cend(); ++it)
            notes += QStringLiteral("- `%1` → `%2`，时长 %3 ms\n")
                         .arg(it.key(), it->name, QString::number(it->durationMs));
        notes += QStringLiteral("\n若解码器直接输出不透明的小端 RGB565，可调用 "
                                "studio_video_frame_rgb565(token, pixels, width * height * 2)。"
                                "frame_bytes 仍表示原接口 studio_video_frame 的输入字节数。"
                                "两种入口在 UI 任务中同步复制。直接提交 RGB565 时每像素保存 2 字节。\n");
        if (media.compact)
            notes += QStringLiteral("原接口提交全不透明画面且控件透明度为 255 时，也按每像素 2 字节保存。\n");
        notes += QStringLiteral("\n在 UI 任务内，先调用 studio_process，再调用下例的 pump_video。"
                                "解码器按报告的宽高输出逐行紧密排列的%1，字节数为 frame_bytes。"
                                "解码帧应携带原始请求的 token，切页或隐藏后过期帧会被拒绝。"
                                "三个 board_ 函数由板端实现。board_select 收到空 ID 时停止播放，"
                                "board_take_frame 在没有可用帧时立即返回 NULL。\n\n")
                     .arg(project["lvgl"] == "8.4.0" ? "小端 RGB565 + A8" : "BGRA8888");
        notes += QStringLiteral(R"(~~~c
#include "studio_ui.h"
void board_select(const char *id, uint32_t token, uint16_t width, uint16_t height);
const uint8_t *board_take_frame(uint32_t *token, uint32_t *size);
void board_release(const uint8_t *pixels);

studio_status_t pump_video(void)
{
    static uint32_t active;
    studio_video_t video;
    studio_status_t rc = studio_video_get(&video);
    if (rc != STUDIO_OK && rc != STUDIO_INVALID) return rc;
    if (active != video.token) {
        board_select(video.id, video.token, video.width, video.height);
        active = video.token;
    }
    uint32_t token, size;
    const uint8_t *pixels = board_take_frame(&token, &size);
    if (!pixels) return STUDIO_OK;
    rc = studio_video_frame(token, pixels, size);
    board_release(pixels);
    return rc;
}
~~~

帧提交同步复制，返回后可归还解码缓冲。STUDIO_STALE 表示已丢弃过期帧。播放结束可用 studio_video_frame(video.token, NULL, 0) 恢复封面，下一次查询会获得新 token。若需停留在封面，请在板端等待下一次播放请求再启动解码。播放期间 UI 最多保留一帧额外像素。
)");
    }
    files[checklist] = notes.toUtf8();
    hashes.insert(checklist, digest(files[checklist]));
    files.insert(manifest, QJsonDocument(QJsonObject{{"files", hashes}}).toJson());
    return publish(out, files, previous, error);
}
} // namespace studio

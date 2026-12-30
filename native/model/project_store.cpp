#include "project_store.h"

#include <QCryptographicHash>
#include <QFile>
#include <QDir>
#include <QFileInfo>
#include <QSet>
#include <QJsonArray>
#include <QJsonDocument>
#include <QSaveFile>
#include <QSemaphore>
#include <QThreadPool>
#include <QtEndian>
#include <array>
#include <cstring>
#include <zlib.h>

namespace studio {
namespace {
// LVGS v1/v2: magic, media records, deflated compact project JSON, two LE32
// lengths (JSON bytes, compressed bytes), then SHA-256 of all preceding bytes.
// Each record: codec byte, LE32 raw length, LE32 stored length, payload.
// V1 records are sequential. V2 indexes image records by the digest of
// their original RGBA bytes. A second occurrence takes no space in the stream.
// Video records are still sequential and never transcoded.
const QByteArray legacyMagic("LVGS\x01\r\n\x1a", 8);
const QByteArray magic("LVGS\x02\r\n\x1a", 8);
constexpr qsizetype checksumSize = 32, footerSize = 8 + checksumSize;
constexpr qsizetype mib = 1024 * 1024, fileLimit = 512 * mib, jsonLimit = 64 * mib;
enum Codec : quint8 { Video, Raw, RGB, RGBA, DeltaRGB, DeltaRGBA, Repeat };

bool fail(QString *error, const QString &message) {
    if (error)
        *error = message;
    return false;
}

void appendLength(QByteArray &out, quint32 size) {
    const quint32 little = qToLittleEndian(size);
    out.append(reinterpret_cast<const char *>(&little), sizeof(little));
}

QByteArray compressBytes(QByteArrayView bytes) {
    uLongf length = compressBound(uLong(bytes.size()));
    QByteArray out(length, Qt::Uninitialized);
    if (compress2(reinterpret_cast<Bytef *>(out.data()), &length,
                  reinterpret_cast<const Bytef *>(bytes.data()), uLong(bytes.size()), 5) != Z_OK)
        return {};
    out.resize(length);
    return out;
}

// Allocate only a validated, budgeted length. Neither a malicious deflate
// stream nor a forged length is allowed to grow the destination.
QByteArray expandBytes(QByteArrayView bytes, qsizetype expected) {
    if (bytes.isEmpty() || expected <= 0 || expected > jsonLimit)
        return {};
    uLongf length = uLongf(expected);
    uLong consumed = uLong(bytes.size());
    QByteArray out(expected, Qt::Uninitialized);
    if (uncompress2(reinterpret_cast<Bytef *>(out.data()), &length,
                    reinterpret_cast<const Bytef *>(bytes.data()), &consumed) != Z_OK ||
        length != uLongf(expected) || consumed != uLong(bytes.size()))
        return {};
    return out;
}

// Store green and the red/blue differences from green. Predict from the
// preceding pixel, or the preceding frame for animations with static regions.
// All subtractions wrap modulo 256 and are reversible even for alpha zero.
QByteArray packPixels(const QByteArray &bytes, const QByteArray &previous, Codec &codec) {
    const auto *src = reinterpret_cast<const uchar *>(bytes.constData());
    const auto *prev = reinterpret_cast<const uchar *>(previous.constData());
    const qsizetype count = bytes.size() / 4;
    bool opaque = true;
    for (qsizetype i = 3; i < bytes.size(); i += 4)
        if (src[i] != 255) {
            opaque = false;
            break;
        }
    bool temporal = false;
    if (previous.size() == bytes.size()) {
        if (previous == bytes) {
            codec = Repeat;
            return {};
        }
        qsizetype equal = 0;
        for (qsizetype i = 0; i < count; i += 16)
            if (!std::memcmp(src + 4 * i, prev + 4 * i, 4))
                ++equal;
        temporal = equal * 32 > count;
    }
    codec = temporal ? (opaque ? DeltaRGB : DeltaRGBA) : (opaque ? RGB : RGBA);
    QByteArray filtered(count * (opaque ? 3 : 4), Qt::Uninitialized);
    auto *dest = reinterpret_cast<uchar *>(filtered.data());
    const uchar zero[4]{};
    for (qsizetype i = 0; i < count; ++i, src += 4) {
        const uchar *base = temporal ? prev + 4 * i : i ? src - 4 : zero;
        const int green = src[1] - base[1];
        *dest++ = uchar(src[0] - base[0] - green);
        *dest++ = uchar(green);
        *dest++ = uchar(src[2] - base[2] - green);
        if (!opaque)
            *dest++ = uchar(src[3] - base[3]);
    }
    auto compressed = compressBytes(filtered);
    if (compressed.isEmpty() || compressed.size() >= bytes.size()) {
        codec = Raw;
        return bytes;
    }
    return compressed;
}

QByteArray unpackPixels(quint8 codec, QByteArrayView stored, qsizetype length, const QByteArray &previous) {
    if (codec == Raw)
        return stored.size() == length ? stored.toByteArray() : QByteArray{};
    if (codec == Repeat)
        return stored.isEmpty() && previous.size() == length ? previous : QByteArray{};
    if (codec < RGB || codec > DeltaRGBA)
        return {};
    const bool temporal = codec == DeltaRGB || codec == DeltaRGBA;
    const bool opaque = codec == RGB || codec == DeltaRGB;
    if (temporal && previous.size() != length)
        return {};
    const auto filtered = expandBytes(stored, (length / 4) * (opaque ? 3 : 4));
    if (filtered.isEmpty())
        return {};
    auto *src = reinterpret_cast<const uchar *>(filtered.constData());
    const auto *prev = reinterpret_cast<const uchar *>(previous.constData());
    QByteArray pixels(length, Qt::Uninitialized);
    auto *dest = reinterpret_cast<uchar *>(pixels.data());
    const uchar zero[4]{};
    for (qsizetype i = 0; i < length; i += 4, dest += 4) {
        const uchar *base = temporal ? prev + i : i ? dest - 4 : zero;
        dest[0] = uchar(src[0] + src[1] + base[0]);
        dest[1] = uchar(src[1] + base[1]);
        dest[2] = uchar(src[2] + src[1] + base[2]);
        dest[3] = opaque ? 255 : uchar(src[3] + base[3]);
        src += opaque ? 3 : 4;
    }
    return pixels;
}

// Keep at most four small frames in flight. Workers only see implicitly
// shared input bytes and one private slot. The writer drains them in order.
class Encoder {
    struct Job {
        QSemaphore ready;
        Codec codec = Raw;
        quint32 size = 0;
        QByteArray payload;
    };
    std::array<Job, 4> jobs;
    size_t first = 0, running = 0;
    QThreadPool pool; // Destroyed before the slots even on a validation failure.

    void append(Codec codec, quint32 size, const QByteArray &payload) {
        data.append(char(codec));
        appendLength(data, size);
        appendLength(data, quint32(payload.size()));
        data.append(payload);
    }

    void drainOne() {
        auto &job = jobs[first];
        job.ready.acquire();
        append(job.codec, job.size, job.payload);
        job.payload.clear();
        first = (first + 1) % jobs.size();
        --running;
    }

public:
    QByteArray data = magic;
    void finish() {
        while (running)
            drainOne();
    }

    void submit(bool video, const QByteArray &bytes, const QByteArray &previous) {
        if (video || bytes.size() < 65536 || bytes.size() > mib) {
            finish();
            Codec codec = Video;
            const auto payload = video ? bytes : packPixels(bytes, previous, codec);
            append(codec, quint32(bytes.size()), payload);
            return;
        }
        if (running == jobs.size())
            drainOne();
        auto *job = &jobs[(first + running++) % jobs.size()];
        job->size = quint32(bytes.size());
        pool.start([job, bytes, previous] {
            job->payload = packPixels(bytes, previous, job->codec);
            job->ready.release();
        });
    }
};

struct Media {
    Encoder *output = nullptr;
    QString assetDir;
    bool legacy = false, savingJson = false;
    QSet<QString> written;
    QHash<QString, QJsonValue> loaded;
    QHash<QString, qsizetype> externalSizes;

    static QString fingerprint(const QByteArray &bytes) {
        return QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
    }

    // The JSON carries no filenames. A fixed-length digest is the only
    // accepted key. Never follow a redirected store or replace changed bytes.
    bool asset(const QString &key, QByteArray &bytes) {
        issue = "图片资源缺失、已损坏或无法访问。\n" + assetDir + "/" + key.left(64) + ".rgba";
        if (key.size() != 64)
            return false;
        for (const auto c : key)
            if (!(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f'))
                return false;
        QDir folder(assetDir);
        const QFileInfo parent(assetDir);
        if (parent.isSymLink() || parent.isJunction())
            return false;
        if (!folder.exists() && (!savingJson || !folder.mkpath(".")))
            return false;
        const auto path = folder.filePath(key + ".rgba");
        const QFileInfo info(path);
        if (info.isSymLink() || info.isJunction())
            return false;
        if (!info.exists() && savingJson) {
            // Publish a complete file before committing the referring JSON.
            QSaveFile out(path);
            if (!out.open(QIODevice::WriteOnly) || out.write(bytes) != bytes.size() || !out.commit())
                return false;
        } else {
            if (!info.isFile() || info.size() < 4 || info.size() > 64 * mib || info.size() % 4)
                return false;
            QFile file(path);
            if (!file.open(QIODevice::ReadOnly))
                return false;
            if (savingJson) {
                QCryptographicHash hash(QCryptographicHash::Sha256);
                if (!hash.addData(&file) || hash.result().toHex() != key.toLatin1())
                    return false;
            } else {
                bytes = file.read(info.size());
                if (bytes.size() != info.size() || !file.atEnd() || fingerprint(bytes) != key)
                    return false;
            }
        }
        issue.clear();
        return true;
    }

    QByteArrayView records;
    qsizetype images = 192 * mib, videos = 96 * mib;
    int index = 0;
    QString issue;

    bool reserve(bool video, qsizetype size) {
        auto &remaining = video ? videos : images;
        if (size <= 0 || size > remaining || (!video && (size > 64 * mib || size % 4 != 0))) {
            issue = video ? "视频数据无效或总量超过 96 MiB" : "图片数据无效或总量超过 192 MiB";
            return false;
        }
        remaining -= size;
        return true;
    }

    bool field(QJsonValue &field, bool video, QByteArray &previous) {
        const bool external = !assetDir.isEmpty();
        if (external && video)
            return true;
        if (external && !savingJson) {
            const auto ref = field.toObject();
            if (!ref.contains("$rgba"))
                return true; // Legacy inline JSON.
            const auto key = ref.value("$rgba").toString();
            if (ref.size() != 1)
                return false;
            if (loaded.contains(key)) {
                field = loaded.value(key);
                return reserve(false, externalSizes.value(key));
            }
            QByteArray raw;
            if (!asset(key, raw) || !reserve(false, raw.size()))
                return false;
            field = QString::fromLatin1(raw.toBase64());
            loaded.insert(key, field);
            externalSizes.insert(key, raw.size());
            return true;
        }
        if (!field.isString())
            return true;
        const auto value = field.toString();
        const QString tag = "@" + QString::number(index);
        QByteArray bytes;
        if (output || savingJson) {
            // Escape literal tags in extension data. Noncanonical base64 is
            // kept as text so reopening never normalizes a user's JSON.
            if (value.startsWith('@')) {
                if (output)
                    field = "@" + value;
                return true;
            }
            if (value.isEmpty())
                return true;
            if (value.size() > 128 * mib)
                return false;
            const auto encoded = value.toLatin1();
            bytes = QByteArray::fromBase64(encoded, QByteArray::AbortOnBase64DecodingErrors);
            if (bytes.isEmpty() || (!video && bytes.size() % 4) || bytes.toBase64() != encoded)
                return true;
            if (!reserve(video, bytes.size()))
                return false;
            if (!video) {
                const auto key = fingerprint(bytes);
                if (savingJson) {
                    if (!written.contains(key) && !asset(key, bytes))
                        return false;
                    field = QJsonObject{{"$rgba", key}};
                } else {
                    if (!written.contains(key))
                        output->submit(false, bytes, previous);
                    field = "@rgba:" + key;
                }
                written.insert(key);
            } else {
                output->submit(true, bytes, previous);
                field = tag;
            }
        } else {
            if (value.startsWith("@@")) {
                field = value.mid(1);
                return true;
            }
            if (!value.startsWith('@'))
                return true;
            const bool hashed = !legacy && !video;
            if (hashed) {
                if (!value.startsWith("@rgba:") || value.size() != 70)
                    return false;
                if (loaded.contains(value)) {
                    field = loaded.value(value);
                    previous = QByteArray::fromBase64(field.toString().toLatin1());
                    ++index;
                    return reserve(false, previous.size());
                }
            } else if (value != tag)
                return false;
            if (records.size() < 9)
                return false;
            const quint8 codec = quint8(records[0]);
            const auto raw = qFromLittleEndian<quint32>(records.data() + 1);
            const auto packed = qFromLittleEndian<quint32>(records.data() + 5);
            records = records.sliced(9);
            if (video != (codec == Video) || packed > records.size() || !reserve(video, raw))
                return false;
            const auto payload = records.first(packed);
            if (video && raw != packed)
                return false;
            bytes = video ? payload.toByteArray() : unpackPixels(codec, payload, raw, previous);
            if (bytes.size() != raw)
                return false;
            records = records.sliced(packed);
            if (hashed && fingerprint(bytes) != value.mid(6))
                return false;
            field = QString::fromLatin1(bytes.toBase64());
            if (hashed)
                loaded.insert(value, field);
        }
        if (!video)
            previous = std::move(bytes);
        ++index;
        return true;
    }

    // Visit the first image before its ordered frame array. Recursing through
    // all other nodes covers nested components and instance overrides too.
    bool visit(QJsonValue &node, int depth = 0) {
        if (depth > 128) {
            issue = "工程内容嵌套层数过多";
            return false;
        }
        if (node.isObject()) {
            auto obj = node.toObject();
            QByteArray previous;
            for (auto key : {"pixels", "mp4"}) {
                auto value = obj.value(key);
                if (!value.isString() && !(value.isObject() && value.toObject().contains("$rgba")))
                    continue;
                if (!field(value, QLatin1StringView(key) == "mp4", previous))
                    return false;
                obj[key] = value;
            }
            for (const auto &key : obj.keys()) {
                auto child = obj.value(key);
                if (!child.isObject() && !child.isArray())
                    continue;
                if (key == "frames" && child.isArray()) {
                    auto frames = child.toArray();
                    for (qsizetype i = 0; i < frames.size(); ++i) {
                        auto frame = frames.at(i);
                        if (!field(frame, false, previous))
                            return false;
                        frames[i] = frame;
                    }
                    child = frames;
                } else if (!visit(child, depth + 1))
                    return false;
                obj[key] = child;
            }
            node = obj;
        } else if (node.isArray()) {
            auto a = node.toArray();
            for (qsizetype i = 0; i < a.size(); ++i) {
                auto child = a.at(i);
                if (!visit(child, depth + 1))
                    return false;
                a[i] = child;
            }
            node = a;
        }
        return true;
    }
};

QByteArray pack(const QJsonObject &project, QString *error) {
    Encoder writer;
    Media media;
    media.output = &writer;
    QJsonValue root = project;
    if (!media.visit(root)) {
        fail(error, media.issue.isEmpty() ? QString("无法打包工程媒体") : media.issue);
        return {};
    }
    const auto json = QJsonDocument(root.toObject()).toJson(QJsonDocument::Compact);
    if (json.size() > jsonLimit) {
        fail(error, "工程描述超过 64 MiB");
        return {};
    }
    const auto compressed = compressBytes(json);
    if (compressed.isEmpty()) {
        fail(error, "工程描述压缩失败");
        return {};
    }
    writer.finish();
    auto out = std::move(writer.data);
    out.append(compressed);
    appendLength(out, quint32(json.size()));
    appendLength(out, quint32(compressed.size()));
    return out;
}
} // namespace

bool readProjectFile(const QString &path, QJsonObject &project, QString *error, QByteArray *digest) {
    if (error)
        error->clear();
    QFile in(path);
    if (!in.open(QIODevice::ReadOnly))
        return fail(error, "无法读取工程，请检查路径与访问权限。\n" + path);
    const auto length = in.size();
    if (length < 1 || length > fileLimit)
        return fail(error, "工程文件为空或超过 512 MiB");
    const auto file = in.read(length);
    if (file.size() != length || !in.atEnd())
        return fail(error, "未能完整读取工程文件");
    const bool binary = file.startsWith(magic) || file.startsWith(legacyMagic);
    QByteArray json = file;
    Media media;
    QCryptographicHash hash(QCryptographicHash::Sha256);
    if (binary) {
        if (length < magic.size() + footerSize)
            return fail(error, "工程文件不完整");
        const QByteArrayView view(file);
        hash.addData(view.first(length - checksumSize));
        if (hash.resultView() != view.last(checksumSize))
            return fail(error, "工程校验失败，文件已损坏或不完整");
        if (digest)
            hash.addData(view.last(checksumSize));
        const auto *footer = view.data() + length - footerSize;
        const auto raw = qFromLittleEndian<quint32>(footer);
        const auto packed = qFromLittleEndian<quint32>(footer + 4);
        const auto body = view.sliced(magic.size(), length - magic.size() - footerSize);
        if (packed > body.size() || raw > jsonLimit)
            return fail(error, "工程描述长度无效");
        json = expandBytes(body.last(packed), raw);
        if (json.isEmpty())
            return fail(error, "无法解压工程描述");
        media.records = body.first(body.size() - packed);
        media.legacy = file.startsWith(legacyMagic);
    } else {
        media.assetDir = path + ".assets";
        if (file.startsWith("LVGS"))
            return fail(error, "不支持此工程文件版本");
        if (digest)
            hash.addData(file);
    }
    QJsonParseError parse;
    const auto doc = QJsonDocument::fromJson(json, &parse);
    if (!doc.isObject())
        return fail(error, QString("工程内容格式有误，请检查第 %1 个字节附近。").arg(parse.offset + 1));
    QJsonValue root = doc.object();
    if (!media.visit(root) || !media.records.isEmpty())
        return fail(error, media.issue.isEmpty() ? QString("工程媒体数据损坏或引用无效") : media.issue);
    if (digest)
        *digest = hash.result();
    project = root.toObject();
    return true;
}

namespace {
// The folder belongs to one JSON file and holds only content-addressed
// images. After a successful commit, remove those its new revision no
// longer references. Never follow a link or touch a file with another name.
void removeUnusedAssets(const QString &folder, const QSet<QString> &used) {
    const QFileInfo parent(folder);
    if (parent.isSymLink() || parent.isJunction() || !parent.isDir())
        return;
    const QDir dir(folder);
    for (const auto &name : dir.entryList({"*.rgba"}, QDir::Files | QDir::Hidden | QDir::NoSymLinks)) {
        const auto key = name.chopped(5);
        bool owned = key.size() == 64 && name.endsWith(".rgba");
        for (const auto c : key)
            owned = owned && ((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'));
        if (owned && !used.contains(key) && !QFile::remove(dir.filePath(name)))
            qWarning("无法移除不再使用的图片资源。");
    }
}
} // namespace

bool writeProjectFile(const QString &path, const QJsonObject &project, QString *error, QByteArray *digest) {
    if (error)
        error->clear();
    const bool binary = !path.endsWith(".json", Qt::CaseInsensitive);
    QByteArray bytes;
    QSet<QString> assets;
    if (binary)
        bytes = pack(project, error);
    else {
        QJsonValue root = project;
        Media media;
        media.assetDir = path + ".assets";
        media.savingJson = true;
        if (!media.visit(root))
            return fail(error, media.issue.isEmpty() ? QString("无法保存图片资源") : media.issue);
        bytes = QJsonDocument(root.toObject()).toJson();
        assets = media.written;
    }
    if (bytes.isEmpty())
        return false;
    if (bytes.size() > fileLimit - (binary ? checksumSize : 0))
        return fail(error, "工程文件超过 512 MiB");
    QCryptographicHash hash(QCryptographicHash::Sha256);
    hash.addData(bytes);
    if (binary) {
        const auto checksum = hash.result();
        bytes.append(checksum);
        if (digest)
            hash.addData(checksum);
    }
    QSaveFile out(path);
    if (!out.open(QIODevice::WriteOnly) || out.write(bytes) != bytes.size() || !out.commit())
        return fail(error, "无法写入工程，请检查磁盘空间、文件占用和写入权限。\n" + path);
    if (!binary)
        removeUnusedAssets(path + ".assets", assets);
    if (digest)
        *digest = hash.result();
    return true;
}
} // namespace studio

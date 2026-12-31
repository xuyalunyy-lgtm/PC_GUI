#include "image_export.h"
#include "c_literals.h"
#include "image_storage.h"
#include <QCryptographicHash>
#include <QtEndian>

namespace studio::generation {
Images::Reference Images::add(const QJsonObject &widget) {
    const auto packed = firmware::packImage(widget, format);
    const int frames = 1 + int(widget["frames"].toArray().size());
    if (read || !widget["videoId"].toString().isEmpty())
        largestBlock = qMax(largestBlock, qint64(packed.bytes.size() / frames));
    return {intern(packed.bytes, frames), packed.opaque};
}

void Images::describe(const Analysis &plan, MediaInfo &media) const {
    media.assetFile = read && !data.isEmpty() ? layout().size : 0;
    media.compressed = media.assetFile > 0 && compressed;
    media.margin = margin;
    media.largestBlock = largestBlock + margin;
    media.readAhead = media.assetFile > 0 && plan.sequences && plan.settings.imageAccess == "readahead";
    media.inPlace = media.assetFile > 0 && plan.settings.imageSwap == "inplace";
}

// The expression a page stores in widget_t.data.
QByteArray Images::intern(const QByteArray &packed, int frames) {
    const bool animation = frames > 1;
    const auto key = qMakePair(packed, compressed ? frames : 0);
    if (packed.isEmpty())
        return {};
    const auto existing = index.constFind(key);
    if (existing != index.cend())
        return reference(data.at(existing.value()).symbol);
    const auto digest = QCryptographicHash::hash(packed, QCryptographicHash::Sha256).toHex();
    const QByteArray base = (animation ? "studio_seq_" : "studio_img_") + digest.left(16);
    QByteArray symbol = base;
    for (int i = 2; symbols.contains(symbol); ++i)
        symbol = base + "_" + QByteArray::number(i);
    symbols.insert(symbol);
    index.insert(key, data.size());
    if (compressed) {
        auto stored = firmware::storeFrames(packed, frames);
        if (stored.bytes.isEmpty())
            return {};
        margin = qMax(margin, stored.margin);
        data.append({symbol, stored.bytes, animation, stored.offsets});
    } else {
        data.append({symbol, packed, animation, {}});
    }
    return reference(symbol);
}

// Both builds use identical packed pixels. The interactive simulator alone
// uses a private object section to skip textual conversion of large arrays.
bool Images::write(Files &files, QFile *simulator, QString *error) const {
    if (data.isEmpty())
        return true;
    QByteArray header = "#ifndef STUDIO_ASSETS_H\n#define STUDIO_ASSETS_H\n#include <stdint.h>\n\n";
    if (simulator && !simulator->open(QIODevice::WriteOnly | QIODevice::NewOnly))
        return fail(error, simulator->errorString());
    if (read) {
        const auto plan = layout();
        if (plan.size > maxFileBytes)
            return fail(error, QStringLiteral("图片资源文件超过 2 GiB，无法导出。"));
        QByteArray file = fileHeader(plan.size);
        QByteArray offsets = "#include \"assets/studio_assets.h\"\n\n";
        header += "/* The pixels are in assets/studio_assets.bin. Store that file where\n"
                  "   studio_port_t.read_asset reads it. */\n"
                  "#define STUDIO_ASSET_BYTES " +
                  QByteArray::number(plan.size) +
                  "u\n/* The first 16 bytes of the file. studio_start compares them. */\n"
                  "#define STUDIO_ASSET_HEADER {";
        for (int i = 0; i < file.size(); ++i)
            header += (i ? ", " : "") + QByteArray::number(uchar(file.at(i)));
        header += "}\n\n/* Offset of each image in the file. */\n";
        if (compressed)
            header += "#define STUDIO_ASSET_MARGIN " + QByteArray::number(margin) + "u\n";
        // The simulator links the same file into its own image, so the
        // code that runs on the board runs there too.
        auto put = [&](const QByteArray &bytes) {
            if (simulator)
                return simulator->write(bytes) == bytes.size();
            file += bytes;
            return true;
        };
        qint64 written = file.size();
        if (simulator && !put(file))
            return fail(error, simulator->errorString());
        if (!simulator)
            file.reserve(plan.size);
        for (qsizetype i = 0; i < data.size(); ++i) {
            const auto &asset = data.at(i);
            const auto offset = plan.offsets.at(i);
            if (compressed) {
                header += "extern const uint32_t " + asset.symbol + "[];\n";
                offsets += "const uint32_t " + asset.symbol + "[] = {";
                for (const auto at : asset.offsets)
                    offsets += QByteArray::number(offset + at) + "u, ";
                offsets += "};\n";
            } else {
                header += "extern const uint32_t " + asset.symbol + ";\n";
                offsets += "const uint32_t " + asset.symbol + " = " + QByteArray::number(offset) + "u;\n";
            }
            if (!put(QByteArray(offset - written, '\0')) || !put(asset.bytes))
                return fail(error, simulator->errorString());
            written = offset + asset.bytes.size();
        }
        if (!simulator)
            files.insert("firmware/assets/studio_assets.bin", file);
        files.insert("firmware/assets/studio_assets.c", offsets);
    } else if (simulator) {
        header += "extern const uint8_t studio_sim_pixels[];\n";
    }
    for (const auto &asset : data) {
        const auto &bytes = asset.bytes;
        if (read)
            break; // already in the file
        if (simulator) {
            const qint64 pad = (4 - simulator->pos() % 4) % 4;
            if (pad && simulator->write("\0\0\0", pad) != pad)
                return fail(error, simulator->errorString());
            header += "#define " + asset.symbol + " (studio_sim_pixels + " +
                      QByteArray::number(simulator->pos()) + ")\n";
            if (simulator->write(bytes) != bytes.size())
                return fail(error, simulator->errorString());
        } else {
            const QString folder = asset.animation ? "animations/" : "images/";
            header += "extern const " + imageElement(bytes.size()) + " " + asset.symbol + "[];\n";
            files.insert("firmware/assets/" + folder + QString::fromLatin1(asset.symbol) + ".c",
                         imageSource(asset.symbol, bytes));
        }
    }
    if (simulator) {
        const auto length = QByteArray::number(simulator->pos());
        if (!simulator->flush())
            return fail(error, simulator->errorString());
        simulator->close();
        files.insert("firmware/assets/studio_pixels.c",
                     "#include \"studio_assets.h\"\n"
                     "__asm__(\".section .rdata,\\\"dr\\\"\\n\"\n"
                     "        \".balign 4\\n\"\n"
                     "        \".globl studio_sim_pixels\\n\"\n"
                     "        \"studio_sim_pixels:\\n\"\n"
                     "        \".incbin \\\"output/firmware/studio_pixels.bin\\\"\\n\"\n"
                     "        \".if (. - studio_sim_pixels) != " +
                         length +
                         "\\n\"\n"
                         "        \".error \\\"Invalid simulator image size\\\"\\n\"\n"
                         "        \".endif\\n\"\n"
                         "        \".text\\n\");\n");
    }
    files.insert("firmware/assets/studio_assets.h", header + "\n#endif\n");
    return true;
}

// Every image starts on a 4-byte boundary after the file header.
Images::Layout Images::layout() const {
    Layout plan;
    plan.size = headerBytes;
    for (const auto &asset : data) {
        plan.size = (plan.size + 3) & ~qint64(3);
        plan.offsets.append(plan.size);
        plan.size += asset.bytes.size();
    }
    return plan;
}

// "LVSTUDIO", the file size and four bytes of a digest of all pixels,
// both little-endian. A file of another export fails the comparison.
QByteArray Images::fileHeader(qint64 size) const {
    QCryptographicHash pixels(QCryptographicHash::Sha256);
    for (const auto &asset : data) {
        for (const auto at : asset.offsets) {
            const auto little = qToLittleEndian(at);
            pixels.addData(QByteArrayView(reinterpret_cast<const char *>(&little), sizeof little));
        }
        pixels.addData(asset.bytes);
    }
    QByteArray out(compressed ? "LVSTUD02" : "LVSTUDIO");
    out.resize(headerBytes);
    qToLittleEndian(quint32(size), out.data() + 8);
    std::memcpy(out.data() + 12, pixels.result().constData(), 4);
    return out;
}
} // namespace studio::generation

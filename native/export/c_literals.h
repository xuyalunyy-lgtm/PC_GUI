#pragma once

#include <QByteArray>
#include <cstring>

namespace studio {
constexpr qsizetype initializerSize(qsizetype count)
{
    return 5 * count + 5 * ((count + 23) / 24) + 1;
}

// One source line per 24 bytes, shared by image assets and font masks.
inline void appendByteArray(QByteArray &source, const QByteArray &bytes)
{
    constexpr char hex[] = "0123456789abcdef";
    const auto at = source.size();
    source.resize(at + initializerSize(bytes.size()));
    char *out = source.data() + at;
    for (qsizetype i = 0; i < bytes.size(); ++i) {
        if (i % 24 == 0) {
            std::memcpy(out, "\n    ", 5);
            out += 5;
        }
        const auto value = static_cast<unsigned char>(bytes.at(i));
        *out++ = '0';
        *out++ = 'x';
        *out++ = hex[value >> 4];
        *out++ = hex[value & 15];
        *out++ = ',';
    }
    *out = '\n';
}

// Long comma-separated initializers create a compiler token for every byte.
// Use fixed-size C99 character arrays instead. Each literal fits within the
// required 4095-character translation limits, including the physical line.
constexpr qsizetype imageChunk = 768;
constexpr qsizetype imageStringThreshold = 4096;
constexpr qsizetype imageSourceSize(qsizetype size)
{
    return size < imageStringThreshold ? initializerSize(size) + 64
                                       : size * 4 + (size / imageChunk + 1) * 12 + 256;
}

inline void appendImageArray(QByteArray &source, const QByteArray &name, const QByteArray &bytes)
{
    if (bytes.size() < imageStringThreshold) {
        source += "static const uint8_t " + name + "[] = {";
        appendByteArray(source, bytes);
        source += "};\n";
        return;
    }
    // Explicit lengths consume exactly the payload, excluding each literal's
    // terminating NUL. A short final row gets its own field to avoid padding.
    const qsizetype rows = bytes.size() / imageChunk, tail = bytes.size() % imageChunk;
    source += "static const struct {\n    unsigned char rows[" + QByteArray::number(rows) +
              "][" + QByteArray::number(imageChunk) + "];\n";
    if (tail) source += "    unsigned char tail[" + QByteArray::number(tail) + "];\n";
    source += "} " + name + " = {\n    {\n";
    const auto *data = reinterpret_cast<const unsigned char *>(bytes.constData());
    const auto appendLiteral = [&source, &data](qsizetype count) {
        const auto start = source.size();
        source.resize(start + 4 * count + 8);
        char *out = source.data() + start;
        std::memcpy(out, "    \"", 5);
        out += 5;
        for (qsizetype i = 0; i < count; ++i) {
            const unsigned char pixel = *data++;
            *out++ = '\\';
            *out++ = char('0' + (pixel >> 6));
            *out++ = char('0' + ((pixel >> 3) & 7));
            *out++ = char('0' + (pixel & 7));
        }
        std::memcpy(out, "\",\n", 3);
    };
    for (qsizetype row = 0; row < rows; ++row) appendLiteral(imageChunk);
    source += "    },\n";
    if (tail) appendLiteral(tail);
    source += "};\ntypedef char " + name + "_size_check[sizeof(" + name + ") == " +
              QByteArray::number(bytes.size()) + " ? 1 : -1];\n";
}
}

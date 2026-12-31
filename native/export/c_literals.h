#pragma once

#include <QByteArray>
#include <QString>
#include <cstring>

namespace studio {
inline QByteArray literal(const QByteArray &utf8) {
    // Emit UTF-8 independently of the firmware compiler's input encoding.
    // Fixed-width octal escapes cannot consume digits from the next character.
    QByteArray result("\"");
    qsizetype start = result.size();
    for (unsigned char ch : utf8) {
        if (result.size() - start >= 96) {
            result += "\"\n        \"";
            start = result.size();
        }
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

// A string literal that may stand inside a C comment.
inline QByteArray pageComment(const QString &id) {
    return literal(id.toUtf8()).replace("*/", "*\\057").replace("/*", "/\\052");
}

constexpr qsizetype initializerSize(qsizetype count) {
    return 5 * count + 5 * ((count + 23) / 24) + 1;
}

// One source line per 24 bytes, shared by image assets and font masks.
inline void appendByteArray(QByteArray &source, const QByteArray &bytes) {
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

// Packed words keep large assets cheap to tokenize. The generated firmware
// targets little-endian LVGL. Only the very last word can contain padding.
// Image and animation strides still use the exact, unpadded pixel counts.
// Words also give every image the alignment LVGL wants, in standard C99.
inline QByteArray imageElement(qsizetype) {
    return "uint64_t";
}

inline QByteArray imageSource(const QByteArray &symbol, const QByteArray &pixels) {
    QByteArray out = "#include <stdint.h>\n#include \"port/studio_storage.h\"\n\n";
    const auto bytes = pixels.size();
    // Compilers name their byte order differently. studio_start checks the
    // ones that name none.
    out += "#if (defined(__BYTE_ORDER__) && __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__) || \\\n"
           "    defined(__ARMEB__) || defined(__BIG_ENDIAN__) || (defined(__LITTLE_ENDIAN__) && !__LITTLE_ENDIAN__)\n"
           "#error \"Generated LVGL assets require a little-endian target\"\n#endif\n"
           "STUDIO_ASSET_STORAGE const uint64_t " +
           symbol + "[] = {\n";
    constexpr char hex[] = "0123456789abcdef";
    const auto words = (bytes + 7) / 8;
    const auto start = out.size();
    out.resize(start + 22 * words + 5 * ((words + 5) / 6));
    auto dest = out.data() + start;
    for (qsizetype word = 0; word < words; ++word) {
        if (word % 6 == 0) {
            std::memcpy(dest, "    ", 4);
            dest += 4;
        }
        *dest++ = '0';
        *dest++ = 'x';
        for (int i = 7; i >= 0; --i) {
            const auto index = word * 8 + i;
            const auto value = index < bytes ? static_cast<unsigned char>(pixels.at(index)) : 0;
            *dest++ = hex[value >> 4];
            *dest++ = hex[value & 15];
        }
        std::memcpy(dest, "ULL,", 4);
        dest += 4;
        if (word % 6 == 5 || word + 1 == words)
            *dest++ = '\n';
    }
    Q_ASSERT(dest == out.constData() + out.size());
    // An array of negative size when the initializer is incomplete: C99 has
    // no static assertion.
    out += "};\ntypedef char " + symbol + "_complete[sizeof(" + symbol + ") == " + QByteArray::number(words * 8) +
           " ? 1 : -1];\n";
    return out;
}
} // namespace studio

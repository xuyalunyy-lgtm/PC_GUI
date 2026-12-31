#include "font_export.h"
#include "c_literals.h"
#include "../preview/glyph.h"

#include <QFile>
#include <QFileInfo>
#include <QGuiApplication>
#include <algorithm>

namespace studio {
namespace {
QByteArray resource(const QString &name) {
    QFile file(":/studio/export/" + name);
    if (!file.open(QIODevice::ReadOnly))
        return {};
    return file.readAll().replace("\r\n", "\n");
}
} // namespace

bool emitFonts(const CharacterSets &sets, const QString &path, QMap<QString, QByteArray> &files,
               QString *error, int bits) {
    const auto fail = [error](const QString &text) {
        if (error)
            *error = text;
        return false;
    };
    const QString dir = QStringLiteral("firmware/assets/fonts/");
    QByteArray output = "#include \"core/studio_internal.h\"\n\n";
    QByteArray selector = "const lv_font_t *studio_project_font(uint16_t pixels)\n"
                          "{\n    switch (pixels) {\n";
    if (!sets.isEmpty()) {
        if (!qobject_cast<QGuiApplication *>(QCoreApplication::instance()))
            return fail(QStringLiteral("字体导出需要原生图形环境。"));
        const QString filename =
            path.isEmpty() ? QCoreApplication::applicationDirPath() + "/fonts/SourceHanSansSC-Regular.otf"
                           : path;
        QRawFont raw(filename, 16, QFont::PreferNoHinting);
        if (!raw.isValid())
            return fail(QStringLiteral("无法载入项目字体。%1").arg(filename));
        if (QFileInfo(filename).fileName() == "SourceHanSansSC-Regular.otf") {
            const auto notice = resource("font-license.txt");
            if (notice.isEmpty())
                return fail(QStringLiteral("缺少随包字体许可证。"));
            output += "/*\n" + notice + "\n*/\n";
        }
        // A 4-bit project gets callbacks of its own, so neither kind of
        // project carries the code of the other.
        const auto callbacks = resource(bits == 4 ? "runtime/glyphs4.c.in" : "runtime/glyphs.c.in");
        if (callbacks.isEmpty())
            return fail(QStringLiteral("缺少字库输出模板。"));
        const auto header = resource("runtime/glyphs.h.in");
        if (header.isEmpty())
            return fail(QStringLiteral("缺少字库声明模板。"));
        files.insert(dir + "studio_glyphs.h", header);
        output += callbacks;
        // The faces of a 4-bit project have names of their own: a font file
        // left from an export of the other kind does not link, where it
        // would be drawn from bytes in the wrong layout.
        const QByteArray symbol = bits == 4 ? "studio_face4_" : "studio_face_";
        for (auto it = sets.cbegin(); it != sets.cend(); ++it) {
            raw.setPixelSize(it.key());
            const QByteArray size = QByteArray::number(it.key());
            const int baseline = qCeil(raw.descent());
            QByteArray rows, mask;
            auto codepoints = it.value().values();
            std::sort(codepoints.begin(), codepoints.end());
            for (uint cp : codepoints) {
                Glyph g;
                if (!rasterizeGlyph(raw, cp, g))
                    return fail(QStringLiteral("字体缺少字符 U+%1（%2 px）。")
                                    .arg(cp, 4, 16, QChar('0'))
                                    .arg(it.key()));
                if (mask.size() > UINT32_MAX - g.mask.size())
                    return fail(QStringLiteral("单个字号的字库超过可寻址范围。"));
                rows += "    {" + QByteArray::number(cp) + ", " + QByteArray::number(mask.size());
                for (int metric : {g.width, g.height, g.advance, g.left, g.bottom})
                    rows += ", " + QByteArray::number(metric);
                rows += "},\n";
                mask.append(bits == 4 ? packGlyph(g.mask) : g.mask);
            }
            QByteArray face = "#include \"studio_glyphs.h\"\n\n";
            face += "STUDIO_ASSET_STORAGE static const uint8_t pixels_" + size + "[] = {";
            if (mask.isEmpty())
                mask.append(char(0)); // A font containing only spaces.
            appendByteArray(face, mask);
            face += "};\n"
                    "STUDIO_ASSET_STORAGE static const glyph_t glyphs_" +
                    size + "[] = {\n" + rows +
                    "};\n"
                    "static const glyph_set_t set_" +
                    size + " = {glyphs_" + size + ", pixels_" + size + ", " +
                    QByteArray::number(codepoints.size()) +
                    "};\n"
                    "const lv_font_t " +
                    symbol + size +
                    " = {\n"
                    "    .get_glyph_dsc = studio_describe_glyph, .get_glyph_bitmap = studio_glyph_bitmap,\n"
                    "    .line_height = " +
                    QByteArray::number(qCeil(raw.ascent()) + baseline) +
                    ", .base_line = " + QByteArray::number(baseline) + ", .dsc = &set_" + size + "\n};\n";
            files.insert(dir + "studio_font_" + QString::number(it.key()) + ".c", face);
            output += "extern const lv_font_t " + symbol + size + ";\n";
            selector += "        case " + size + ": return &" + symbol + size + ";\n";
        }
    }
    output += selector + "        default: return LV_FONT_DEFAULT;\n    }\n}\n";
    files.insert(dir + "studio_fonts.c", output);
    return true;
}
} // namespace studio

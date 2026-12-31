#include "templates.h"
#undef NDEBUG
#include <cassert>

int main() {
    using namespace studio::firmware;
    QString error;
    QByteArray text = "中文 @NAME@:@VALUE@@NAME@";
    const auto original = text;
    assert(!expand(text, {{"@NAME@", "a"}}, &error));
    assert(error.contains("@VALUE@") && text == original);
    assert(!expand(text, {{"@NAME@", "a"}, {"@VALUE@", ""}, {"@TYPO@", ""}}, &error));
    assert(error.contains("@TYPO@") && text == original);
    assert(expand(text, {{"@NAME@", "@VALUE@"}, {"@VALUE@", ""}}, &error));
    assert(text == "中文 @VALUE@:@VALUE@");
    assert(!render("missing.in", {}, text, &error) && error.contains("missing.in"));
    assert(!render("studio_ui.h.in", {}, text, &error) && error.contains("@WIDTH@"));
    assert(render("studio_lvgl.h.in", {{"@MAJOR@", "8"}}, text, &error));
    assert(text.contains("#define STUDIO_LVGL_MAJOR 8") && !text.contains("@MAJOR@"));
}

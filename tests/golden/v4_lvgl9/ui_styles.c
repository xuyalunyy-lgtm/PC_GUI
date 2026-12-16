#include "ui_styles.h"
#include "ui_project_font.h"
#if LVGL_VERSION_MAJOR == 8 || LV_VERSION_CHECK(9, 2, 0)
#define UI_STYLE_PROPERTY(id) (id)
#else
/* LVGL 9.0/9.1 store pointers to property IDs in const styles. */
#define UI_STYLE_PROPERTY(id) (&(const lv_style_prop_t){ (id) })
#endif
/* @ui-source {"dsl_path":"/pages/0/widgets/card_bg/style","entity":"style","object_id":"card_bg"} */
static const lv_style_const_prop_t ui_style_c7af636ffb07b728_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x1E, 0x29, 0x3B) } },
    { UI_STYLE_PROPERTY(LV_STYLE_BORDER_COLOR), { .color = LV_COLOR_MAKE(0x33, 0x41, 0x55) } },
    { UI_STYLE_PROPERTY(LV_STYLE_BORDER_WIDTH), { .num = 1 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_BOTTOM), { .num = 8 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_LEFT), { .num = 8 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_RIGHT), { .num = 8 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_TOP), { .num = 8 } },
    { UI_STYLE_PROPERTY(LV_STYLE_RADIUS), { .num = 8 } },
    LV_STYLE_CONST_PROPS_END
};
LV_STYLE_CONST_INIT(ui_style_c7af636ffb07b728, (void *)ui_style_c7af636ffb07b728_props);
/* @ui-source {"dsl_path":"/pages/0/widgets/parent_box/style","entity":"style","object_id":"parent_box"} */
static const lv_style_const_prop_t ui_style_1786f8f16f65ece3_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x0F, 0x17, 0x2A) } },
    { UI_STYLE_PROPERTY(LV_STYLE_BORDER_WIDTH), { .num = 0 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_BOTTOM), { .num = 0 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_LEFT), { .num = 0 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_RIGHT), { .num = 0 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_TOP), { .num = 0 } },
    LV_STYLE_CONST_PROPS_END
};
LV_STYLE_CONST_INIT(ui_style_1786f8f16f65ece3, (void *)ui_style_1786f8f16f65ece3_props);
/* @ui-source {"dsl_path":"/pages/0/widgets/title/style","entity":"style","object_id":"title"} */
static const lv_style_const_prop_t ui_style_b549add6ae057605_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_TEXT_COLOR), { .color = LV_COLOR_MAKE(0xF8, 0xFA, 0xFC) } },
    LV_STYLE_CONST_PROPS_END
};
LV_STYLE_CONST_INIT(ui_style_b549add6ae057605, (void *)ui_style_b549add6ae057605_props);
/* @ui-source {"dsl_path":"/pages/0/widgets/power_btn/style","entity":"style","object_id":"power_btn"} */
static const lv_style_const_prop_t ui_style_fc990c74ce908c85_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x25, 0x63, 0xEB) } },
    { UI_STYLE_PROPERTY(LV_STYLE_RADIUS), { .num = 6 } },
    { UI_STYLE_PROPERTY(LV_STYLE_TEXT_COLOR), { .color = LV_COLOR_MAKE(0xFF, 0xFF, 0xFF) } },
    LV_STYLE_CONST_PROPS_END
};
LV_STYLE_CONST_INIT(ui_style_fc990c74ce908c85, (void *)ui_style_fc990c74ce908c85_props);
/* @ui-source {"dsl_path":"/pages/0/widgets/power_btn/styles/0/props","entity":"style","object_id":"power_btn"} */
static const lv_style_const_prop_t ui_style_0bb44b3e88e4995b_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x1D, 0x4E, 0xD8) } },
    { UI_STYLE_PROPERTY(LV_STYLE_RADIUS), { .num = 6 } },
    LV_STYLE_CONST_PROPS_END
};
LV_STYLE_CONST_INIT(ui_style_0bb44b3e88e4995b, (void *)ui_style_0bb44b3e88e4995b_props);
/* @ui-source {"dsl_path":"/pages/0/widgets/power_btn/styles/1/props","entity":"style","object_id":"power_btn"} */
static const lv_style_const_prop_t ui_style_04bee14a61a232aa_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x47, 0x55, 0x69) } },
    { UI_STYLE_PROPERTY(LV_STYLE_OPA), { .num = 160 } },
    LV_STYLE_CONST_PROPS_END
};
LV_STYLE_CONST_INIT(ui_style_04bee14a61a232aa, (void *)ui_style_04bee14a61a232aa_props);
/* @ui-source {"dsl_path":"/components/0/widgets/lbl/style","entity":"style","object_id":"lbl"} */
static const lv_style_const_prop_t ui_style_d152860ec5abfb58_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_TEXT_COLOR), { .color = LV_COLOR_MAKE(0xE2, 0xE8, 0xF0) } },
    LV_STYLE_CONST_PROPS_END
};
LV_STYLE_CONST_INIT(ui_style_d152860ec5abfb58, (void *)ui_style_d152860ec5abfb58_props);
#undef UI_STYLE_PROPERTY

#if LVGL_VERSION_MAJOR == 8 || LV_VERSION_CHECK(9, 2, 0)
#define UI_STYLE_PROPERTY(id) (id)
#else
/* LVGL 9.0/9.1 store pointers to property IDs in const styles. */
#define UI_STYLE_PROPERTY(id) (&(const lv_style_prop_t){ (id) })
#endif
static const lv_style_const_prop_t ui_style_center_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_ALIGN), { .num = LV_ALIGN_CENTER } },
    LV_STYLE_CONST_PROPS_END
};
LV_STYLE_CONST_INIT(ui_style_center, (void *)ui_style_center_props);
#undef UI_STYLE_PROPERTY

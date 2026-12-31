#undef NDEBUG
#include <assert.h>
#define main simulator_main
#include "hosts/simulator_main.c"
#undef main

static const char *first_text(lv_obj_t *list) {
    lv_obj_t *strip = lv_obj_get_child(lv_obj_get_child(list, 0), 0);
    return lv_label_get_text(lv_obj_get_child(lv_obj_get_child(strip, 0), 0));
}

int main(void) {
    assert(start());
    lv_obj_t *list = lv_obj_get_child(lv_obj_get_child(active_screen(), 0), 0);
    assert(!strcmp(first_text(list), "One"));
    const int64_t count[] = {STUDIO_DATA_SONGS, 900};
    assert(execute("data", count, 2));
    lv_obj_update_layout(list);
    assert(!strcmp(first_text(list), "第 1 行"));
    const int64_t wheel[] = {40, 30, -108};
    assert(execute("wheel", wheel, 3));
    lv_obj_update_layout(list);
    assert(lv_obj_get_scroll_y(list) == 108);
    assert(!strcmp(first_text(list), "第 4 行"));
    stop();
    return 0;
}

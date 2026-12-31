#undef NDEBUG
#include <assert.h>
#define main simulator_main
#include "hosts/simulator_main.c"
#undef main

/* Use the same pointer device and command handler as the desktop simulator.
   Disabling mid-press must cancel the click on both LVGL versions. */
int main(void) {
    assert(start());
    lv_obj_t *button = lv_obj_get_child(lv_obj_get_child(active_screen(), 0), 0);
    const int64_t down[] = {40, 12, 1}, up[] = {40, 12, 0};
    const int64_t disable[] = {STUDIO_DATA_DOOR, 0}, enable[] = {STUDIO_DATA_DOOR, 1};
    lv_obj_update_layout(button);
    assert(execute("pointer", down, 3));
    assert(lv_obj_has_state(button, LV_STATE_PRESSED));
    assert(execute("data", disable, 2));
    assert(execute("pointer", up, 3));
    assert(studio_stack_size() == 1 && !lv_obj_has_state(button, LV_STATE_PRESSED));
    assert(execute("pointer", down, 3) && execute("pointer", up, 3));
    assert(studio_stack_size() == 1);
    assert(execute("data", enable, 2));
    assert(execute("pointer", down, 3) && execute("pointer", up, 3));
    assert(studio_stack_size() == 2);
    stop();
    return 0;
}

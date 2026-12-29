/* Run page destruction with actual input groups and a keyboard created before
 * the fields. LVGL can move focus to another sibling while deleting a group. */
#include "ui_generated.h"
#include <stdio.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "%d: %s\n", __LINE__, #x); return 1; } } while (0)

#if LVGL_VERSION_MAJOR == 9
/* Only generated code is redirected; LVGL itself keeps the ordinary allocator. */
static bool fail_allocation;
void *test_page_malloc(size_t size) { return fail_allocation ? NULL : lv_malloc(size); }
#endif

#if TEST_API == 2
#define FIELD(id) (ui_router_page_home(router)->id)
#else
#define FIELD(id) (ui_router_page_home(router)->widgets.id)
#endif

#if LVGL_VERSION_MAJOR == 8
static void flush(lv_disp_drv_t *d, const lv_area_t *a, lv_color_t *p)
{ (void)a; (void)p; lv_disp_flush_ready(d); }
#else
static void flush(lv_display_t *d, const lv_area_t *a, uint8_t *p)
{ (void)a; (void)p; lv_display_flush_ready(d); }
#endif

int main(void)
{
    lv_init();
    static lv_color_t pixels[320 * 240];
#if LVGL_VERSION_MAJOR == 8
    lv_disp_draw_buf_t buf;
    lv_disp_drv_t drv;
    lv_disp_draw_buf_init(&buf, pixels, NULL, 320 * 240);
    lv_disp_drv_init(&drv);
    drv.hor_res = 320; drv.ver_res = 240; drv.draw_buf = &buf; drv.flush_cb = flush;
    lv_disp_t *display = lv_disp_drv_register(&drv);
    lv_obj_t *screen = lv_scr_act();
#else
    lv_display_t *display = lv_display_create(320, 240);
    lv_display_set_buffers(display, pixels, NULL, sizeof pixels, LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    lv_obj_t *screen = lv_screen_active();
#endif
    CHECK(display && screen);
#if TEST_API == 2
    ui_router_t *router = ui_router_create(screen, NULL, NULL);
    CHECK(router);
#else
    ui_project_t project = {0};
    CHECK(ui_project_init(&project, screen, NULL, NULL));
    ui_router_t *router = &project.router;
    /* Preexisting callers may pass an uninitialized stack snapshot. */
    ui_page_home_runtime_state_t local;
    memset(&local, 0xa5, sizeof local);
    CHECK(!ui_page_home_capture_runtime_state(NULL, &local));
    CHECK(!local.captured && !local.text_overflow);
    ui_page_home_restore_runtime_state(ui_router_page_home(router), &local);
    ui_page_home_release_runtime_state(&local);
    memset(&local, 0xa5, sizeof local);
    CHECK(ui_page_home_capture_runtime_state(ui_router_page_home(router), &local));
    CHECK(local.captured && !local.text_overflow);
#endif
    lv_group_t *group = lv_group_create();
    const char *caption = lv_label_get_text(FIELD(caption));
    CHECK(strlen(caption) > 255);
    char original[1024];
    CHECK(strlen(caption) < sizeof original);
    strcpy(original, caption);
    for (int pass = 0; pass < 12; ++pass) {
        const char *value = pass % 2 ? "ok" : original;
        lv_textarea_set_text(FIELD(field), value);
        lv_textarea_set_text(FIELD(second), original + 6);
        /* The keyboard stays before both inputs until focus reaches a field. */
        lv_group_add_obj(group, FIELD(card));
        lv_group_add_obj(group, FIELD(field));
        lv_group_add_obj(group, FIELD(second));
        CHECK(lv_group_get_focused(group) == FIELD(card));
        if (pass % 3) lv_group_focus_obj(FIELD(field));
        lv_obj_move_to_index(FIELD(keys), 0);
#if TEST_API > 2
        memset(&local, 0xa5, sizeof local);
        CHECK(!ui_page_home_capture_runtime_state(ui_router_page_home(router), &local));
        CHECK(!local.captured && !local.text_overflow);
        ui_page_home_restore_runtime_state(ui_router_page_home(router), &local);
        ui_page_home_release_runtime_state(&local);
        ui_page_home_runtime_state_t owned = {0};
        CHECK(ui_page_home_capture_owned_runtime_state(ui_router_page_home(router), &owned));
        char *backing = owned.text_overflow;
        CHECK(owned.captured && backing);
        fail_allocation = true;
        CHECK(!ui_page_home_capture_owned_runtime_state(ui_router_page_home(router), &owned));
        fail_allocation = false;
        CHECK(owned.captured && owned.text_overflow == backing);
        ui_page_home_release_runtime_state(&owned);
        ui_page_home_release_runtime_state(&owned);
#endif
#if LVGL_VERSION_MAJOR == 9
        if (pass == 0) {
            fail_allocation = true;
            CHECK(!ui_router_navigate(router, UI_PAGE_ID_OTHER));
            fail_allocation = false;
            CHECK(ui_router_page_home(router) && !strcmp(lv_textarea_get_text(FIELD(field)), original));
            CHECK(!ui_router_back(router));
        }
#endif
        CHECK(ui_router_navigate(router, UI_PAGE_ID_OTHER));
        CHECK(lv_group_get_focused(group) == NULL);
        CHECK(ui_router_back(router));
        CHECK(!strcmp(lv_label_get_text(FIELD(caption)), original));
        CHECK(!strcmp(lv_textarea_get_text(FIELD(field)), value));
        CHECK(!strcmp(lv_textarea_get_text(FIELD(second)), original + 6));
    }
    lv_group_add_obj(group, FIELD(card));
    lv_group_add_obj(group, FIELD(field));
#if TEST_API == 2
    ui_router_destroy(router);
#else
    ui_project_deinit(&project);
#endif
    CHECK(!lv_group_get_focused(group));
#if LVGL_VERSION_MAJOR == 8
    lv_group_del(group);
    lv_disp_remove(display);
    if (drv.draw_ctx) lv_mem_free(drv.draw_ctx);
#else
    lv_group_delete(group);
    lv_display_delete(display);
    lv_deinit();
#endif
    return 0;
}

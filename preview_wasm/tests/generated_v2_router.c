#include "ui_generated.h"

#undef NDEBUG
#include <assert.h>
#include <stdlib.h>
#include <string.h>

static bool fail_next_allocation;
static unsigned object_creates_until_failure;
static unsigned entry_changes;
static bool check_history_in_callback;

void *__real_lv_malloc(size_t size);
void *__wrap_lv_malloc(size_t size)
{
    if (fail_next_allocation) {
        fail_next_allocation = false;
        return NULL;
    }
    return __real_lv_malloc(size);
}

lv_obj_t *__real_lv_obj_create(lv_obj_t *parent);
lv_obj_t *__wrap_lv_obj_create(lv_obj_t *parent)
{
    if (object_creates_until_failure && --object_creates_until_failure == 0u) return NULL;
    return __real_lv_obj_create(parent);
}

static void entry_changed(ui_page_home_t *page, lv_event_t *event, void *user_data)
{
    if (check_history_in_callback) {
        check_history_in_callback = false;
        assert(!ui_router_back(page->router));
    }
    (void)event;
    (void)user_data;
    ++entry_changes;
}

static void check_batch(ui_router_t *router, ui_page_home_t *home)
{
    char sent[] = "device message";
    assert(ui_control_home_entry_set_text(router, sent) == UI_CONTROL_OK);
    sent[0] = 'X';
    assert(!strcmp(lv_textarea_get_text(home->entry), "device message"));
    lv_textarea_set_text(home->entry, "locally edited");
    unsigned before = entry_changes;
    assert(ui_controls_begin_update(router) == UI_CONTROL_QUEUED);
    assert(ui_controls_begin_update(router) == UI_CONTROL_QUEUED);
    assert(ui_control_home_level_set_value(router, 30) == UI_CONTROL_QUEUED);
    assert(ui_control_home_level_set_value(router, 47) == UI_CONTROL_QUEUED);
    assert(ui_control_details_caption_set_text(router, "deferred") == UI_CONTROL_QUEUED);
    assert(ui_controls_end_update(router) == UI_CONTROL_QUEUED);
    assert(lv_slider_get_value(home->level) == 25);
    assert(ui_controls_end_update(router) == UI_CONTROL_DEFERRED);
    assert(lv_slider_get_value(home->level) == 47);
    assert(!strcmp(lv_textarea_get_text(home->entry), "locally edited"));
    assert(entry_changes == before);

    assert(ui_router_navigate(router, UI_PAGE_ID_DETAILS));
    assert(!strcmp(lv_label_get_text(ui_router_page_details(router)->caption), "deferred"));
    check_history_in_callback = true;
    assert(ui_router_back(router));
    assert(!check_history_in_callback);
    assert(!strcmp(lv_textarea_get_text(ui_router_page_home(router)->entry), "device message"));

    before = entry_changes;
    assert(ui_controls_begin_update(router) == UI_CONTROL_QUEUED);
    assert(ui_control_home_entry_set_text(router, "first") == UI_CONTROL_QUEUED);
    assert(ui_control_home_entry_set_text(router, "last") == UI_CONTROL_QUEUED);
    assert(entry_changes == before);
    assert(ui_controls_end_update(router) == UI_CONTROL_OK);
    assert(entry_changes == before + 1u);
    assert(!strcmp(lv_textarea_get_text(ui_router_page_home(router)->entry), "last"));
}

static void check_navigation(ui_router_t *router)
{
    ui_page_home_t *home = ui_router_page_home(router);
    lv_obj_add_state(home->enabled, LV_STATE_CHECKED);
    lv_obj_add_flag(home->caption, LV_OBJ_FLAG_HIDDEN);
    lv_label_set_text(home->caption, "retained label");
    lv_label_set_text(home->go_label, "");
    lv_slider_set_value(home->level, 67, LV_ANIM_OFF);
    lv_obj_send_event(home->go, LV_EVENT_CLICKED, NULL);
    assert(ui_router_current_page(router) == UI_PAGE_ID_DETAILS);
    assert(ui_router_page_home(router) == NULL);
    lv_obj_t *details = ui_router_current_root(router);
    assert(!ui_router_navigate(router, (ui_page_id_t)-1));
    assert(ui_router_current_root(router) == details);

    fail_next_allocation = true;
    assert(!ui_router_back(router));
    assert(!fail_next_allocation && ui_router_current_root(router) == details);
    lv_obj_t *parent = lv_obj_get_parent(details);
    uint32_t children = lv_obj_get_child_count(parent);
    /* Home creates the page root, then the panel frame, then the panel content. */
    for (unsigned fail_on = 1; fail_on <= 3; ++fail_on) {
        object_creates_until_failure = fail_on;
        assert(!ui_router_back(router));
        assert(object_creates_until_failure == 0u);
        assert(ui_router_current_page(router) == UI_PAGE_ID_DETAILS && ui_router_current_root(router));
        assert(lv_obj_get_child_count(parent) == children);
    }
    assert(ui_router_back(router));
    home = ui_router_page_home(router);
    assert(home && lv_obj_has_state(home->enabled, LV_STATE_CHECKED));
    assert(lv_obj_has_flag(home->caption, LV_OBJ_FLAG_HIDDEN));
    assert(!strcmp(lv_label_get_text(home->caption), "retained label"));
    assert(!strcmp(lv_label_get_text(home->go_label), ""));
    assert(lv_slider_get_value(home->level) == 67);
    assert(!ui_router_back(router));
    assert(ui_router_replace(router, UI_PAGE_ID_EMPTY));
    assert(ui_router_replace(router, UI_PAGE_ID_HOME));
    assert(lv_slider_get_value(ui_router_page_home(router)->level) == 67);
}

static void check_snapshot_growth(ui_router_t *router)
{
    ui_page_home_t *home = ui_router_page_home(router);
    char text[272];
    text[0] = 'X';
    for (size_t i = 1; i < sizeof(text) - 1; i += 3) memcpy(text + i, "\xe6\xb5\x8b", 3);
    text[sizeof(text) - 1] = '\0';
    lv_textarea_set_text(home->entry, text);
    unsigned before = entry_changes;
    lv_obj_t *root = ui_router_current_root(router);
    fail_next_allocation = true;
    assert(!ui_router_navigate(router, UI_PAGE_ID_DETAILS));
    assert(!fail_next_allocation && ui_router_current_root(router) == root);
    assert(!strcmp(lv_textarea_get_text(home->entry), text) && entry_changes == before);
    assert(!ui_router_back(router));

    ui_page_home_runtime_state_t state = {0};
    ui_page_home_capture_runtime_state(home, &state);
    size_t kept = 1 + ((UI_PAGE_RUNTIME_TEXT_CAPACITY - 2u) / 3u) * 3u;
    assert(state.entry_text_truncated && strlen(state.entry_text) == kept);
    assert(!memcmp(state.entry_text, text, kept));
    assert(ui_router_navigate(router, UI_PAGE_ID_DETAILS));
    assert(ui_router_back(router));
    assert(!strcmp(lv_textarea_get_text(ui_router_page_home(router)->entry), state.entry_text));
    assert(entry_changes == before);
}

int main(void)
{
    lv_init();
    lv_display_t *display = lv_display_create(160, 120);
    assert(display);
    lv_obj_t *screen = lv_display_get_screen_active(display);
    lv_obj_t *second_root = lv_obj_create(screen);
    assert(second_root);
    lv_obj_t *warmup = lv_obj_create(second_root);
    assert(warmup);
    lv_obj_delete(warmup);
    lv_mem_monitor_t idle, done;
    lv_mem_monitor(&idle);

    ui_project_hooks_t hooks = {0};
    hooks.home.entry_changed = entry_changed;
    size_t size = ui_router_storage_size();
    void *storage = malloc(size);
    assert(storage);
    assert(!ui_router_init_in_place(storage, size - 1, screen, &hooks, NULL));
    ui_router_t *router = ui_router_init_in_place(storage, size, screen, &hooks, NULL);
    assert(router);
    check_navigation(router);
    check_snapshot_growth(router);

    ui_router_t *other = ui_router_create(second_root, &hooks, NULL);
    assert(other);
    check_batch(other, ui_router_page_home(other));
    assert(lv_slider_get_value(ui_router_page_home(router)->level) == 67);
    ui_router_destroy(other);
    ui_router_deinit(router);
    free(storage);
    assert(lv_obj_get_child_count(screen) == 1 && lv_obj_get_child_count(second_root) == 0);
    lv_mem_monitor(&done);
    /* TLSF block splitting can change free bytes without leaving any live allocations. */
    assert(done.used_cnt == idle.used_cnt && lv_mem_test() == LV_RESULT_OK);
    lv_display_delete(display);
    lv_deinit();
    return 0;
}

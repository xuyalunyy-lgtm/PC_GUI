#include "ui_generated.h"

#undef NDEBUG
#include <assert.h>
#include <stdbool.h>

/* Every page and overlay root comes from lv_obj_create, so failing it fails a page build. */
enum { CREATE_WORKS, CREATE_FAILS_ONCE, CREATE_FAILS };
static int create_mode;

lv_obj_t *__real_lv_obj_create(lv_obj_t *parent);
lv_obj_t *__wrap_lv_obj_create(lv_obj_t *parent)
{
    if (create_mode == CREATE_FAILS) return NULL;
    if (create_mode == CREATE_FAILS_ONCE) {
        create_mode = CREATE_WORKS;
        return NULL;
    }
    return __real_lv_obj_create(parent);
}

static lv_obj_t *screen;
static ui_project_hooks_t hooks;
static ui_project_t project;
static unsigned lifecycle_calls;
static bool (*back_on_middle_show)(void);
static int history_on_middle_show;

static bool project_back(void) { return ui_project_back(&project); }
static bool router_back(void) { return ui_router_back(&project.router); }

/* Like many apps, HOME can own a focus group: created with the page, given to the keypad when shown, deleted
   with the page. */
static bool home_uses_group;
static lv_indev_t *keypad;
static lv_group_t *home_group;

static void read_keypad(lv_indev_t *indev, lv_indev_data_t *data)
{
    (void)indev;
    data->state = LV_INDEV_STATE_RELEASED;
}

static void home_lifecycle(ui_page_home_t *page, ui_page_lifecycle_t phase, void *user_data)
{
    (void)user_data;
    ++lifecycle_calls;
    if (!home_uses_group) return;
    if (phase == UI_PAGE_LIFECYCLE_CREATE) {
        home_group = lv_group_create();
        lv_group_add_obj(home_group, page->widgets.go);
    } else if (phase == UI_PAGE_LIFECYCLE_SHOW) {
        lv_indev_set_group(keypad, home_group);
    } else if (phase == UI_PAGE_LIFECYCLE_DESTROY) {
        lv_group_delete(home_group);
    }
}

static void middle_lifecycle(ui_page_middle_t *page, ui_page_lifecycle_t phase, void *user_data)
{
    (void)user_data;
    ++lifecycle_calls;
    if (phase != UI_PAGE_LIFECYCLE_SHOW || !back_on_middle_show) return;
    bool (*back)(void) = back_on_middle_show;
    back_on_middle_show = NULL;
    history_on_middle_show = page->router->history_len;
    assert(back());
}

static void last_lifecycle(ui_page_last_t *page, ui_page_lifecycle_t phase, void *user_data)
{
    (void)page;
    (void)phase;
    (void)user_data;
    ++lifecycle_calls;
}

static void start(void)
{
    if (project.initialized) ui_project_deinit(&project);
    assert(ui_project_init(&project, screen, &hooks, NULL));
}

/* The router shows `page`, and its history is the first `history_len` entries of [HOME, MIDDLE]. */
static bool showing(ui_page_id_t page, int history_len)
{
    static const ui_page_id_t history[] = {UI_PAGE_ID_HOME, UI_PAGE_ID_MIDDLE};
    if (!ui_router_has_page(&project.router) || ui_project_current_page(&project) != page) return false;
    if (!ui_project_current_root(&project) || project.router.history_len != history_len) return false;
    for (int i = 0; i < history_len; ++i) {
        if (project.router.history[i] != history[i]) return false;
    }
    return true;
}

static void check_failed_back(bool (*back)(void))
{
    start();
    assert(ui_project_navigate(&project, UI_PAGE_ID_MIDDLE));
    create_mode = CREATE_FAILS_ONCE;
    assert(!back());
    assert(create_mode == CREATE_WORKS && showing(UI_PAGE_ID_MIDDLE, 1));
    assert(back() && showing(UI_PAGE_ID_HOME, 0));

    /* Every creation fails: by default the current page is gone too, but the history is kept for a later back. */
    assert(ui_project_navigate(&project, UI_PAGE_ID_MIDDLE));
    create_mode = CREATE_FAILS;
    assert(!back());
    create_mode = CREATE_WORKS;
    assert(project.router.history_len == 1 && project.router.history[0] == UI_PAGE_ID_HOME);
    assert(ui_router_has_page(&project.router) == (UI_ROUTER_KEEP_PAGE_DURING_SWITCH != 0));
    assert(back() && showing(UI_PAGE_ID_HOME, 0));
}

static void check_failed_navigation(void)
{
    start();
    assert(ui_project_navigate(&project, UI_PAGE_ID_MIDDLE));
    create_mode = CREATE_FAILS_ONCE;
    assert(!ui_project_navigate(&project, UI_PAGE_ID_LAST));
    create_mode = CREATE_FAILS_ONCE;
    assert(!ui_router_navigate(&project.router, UI_PAGE_ID_LAST));
    create_mode = CREATE_FAILS_ONCE;
    assert(!ui_project_replace(&project, UI_PAGE_ID_LAST));
    create_mode = CREATE_FAILS_ONCE;
    assert(!ui_router_replace(&project.router, UI_PAGE_ID_LAST));
    assert(showing(UI_PAGE_ID_MIDDLE, 1));

    lv_obj_t *root = ui_project_current_root(&project);
    unsigned calls = lifecycle_calls;
    assert(!ui_project_navigate(&project, (ui_page_id_t)99));
    assert(!ui_router_replace(&project.router, (ui_page_id_t)-1));
    assert(lifecycle_calls == calls && ui_project_current_root(&project) == root);
    assert(showing(UI_PAGE_ID_MIDDLE, 1));
}

static void check_back_from_show_hook(bool (*back)(void))
{
    start();
    assert(ui_project_navigate(&project, UI_PAGE_ID_MIDDLE));
    assert(ui_project_navigate(&project, UI_PAGE_ID_LAST));
    /* MIDDLE's SHOW hook goes back again while the back to MIDDLE is still running. */
    back_on_middle_show = back;
    history_on_middle_show = -1;
    assert(back());
    assert(!back_on_middle_show && history_on_middle_show == 1);
    assert(showing(UI_PAGE_ID_HOME, 0));
}

static void check_modal_after_failed_change(void)
{
    start();
    assert(ui_overlay_menu_show(&project.router) && project.router.overlay_top);
    assert(!ui_project_navigate(&project, (ui_page_id_t)99) && project.router.overlay_top);
    create_mode = CREATE_FAILS_ONCE;
    assert(!ui_project_navigate(&project, UI_PAGE_ID_MIDDLE));
    /* Building first keeps the modal over the untouched page; by default the page (and its modal) went first. */
    assert((project.router.overlay_top != NULL) == (UI_ROUTER_KEEP_PAGE_DURING_SWITCH != 0));
    assert(showing(UI_PAGE_ID_HOME, 0));
    assert(ui_project_navigate(&project, UI_PAGE_ID_MIDDLE) && !project.router.overlay_top);
}

static void check_modal_returns_a_live_group(void)
{
    /* The modal takes the keypad from HOME's group and must hand it back before HOME's DESTROY hook deletes that
       group; otherwise the keypad is left pointing at freed memory. */
    home_uses_group = true;
    start();
    assert(lv_indev_get_group(keypad) == home_group);
    assert(ui_overlay_menu_show(&project.router) && lv_indev_get_group(keypad) != home_group);
    lv_group_t *deleted = home_group;
    assert(ui_project_navigate(&project, UI_PAGE_ID_LAST) && !project.router.overlay_top);
    assert(lv_indev_get_group(keypad) != deleted);
    lv_timer_handler();
    home_uses_group = false;
}

int main(void)
{
    lv_init();
    lv_display_t *display = lv_display_create(160, 120);
    assert(display);
    screen = lv_display_get_screen_active(display);
    ui_project_hooks_init(&hooks);
    hooks.home.on_lifecycle = home_lifecycle;
    hooks.middle.on_lifecycle = middle_lifecycle;
    hooks.last.on_lifecycle = last_lifecycle;

    check_failed_back(project_back);
    check_failed_back(router_back);
    check_failed_navigation();
    check_back_from_show_hook(project_back);
    check_back_from_show_hook(router_back);
    check_modal_after_failed_change();
    keypad = lv_indev_create();
    lv_indev_set_type(keypad, LV_INDEV_TYPE_KEYPAD);
    lv_indev_set_read_cb(keypad, read_keypad);
    check_modal_returns_a_live_group();

    ui_project_deinit(&project);
    assert(lv_obj_get_child_count(screen) == 0 && lv_obj_get_child_count(lv_layer_top()) == 0);
    lv_display_delete(display);
    lv_deinit();
    return 0;
}

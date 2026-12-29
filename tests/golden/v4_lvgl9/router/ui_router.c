#include "lv_conf_ui_requirements.h"
#include "ui_router.h"
#include <string.h>

static void ui_project_data_timer_cb(lv_timer_t *timer) {
    ui_project_t *project = (ui_project_t *)lv_timer_get_user_data(timer);
    if (project && project->initialized) ui_data_bindings_process_pending(&project->data_bindings, lv_tick_get());
}

static bool ui_router_capture_active(ui_router_t *router) {
    if (!router->has_page) return true;
    if (router->current == UI_PAGE_ID_MAIN) return ui_page_main_capture_owned_runtime_state(&router->slots[router->active_slot].main, &router->runtime.main);
    if (router->current == UI_PAGE_ID_DETAIL) return ui_page_detail_capture_runtime_state(&router->slots[router->active_slot].detail, &router->runtime.detail);
    return false;
}

static void ui_router_deinit_active(ui_router_t *router) {
    if (!router || !router->has_page) return;
    if (router->current == UI_PAGE_ID_MAIN) ui_page_main_deinit(&router->slots[router->active_slot].main);
    if (router->current == UI_PAGE_ID_DETAIL) ui_page_detail_deinit(&router->slots[router->active_slot].detail);
    router->has_page = false;
}

static void ui_router_restore_page(ui_router_t *router, ui_page_id_t page, uint8_t slot) {
    if (!router || slot >= UI_ROUTER_PAGE_SLOTS) return;
    switch (page) {
        case UI_PAGE_ID_MAIN:
            ui_page_main_restore_runtime_state(&router->slots[slot].main, &router->runtime.main);
            break;
        case UI_PAGE_ID_DETAIL:
            ui_page_detail_restore_runtime_state(&router->slots[slot].detail, &router->runtime.detail);
            break;
        default: break;
    }
}

static lv_obj_t *ui_router_active_root(ui_router_t *router) {
    if (!router || !router->has_page) return NULL;
    if (router->current == UI_PAGE_ID_MAIN) return ui_page_main_root(&router->slots[router->active_slot].main);
    if (router->current == UI_PAGE_ID_DETAIL) return ui_page_detail_root(&router->slots[router->active_slot].detail);
    return NULL;
}

static bool ui_router_init_page(ui_router_t *router, ui_page_id_t page, uint8_t slot) {
    if (!router || slot >= UI_ROUTER_PAGE_SLOTS) return false;
    memset(&router->slots[slot], 0, sizeof(router->slots[slot]));
    switch (page) {
        case UI_PAGE_ID_MAIN:
            return ui_page_main_init(&router->slots[slot].main, router->parent, router, router->hooks ? &router->hooks->main : NULL, router->user_data);
        case UI_PAGE_ID_DETAIL:
            return ui_page_detail_init(&router->slots[slot].detail, router->parent, router, router->hooks ? &router->hooks->detail : NULL, router->user_data);
        default: return false;
    }
}

static void ui_router_show_page(ui_router_t *router, ui_page_id_t page, uint8_t slot) {
    if (page == UI_PAGE_ID_MAIN) ui_page_main_show(&router->slots[slot].main);
    if (page == UI_PAGE_ID_DETAIL) ui_page_detail_show(&router->slots[slot].detail);
}

static void ui_router_release_active(ui_router_t *router) {
    if (!router->has_page) return;
    if (router->current == UI_PAGE_ID_MAIN) ui_page_main_hide(&router->slots[router->active_slot].main);
    if (router->current == UI_PAGE_ID_DETAIL) ui_page_detail_hide(&router->slots[router->active_slot].detail);
    ui_router_deinit_active(router);
}

static void ui_router_activate(ui_router_t *router, ui_page_id_t page, uint8_t slot) {
    router->active_slot = slot;
    router->current = page;
    router->has_page = true;
    ui_router_restore_page(router, page, slot);
    if (router->data_bindings) { ui_data_bindings_bind_active(router->data_bindings); ui_data_bindings_refresh_active(router->data_bindings); }
    ui_router_show_page(router, page, slot);
}

typedef enum { UI_ROUTE_REPLACE, UI_ROUTE_PUSH, UI_ROUTE_BACK } ui_route_action_t;

static bool ui_router_load(ui_router_t *router, ui_page_id_t page, ui_route_action_t action) {
    if (!router || (unsigned)page >= 2u) return false;
    ui_page_id_t previous = router->current;
    bool had_page = router->has_page;
    bool captured = ui_router_capture_active(router);
    if (!captured) return false;
#if UI_ROUTER_KEEP_PAGE_DURING_SWITCH
    uint8_t slot = had_page ? (uint8_t)(1u - router->active_slot) : router->active_slot;
    if (!ui_router_init_page(router, page, slot)) return false;
    ui_router_release_active(router);
#else
    uint8_t slot = 0u;
    ui_router_release_active(router);
    if (!ui_router_init_page(router, page, slot)) {
        /* Not enough memory for the next page: rebuild the previous one with its saved state. */
        if (had_page && ui_router_init_page(router, previous, slot)) ui_router_activate(router, previous, slot);
        return false;
    }
#endif
    /* Change the history once the page is built and before it is shown, so SHOW hooks and data */
    /* callbacks that navigate see it. (Navigating from CREATE/HIDE/DESTROY hooks mid-change is unsupported.) */
    if (action == UI_ROUTE_BACK) router->history_len--;
    else if (action == UI_ROUTE_PUSH && had_page) {
        if (router->history_len == UI_ROUTER_HISTORY_CAPACITY) { memmove(router->history, router->history + 1, (UI_ROUTER_HISTORY_CAPACITY - 1) * sizeof(router->history[0])); router->history_len--; }
        router->history[router->history_len++] = previous;
    }
    ui_router_activate(router, page, slot);
    return true;
}

UI_API void ui_project_hooks_init(ui_project_hooks_t *hooks) {
    if (!hooks) return;
    memset(hooks, 0, sizeof(*hooks));
    ui_user_hooks_configure(hooks);
}

UI_API bool ui_project_init_with_data(ui_project_t *project, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data, const ui_data_port_t *data_port) {
    if (!project || !parent) return false;
    if (project->initialized) return false;
    memset(project, 0, sizeof(*project));
    if (hooks) {
        project->hooks = hooks;
    }
    else {
        ui_project_hooks_init(&project->hooks_storage);
        project->hooks = &project->hooks_storage;
    }
    project->router.parent = parent;
    project->router.hooks = project->hooks;
    project->router.user_data = user_data;
    project->router.active_slot = 0;
    project->router.data_bindings = &project->data_bindings;
    ui_data_bindings_init(&project->data_bindings, &project->router, data_port);
    project->data_timer = lv_timer_create(ui_project_data_timer_cb, UI_DATA_POLL_PERIOD_MS, project);
    if (!project->data_timer || !ui_router_load(&project->router, UI_PAGE_ID_MAIN, UI_ROUTE_REPLACE)) {
        if (project->data_timer) lv_timer_delete(project->data_timer);
        ui_data_bindings_deinit(&project->data_bindings);
        memset(project, 0, sizeof(*project));
        return false;
    }
    project->initialized = true;
    return true;
}

UI_API bool ui_project_init(ui_project_t *project, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data) {
    return ui_project_init_with_data(project, parent, hooks, user_data, NULL);
}

UI_API void ui_project_deinit(ui_project_t *project) {
    if (!project || !project->initialized) return;
    if (project->data_timer) { lv_timer_delete(project->data_timer); project->data_timer = NULL; }
    ui_router_deinit_active(&project->router);
    ui_page_main_release_runtime_state(&project->router.runtime.main);
    ui_data_bindings_deinit(&project->data_bindings);
    memset(project, 0, sizeof(*project));
}

UI_API void ui_project_set_data_port(ui_project_t *project, const ui_data_port_t *data_port) {
    if (!project || !project->initialized) return;
    ui_data_bindings_set_port(&project->data_bindings, data_port);
}

UI_API void ui_project_process_data(ui_project_t *project, uint32_t now_ms) {
    if (!project || !project->initialized) return;
    ui_data_bindings_process_pending(&project->data_bindings, now_ms);
}

UI_API bool ui_project_navigate(ui_project_t *project, ui_page_id_t page) {
    if (!project || !project->initialized) return false;
    return ui_router_load(&project->router, page, UI_ROUTE_PUSH);
}

UI_API bool ui_project_replace(ui_project_t *project, ui_page_id_t page) {
    if (!project || !project->initialized) return false;
    return ui_router_load(&project->router, page, UI_ROUTE_REPLACE);
}

UI_API bool ui_project_back(ui_project_t *project) {
    if (!project || !project->initialized) return false;
    return ui_router_back(&project->router);
}

UI_API lv_obj_t *ui_project_current_root(ui_project_t *project) {
    return project ? ui_router_active_root(&project->router) : NULL;
}

UI_API ui_page_id_t ui_project_current_page(const ui_project_t *project) {
    return project ? project->router.current : UI_PAGE_ID_MAIN;
}

UI_API bool ui_router_navigate(ui_router_t *router, ui_page_id_t page) {
    return ui_router_load(router, page, UI_ROUTE_PUSH);
}

UI_API bool ui_router_replace(ui_router_t *router, ui_page_id_t page) {
    return ui_router_load(router, page, UI_ROUTE_REPLACE);
}

UI_API bool ui_router_back(ui_router_t *router) {
    if (!router || router->history_len <= 0) return false;
    ui_page_id_t page = router->history[router->history_len - 1];
    return ui_router_load(router, page, UI_ROUTE_BACK);
}

UI_API lv_obj_t *ui_router_current_root(ui_router_t *router) {
    return ui_router_active_root(router);
}

UI_API ui_page_id_t ui_router_current_page(const ui_router_t *router) {
    return router ? router->current : UI_PAGE_ID_MAIN;
}

UI_API bool ui_router_has_page(const ui_router_t *router) {
    return router && router->has_page;
}

UI_API ui_data_bindings_t *ui_router_data_bindings(ui_router_t *router) {
    return router ? router->data_bindings : NULL;
}

UI_API ui_page_main_t *ui_router_page_main(ui_router_t *router) {
    if (!router || !router->has_page || router->current != UI_PAGE_ID_MAIN) return NULL;
    return &router->slots[router->active_slot].main;
}

UI_API ui_page_detail_t *ui_router_page_detail(ui_router_t *router) {
    if (!router || !router->has_page || router->current != UI_PAGE_ID_DETAIL) return NULL;
    return &router->slots[router->active_slot].detail;
}

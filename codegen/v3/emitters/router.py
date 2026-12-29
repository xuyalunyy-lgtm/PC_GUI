#!/usr/bin/env python3
"""Caller-owned project + page-slot router emission for Generator API v3."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen import presentation
from codegen.i18n import emit_router_locale
from codegen.runtime_state import has_snapshot_text, runtime_state_type_name
from codegen.v3.emitters.bindings import data_options_widgets
from codegen.v3.enums import WidgetKind
from codegen.v3.ir import ProjectIR


def _emit_restore_data_options_selection(source: CWriter, project: ProjectIR) -> None:
    """Select the saved option again once data has replaced a dropdown's or roller's options.

    The page state is restored while the page still holds its design options,
    where a saved index past their end is clamped; the data options arrive after.
    """
    for page in project.pages:
        widgets = data_options_widgets(page)
        if not widgets:
            continue
        state = f"router->runtime.{page.name}"
        source.begin_block(f"if (page == UI_PAGE_ID_{page.name.upper()} && router->data_bindings && {state}.captured)")
        source.line(f"ui_page_{page.name}_t *active = &router->slots[slot].{page.name};")
        for widget in widgets:
            name = "dropdown" if widget.kind == WidgetKind.DROPDOWN else "roller"
            anim = ", LV_ANIM_OFF" if widget.kind == WidgetKind.ROLLER else ""
            obj = f"active->widgets.{widget.c_ident}"
            saved = f"(uint32_t){state}.{widget.c_ident}_value"
            source.line(f"if ({obj} && {saved} < lv_{name}_get_option_count({obj})) lv_{name}_set_selected({obj}, {saved}{anim});")
        source.end_block()


def emit_router_files(project: ProjectIR, *, embed_font=False) -> tuple[str, str]:
    """Emit ui_project_* (caller memory) and ui_router_* helpers with one page slot (two when keeping pages)."""
    header = CWriter()
    header.comment(f"Generated project/router API v{project.generator_api_version}")
    header.line("#pragma once")
    header.include_local("lvgl.h")
    header.include_local("ui_common.h")
    header.include_local("ui_hooks.h")
    if project.overlays:
        header.include_local("ui_overlay.h")
    if any(p.timelines for p in project.pages):
        header.include_local("ui_timeline.h")
    presentation.router_interface(header, project)
    if project.translations:
        header.include_local("ui_i18n.h")
    header.include_local("data/ui_data_bindings.h")
    header.include_sys("stdbool.h")
    header.include_sys("stddef.h")
    for page in project.pages:
        header.include_local(f"ui_page_{page.name}.h")
    header.begin_cpp_guard()
    header.line("#ifndef UI_ROUTER_HISTORY_CAPACITY")
    header.line("#define UI_ROUTER_HISTORY_CAPACITY 16")
    header.line("#endif")
    header.comment("0: a page change deletes the current page, then builds the next one, so only one page is in")
    header.comment("   memory; if the next page cannot be built, the previous one is rebuilt with its state.")
    header.comment("1: the next page is built first and the current one stays intact if that fails, at the")
    header.comment("   cost of both pages in memory during the change (the order of generator API 3 and 4 before).")
    header.line("#ifndef UI_ROUTER_KEEP_PAGE_DURING_SWITCH")
    header.line("#define UI_ROUTER_KEEP_PAGE_DURING_SWITCH 0")
    header.line("#endif")
    header.line("#if UI_ROUTER_KEEP_PAGE_DURING_SWITCH")
    header.line("#define UI_ROUTER_PAGE_SLOTS 2")
    header.line("#else")
    header.line("#define UI_ROUTER_PAGE_SLOTS 1")
    header.line("#endif")
    header.blank()
    header.line("typedef struct ui_project_t ui_project_t;")
    header.blank()
    header.begin_block("typedef enum")
    for page in project.pages:
        header.line(f"UI_PAGE_ID_{page.name.upper()},")
    header.end_block(" ui_page_id_t;")
    header.blank()
    header.begin_block("struct ui_router_t")
    presentation.router_state(header, project)
    header.line("lv_obj_t *parent;")
    header.line("const ui_project_hooks_t *hooks;")
    header.line("void *user_data;")
    header.line("ui_data_bindings_t *data_bindings;")
    header.line("ui_page_id_t current;")
    header.line("ui_page_id_t history[UI_ROUTER_HISTORY_CAPACITY];")
    header.line("int history_len;")
    header.begin_block("union")
    for page in project.pages:
        header.line(f"ui_page_{page.name}_t {page.name};")
    header.end_block(" slots[UI_ROUTER_PAGE_SLOTS];")
    # Keep one snapshot for every route. The active-page slots can be a union,
    # but runtime state must survive visits to other pages.
    header.begin_block("struct")
    for page in project.pages:
        header.line(f"{runtime_state_type_name(page)} {page.name};")
    header.end_block(" runtime;")
    header.line("uint8_t active_slot;")
    header.line("bool has_page;")
    if project.translations:
        header.line(f"ui_locale_t snapshot_locales[{len(project.pages)}];")
    header.end_block(";")
    header.blank()
    header.begin_block("struct ui_project_t")
    header.line("ui_router_t router;")
    header.line("ui_project_hooks_t hooks_storage;")
    header.line("const ui_project_hooks_t *hooks;")
    header.line("ui_data_bindings_t data_bindings;")
    header.line("lv_timer_t *data_timer;")
    header.line("bool initialized;")
    header.end_block(";")
    header.blank()
    header.line("UI_API void ui_project_hooks_init(ui_project_hooks_t *hooks);")
    header.line("UI_API bool ui_project_init(ui_project_t *project, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data);")
    header.line("UI_API bool ui_project_init_with_data(ui_project_t *project, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data, const ui_data_port_t *data_port);")
    header.line("UI_API void ui_project_deinit(ui_project_t *project);")
    header.line("UI_API void ui_project_set_data_port(ui_project_t *project, const ui_data_port_t *data_port);")
    header.line("UI_API void ui_project_process_data(ui_project_t *project, uint32_t now_ms);")
    header.line("UI_API bool ui_project_navigate(ui_project_t *project, ui_page_id_t page);")
    header.line("UI_API bool ui_project_back(ui_project_t *project);")
    header.line("UI_API bool ui_project_replace(ui_project_t *project, ui_page_id_t page);")
    header.line("UI_API lv_obj_t *ui_project_current_root(ui_project_t *project);")
    header.line("UI_API ui_page_id_t ui_project_current_page(const ui_project_t *project);")
    header.blank()
    header.line("UI_API bool ui_router_navigate(ui_router_t *router, ui_page_id_t page);")
    header.line("UI_API bool ui_router_back(ui_router_t *router);")
    header.line("UI_API bool ui_router_replace(ui_router_t *router, ui_page_id_t page);")
    header.line("UI_API lv_obj_t *ui_router_current_root(ui_router_t *router);")
    header.line("UI_API ui_page_id_t ui_router_current_page(const ui_router_t *router);")
    header.line("UI_API bool ui_router_has_page(const ui_router_t *router);")
    header.line("UI_API ui_data_bindings_t *ui_router_data_bindings(ui_router_t *router);")
    for page in project.pages:
        header.line(f"UI_API ui_page_{page.name}_t *ui_router_page_{page.name}(ui_router_t *router);")

    source = CWriter()
    source.include_local("ui_router.h")
    source.include_sys("string.h")
    presentation.router_functions(source, project, embed_font)
    source.blank()
    needs_data_timer = bool(project.data_points or project.commands)
    if needs_data_timer:
        source.begin_block("static void ui_project_data_timer_cb(lv_timer_t *timer)")
        source.line("ui_project_t *project = (ui_project_t *)lv_timer_get_user_data(timer);")
        source.line("if (project && project->initialized) ui_data_bindings_process_pending(&project->data_bindings, lv_tick_get());")
        source.end_block()
        source.blank()

    # Active page helpers
    source.begin_block("static bool ui_router_capture_active(ui_router_t *router)")
    source.line("if (!router->has_page) return true;")
    if project.translations:
        source.line("router->snapshot_locales[router->current] = ui_i18n_get_locale();")
    for page in project.pages:
        capture = "capture_owned_runtime_state" if has_snapshot_text(page) else "capture_runtime_state"
        source.line(
            f"if (router->current == UI_PAGE_ID_{page.name.upper()}) "
            f"return ui_page_{page.name}_{capture}(&router->slots[router->active_slot].{page.name}, &router->runtime.{page.name});"
        )
    source.line("return false;")
    source.end_block()
    source.blank()

    source.begin_block("static void ui_router_deinit_active(ui_router_t *router)")
    source.line("if (!router || !router->has_page) return;")
    for page in project.pages:
        source.line(
            f"if (router->current == UI_PAGE_ID_{page.name.upper()}) "
            f"ui_page_{page.name}_deinit(&router->slots[router->active_slot].{page.name});"
        )
    source.line("router->has_page = false;")
    source.end_block()
    source.blank()

    source.begin_block("static void ui_router_restore_page(ui_router_t *router, ui_page_id_t page, uint8_t slot)")
    source.line("if (!router || slot >= UI_ROUTER_PAGE_SLOTS) return;")
    source.begin_block("switch (page)")
    for page in project.pages:
        source.line(f"case UI_PAGE_ID_{page.name.upper()}:")
        source._indent += 1
        source.line(
            f"ui_page_{page.name}_restore_runtime_state(&router->slots[slot].{page.name}, &router->runtime.{page.name});"
        )
        source.line("break;")
        source._indent -= 1
    source.line("default: break;")
    source.end_block()
    source.end_block()
    source.blank()

    source.begin_block("static lv_obj_t *ui_router_active_root(ui_router_t *router)")
    source.line("if (!router || !router->has_page) return NULL;")
    for page in project.pages:
        source.line(
            f"if (router->current == UI_PAGE_ID_{page.name.upper()}) "
            f"return ui_page_{page.name}_root(&router->slots[router->active_slot].{page.name});"
        )
    source.line("return NULL;")
    source.end_block()
    source.blank()

    source.begin_block("static bool ui_router_init_page(ui_router_t *router, ui_page_id_t page, uint8_t slot)")
    source.line("if (!router || slot >= UI_ROUTER_PAGE_SLOTS) return false;")
    source.line("memset(&router->slots[slot], 0, sizeof(router->slots[slot]));")
    source.begin_block("switch (page)")
    for page in project.pages:
        source.line(f"case UI_PAGE_ID_{page.name.upper()}:")
        source._indent += 1
        source.line(
            f"return ui_page_{page.name}_init(&router->slots[slot].{page.name}, router->parent, router, "
            f"router->hooks ? &router->hooks->{page.name} : NULL, router->user_data);"
        )
        source._indent -= 1
    source.line("default: return false;")
    source.end_block()
    source.end_block()
    source.blank()

    source.begin_block("static void ui_router_show_page(ui_router_t *router, ui_page_id_t page, uint8_t slot)")
    for page in project.pages:
        source.line(
            f"if (page == UI_PAGE_ID_{page.name.upper()}) "
            f"ui_page_{page.name}_show(&router->slots[slot].{page.name});"
        )
    source.end_block()
    source.blank()

    # Hide and delete the active page, keeping its runtime state for a later visit.
    source.begin_block("static void ui_router_release_active(ui_router_t *router)")
    source.line("if (!router->has_page) return;")
    if project.overlays:
        # A modal gives input devices back the group it took from the page; do that
        # while the page's group still exists (its HIDE/DESTROY hooks may delete it).
        source.line("while (router->overlay_top) ui_overlay_hide(router->overlay_top);")
    for page in project.pages:
        source.line(
            f"if (router->current == UI_PAGE_ID_{page.name.upper()}) "
            f"ui_page_{page.name}_hide(&router->slots[router->active_slot].{page.name});"
        )
    source.line("ui_router_deinit_active(router);")
    source.end_block()
    source.blank()

    # Make a freshly built page the active one: state, locale, data, then show.
    source.begin_block("static void ui_router_activate(ui_router_t *router, ui_page_id_t page, uint8_t slot)")
    source.line("router->active_slot = slot;")
    source.line("router->current = page;")
    source.line("router->has_page = true;")
    source.line("ui_router_restore_page(router, page, slot);")
    if project.translations:
        for p in project.pages:
            source.line(f"if (page == UI_PAGE_ID_{p.name.upper()} && router->runtime.{p.name}.captured && "
                        f"router->snapshot_locales[page] != ui_i18n_get_locale()) "
                        f"ui_page_{p.name}_apply_locale(&router->slots[slot].{p.name});")
    source.line("if (router->data_bindings) { ui_data_bindings_bind_active(router->data_bindings); ui_data_bindings_refresh_active(router->data_bindings); }")
    _emit_restore_data_options_selection(source, project)
    source.line("ui_router_show_page(router, page, slot);")
    presented = source.mark()
    presentation.page_presented(source, project)
    if source.mark() > presented:
        # A SHOW hook that changed page has already presented the page it went to.
        source.insert_line(presented, f"{source._indent_prefix}if (!router->has_page || router->current != page || "
                                      "router->active_slot != slot) return;")
    source.end_block()
    source.blank()

    source.line("typedef enum { UI_ROUTE_REPLACE, UI_ROUTE_PUSH, UI_ROUTE_BACK } ui_route_action_t;")
    source.blank()
    source.begin_block("static bool ui_router_load(ui_router_t *router, ui_page_id_t page, ui_route_action_t action)")
    source.line(f"if (!router || (unsigned)page >= {len(project.pages)}u) return false;")
    source.line("ui_page_id_t previous = router->current;")
    source.line("bool had_page = router->has_page;")
    source.line("bool captured = ui_router_capture_active(router);")
    source.line("if (!captured) return false;")
    source.directive("#if UI_ROUTER_KEEP_PAGE_DURING_SWITCH")
    source.line("uint8_t slot = had_page ? (uint8_t)(1u - router->active_slot) : router->active_slot;")
    source.line("if (!ui_router_init_page(router, page, slot)) return false;")
    source.line("ui_router_release_active(router);")
    source.directive("#else")
    source.line("uint8_t slot = 0u;")
    source.line("ui_router_release_active(router);")
    source.begin_block("if (!ui_router_init_page(router, page, slot))")
    source.comment("Not enough memory for the next page: rebuild the previous one with its saved state.")
    source.line("if (had_page && ui_router_init_page(router, previous, slot)) ui_router_activate(router, previous, slot);")
    source.line("return false;")
    source.end_block()
    source.directive("#endif")
    source.comment("Change the history once the page is built and before it is shown, so SHOW hooks and data")
    source.comment("callbacks that navigate see it. (Navigating from CREATE/HIDE/DESTROY hooks mid-change is unsupported.)")
    source.line("if (action == UI_ROUTE_BACK) router->history_len--;")
    source.begin_block("else if (action == UI_ROUTE_PUSH && had_page)")
    source.line(
        "if (router->history_len == UI_ROUTER_HISTORY_CAPACITY) { "
        "memmove(router->history, router->history + 1, "
        "(UI_ROUTER_HISTORY_CAPACITY - 1) * sizeof(router->history[0])); "
        "router->history_len--; }"
    )
    source.line("router->history[router->history_len++] = previous;")
    source.end_block()
    source.line("ui_router_activate(router, page, slot);")
    source.line("return true;")
    source.end_block()
    source.blank()

    source.begin_block("UI_API void ui_project_hooks_init(ui_project_hooks_t *hooks)")
    source.line("if (!hooks) return;")
    source.line("memset(hooks, 0, sizeof(*hooks));")
    source.line("ui_user_hooks_configure(hooks);")
    source.end_block()
    source.blank()

    source.begin_block(
        "UI_API bool ui_project_init_with_data(ui_project_t *project, lv_obj_t *parent, "
        "const ui_project_hooks_t *hooks, void *user_data, const ui_data_port_t *data_port)"
    )
    source.line("if (!project || !parent) return false;")
    source.line("if (project->initialized) return false;")
    source.line("memset(project, 0, sizeof(*project));")
    source.begin_block("if (hooks)")
    source.line("project->hooks = hooks;")
    source.end_block()
    source.begin_block("else")
    source.line("ui_project_hooks_init(&project->hooks_storage);")
    source.line("project->hooks = &project->hooks_storage;")
    source.end_block()
    source.line("project->router.parent = parent;")
    source.line("project->router.hooks = project->hooks;")
    source.line("project->router.user_data = user_data;")
    source.line("project->router.active_slot = 0;")
    source.line("project->router.data_bindings = &project->data_bindings;")
    if project.palettes:
        source.line("ui_router_set_theme(&project->router, (ui_theme_t)0);")
    if project.overlays:
        source.line("if (!ui_overlays_mount(&project->router)) return false;")
    source.line("ui_data_bindings_init(&project->data_bindings, &project->router, data_port);")
    load_failed = f"!ui_router_load(&project->router, UI_PAGE_ID_{project.initial_page.upper()}, UI_ROUTE_REPLACE)"
    if needs_data_timer:
        # Reserve the timer before the first page can subscribe or invoke SHOW hooks.
        # The callback ignores an unfinished project, including during rollback.
        source.line("project->data_timer = lv_timer_create(ui_project_data_timer_cb, UI_DATA_POLL_PERIOD_MS, project);")
        load_failed = f"!project->data_timer || {load_failed}"
    source.begin_block(f"if ({load_failed})")
    if needs_data_timer:
        source.line("if (project->data_timer) lv_timer_delete(project->data_timer);")
    source.line("ui_data_bindings_deinit(&project->data_bindings);")
    if project.overlays:
        source.line("ui_overlays_dispose(&project->router);")
    source.line("memset(project, 0, sizeof(*project));")
    source.line("return false;")
    source.end_block()
    source.line("project->initialized = true;")
    source.line("return true;")
    source.end_block()
    source.blank()

    source.begin_block(
        "UI_API bool ui_project_init(ui_project_t *project, lv_obj_t *parent, "
        "const ui_project_hooks_t *hooks, void *user_data)"
    )
    source.line("return ui_project_init_with_data(project, parent, hooks, user_data, NULL);")
    source.end_block()
    source.blank()

    source.begin_block("UI_API void ui_project_deinit(ui_project_t *project)")
    source.line("if (!project || !project->initialized) return;")
    if project.overlays:
        source.line("ui_overlays_dispose(&project->router);")
    source.line("if (project->data_timer) { lv_timer_delete(project->data_timer); project->data_timer = NULL; }")
    source.line("ui_router_deinit_active(&project->router);")
    for page in project.pages:
        if has_snapshot_text(page):
            source.line(f"ui_page_{page.name}_release_runtime_state(&project->router.runtime.{page.name});")
    source.line("ui_data_bindings_deinit(&project->data_bindings);")
    source.line("memset(project, 0, sizeof(*project));")
    source.end_block()
    source.blank()

    source.begin_block("UI_API void ui_project_set_data_port(ui_project_t *project, const ui_data_port_t *data_port)")
    source.line("if (!project || !project->initialized) return;")
    source.line("ui_data_bindings_set_port(&project->data_bindings, data_port);")
    source.end_block()
    source.blank()
    source.begin_block("UI_API void ui_project_process_data(ui_project_t *project, uint32_t now_ms)")
    source.line("if (!project || !project->initialized) return;")
    source.line("ui_data_bindings_process_pending(&project->data_bindings, now_ms);")
    source.end_block()
    source.blank()

    source.begin_block("UI_API bool ui_project_navigate(ui_project_t *project, ui_page_id_t page)")
    source.line("if (!project || !project->initialized) return false;")
    source.line("return ui_router_load(&project->router, page, UI_ROUTE_PUSH);")
    source.end_block()
    source.blank()

    source.begin_block("UI_API bool ui_project_replace(ui_project_t *project, ui_page_id_t page)")
    source.line("if (!project || !project->initialized) return false;")
    source.line("return ui_router_load(&project->router, page, UI_ROUTE_REPLACE);")
    source.end_block()
    source.blank()

    source.begin_block("UI_API bool ui_project_back(ui_project_t *project)")
    source.line("if (!project || !project->initialized) return false;")
    source.line("return ui_router_back(&project->router);")
    source.end_block()
    source.blank()

    source.begin_block("UI_API lv_obj_t *ui_project_current_root(ui_project_t *project)")
    source.line("return project ? ui_router_active_root(&project->router) : NULL;")
    source.end_block()
    source.blank()

    source.begin_block("UI_API ui_page_id_t ui_project_current_page(const ui_project_t *project)")
    source.line(f"return project ? project->router.current : UI_PAGE_ID_{project.initial_page.upper()};")
    source.end_block()
    source.blank()

    source.begin_block("UI_API bool ui_router_navigate(ui_router_t *router, ui_page_id_t page)")
    source.line("return ui_router_load(router, page, UI_ROUTE_PUSH);")
    source.end_block()
    source.blank()

    source.begin_block("UI_API bool ui_router_replace(ui_router_t *router, ui_page_id_t page)")
    source.line("return ui_router_load(router, page, UI_ROUTE_REPLACE);")
    source.end_block()
    source.blank()

    source.begin_block("UI_API bool ui_router_back(ui_router_t *router)")
    source.line("if (!router || router->history_len <= 0) return false;")
    source.line("ui_page_id_t page = router->history[router->history_len - 1];")
    source.line("return ui_router_load(router, page, UI_ROUTE_BACK);")
    source.end_block()
    source.blank()

    source.begin_block("UI_API lv_obj_t *ui_router_current_root(ui_router_t *router)")
    source.line("return ui_router_active_root(router);")
    source.end_block()
    source.blank()

    source.begin_block("UI_API ui_page_id_t ui_router_current_page(const ui_router_t *router)")
    source.line(f"return router ? router->current : UI_PAGE_ID_{project.initial_page.upper()};")
    source.end_block()
    source.blank()

    source.begin_block("UI_API bool ui_router_has_page(const ui_router_t *router)")
    source.line("return router && router->has_page;")
    source.end_block()
    source.blank()

    # Page/component code must not reach into Router storage to find the
    # Binding Runtime.  Keep the pointer opaque and expose one stable
    # accessor; Router remains the owner of its slots and lifecycle.
    source.begin_block("UI_API ui_data_bindings_t *ui_router_data_bindings(ui_router_t *router)")
    source.line("return router ? router->data_bindings : NULL;")
    source.end_block()
    source.blank()

    for page in project.pages:
        source.begin_block(f"UI_API ui_page_{page.name}_t *ui_router_page_{page.name}(ui_router_t *router)")
        source.line("if (!router || !router->has_page || router->current != UI_PAGE_ID_%s) return NULL;" % page.name.upper())
        source.line(f"return &router->slots[router->active_slot].{page.name};")
        source.end_block()
        source.blank()

    emit_router_locale(header, source, project)
    header.end_cpp_guard()
    return header.text(), source.text()

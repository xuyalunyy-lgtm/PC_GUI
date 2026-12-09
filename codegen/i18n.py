"""Compile the workbench string catalogue into MCU ROM and LVGL refresh calls."""
from __future__ import annotations

import re

from codegen.c_support import c_utf8_string
from codegen.cwriter import CWriter
from domain.translations import string_catalog


def _identifier(prefix, key, used):
    stem = prefix + (re.sub(r"[^a-zA-Z0-9]+", "_", key).strip("_").upper() or "VALUE")
    token = stem
    suffix = 2
    while token in used:
        token = f"{stem}_{suffix}"
        suffix += 1
    used.add(token)
    return token


def _lines(value):
    return value.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def has_locale_binding(widget):
    """Device setters own these slots after their first successful write."""
    kind = widget.type if hasattr(widget, "type") else widget.kind.value
    if kind not in ("label", "button", "checkbox", "dropdown", "roller"):
        return False
    return any((b.prop if hasattr(b, "prop") else b.kind.value) in ("text", "options", "label")
               for b in widget.bindings)


def v2_component_locale_override(widget):
    return has_locale_binding(widget) and any(
        b.prop in ("text", "options", "label") and "/external_control/" in b.dsl_path
        for b in widget.bindings
    )


def emit_locale_binding_flags(header, scope):
    bound = [w for w in scope.widgets if has_locale_binding(w)]
    if bound:
        header.begin_block("struct")
        for w in bound:
            header.line(f"bool {w.c_ident};")
        header.end_block(" locale_overrides;")


class LocaleCatalog:
    def __init__(self, project):
        translations = project["translations"]
        sources = string_catalog(project)
        self.widgets = {}
        self.tabs = {}
        self.strings = {}
        self.columns = {}
        used = {"UI_STR_COUNT"}
        self.locales = ["UI_LOCALE_SOURCE"]
        locale_names = {"UI_LOCALE_SOURCE", "UI_LOCALE_COUNT"}
        for locale in translations:
            self.locales.append(_identifier("UI_LOCALE_", locale, locale_names))
        for key, source in sources.items():
            token = self.strings[key] = _identifier("UI_STR_", key, used)
            self.columns[token] = [source, *(row.get(key, source) for row in translations.values())]
        for collection in ("pages", "components"):
            for scope in project.get(collection, []):
                prefix = f"{collection}.{scope['name']}"
                for widget in scope["widgets"]:
                    path = f"{prefix}.{widget['id']}"
                    self.widgets[path] = widget
                    key = widget.get("text_key") or path + ".text"
                    if widget["type"] == "tabview" and key in self.strings:
                        titles = [_lines(value) for value in self.columns[self.strings[key]]]
                        self.tabs[path] = []
                        for i, title in enumerate(titles[0]):
                            token = _identifier("UI_STR_", f"{key}_tab_{i}", used)
                            self.tabs[path].append(token)
                            self.columns[token] = [names[i] if i < len(names) else title for names in titles]
        if not self.columns:
            self.columns["UI_STR_EMPTY"] = [""] * len(self.locales)

    def emit(self, delivery):
        h, c = CWriter(), CWriter()
        h.line("#pragma once")
        with h.cpp_guard():
            for tokens, count, name in ((self.locales, "UI_LOCALE_COUNT", "ui_locale_t"),
                                        (self.columns, "UI_STR_COUNT", "ui_str_id_t")):
                h.begin_block("typedef enum")
                for token in tokens:
                    h.line(token + ",")
                h.line(count)
                h.end_block(f" {name};")
            h.line("void ui_i18n_set_locale(ui_locale_t locale);")
            h.line("ui_locale_t ui_i18n_get_locale(void);")
            h.line("const char *ui_i18n_tr(ui_str_id_t id);")
        c.include_local("ui_i18n.h")
        c.line("static ui_locale_t current_locale = UI_LOCALE_SOURCE;")
        c.begin_block("static const char * const strings[UI_LOCALE_COUNT][UI_STR_COUNT] =")
        for index, locale in enumerate(self.locales):
            c.begin_block(f"[{locale}] =")
            for token, values in self.columns.items():
                c.line(f"[{token}] = {c_utf8_string(values[index])},")
            c.end_block(",")
        c.end_block(";")
        c.begin_block("void ui_i18n_set_locale(ui_locale_t locale)")
        c.line("if ((unsigned)locale < UI_LOCALE_COUNT) current_locale = locale;")
        c.end_block()
        c.begin_block("ui_locale_t ui_i18n_get_locale(void)")
        c.line("return current_locale;")
        c.end_block()
        c.begin_block("const char *ui_i18n_tr(ui_str_id_t id)")
        c.line('return (unsigned)id < UI_STR_COUNT ? strings[current_locale][id] : "";')
        c.end_block()
        delivery.write("ui_i18n.h", h.text())
        delivery.write("ui_i18n.c", c.text())

    def _apply_widget(self, c, path, obj, label, version, *, defaults=None):
        widget = self.widgets[path]
        kind = widget["type"]
        key = widget.get("text_key") or path + ".text"
        token = self.strings.get(key)
        text = f"ui_i18n_tr({token})" if token else None
        template = widget.get("text", "")
        if defaults and template.startswith("{{") and template.endswith("}}") and template[2:-2] in defaults:
            prop = template[2:-2]
            fallback = self.strings[f"{path.rsplit('.', 1)[0]}.props.{prop}"]
            text = f"(props && props->{prop}) ? props->{prop} : ui_i18n_tr({fallback})"
        if kind == "textarea":
            placeholder = self.strings.get(path + ".placeholder")
            if placeholder:
                c.line(f"lv_textarea_set_placeholder_text({obj}, ui_i18n_tr({placeholder}));")
        elif kind == "tabview":
            rename = "lv_tabview_rename_tab" if version == "8" else "lv_tabview_set_tab_text"
            for i, title in enumerate(self.tabs.get(path, ())):
                c.line(f"{rename}({obj}, {i}, ui_i18n_tr({title}));")
        elif text:
            if kind in ("button", "label") and label:
                setter = "lv_label_set_text" if "props->" in text else "lv_label_set_text_static"
                c.line(f"{setter}({label}, {text});")
            elif kind == "checkbox":
                c.line(f"lv_checkbox_set_text({obj}, {text});")
            elif kind in ("dropdown", "roller"):
                c.line("{")
                c.line(f"    uint32_t selected = lv_{kind}_get_selected({obj});")
                extra = ", LV_ROLLER_MODE_NORMAL" if kind == "roller" else ""
                anim = ", LV_ANIM_OFF" if kind == "roller" else ""
                c.line(f"    lv_{kind}_set_options({obj}, {text}{extra});")
                c.line(f"    lv_{kind}_set_selected({obj}, selected{anim});")
                c.line("}")

    def page_function(self, c, project, page):
        name = page.name
        v2 = project.generator_api_version == 2
        c.begin_block(f"void ui_page_{name}_apply_locale(ui_page_{name}_t *page)")
        c.line("if (!page || !page->initialized) return;")
        c.line("bool restoring = page->restoring_runtime_state;")
        c.line("page->restoring_runtime_state = true;")
        for w in page.widgets:
            wid = w.user_id if v2 else w.object_id
            path = f"pages.{name}.{wid}"
            widget = self.widgets[path]
            obj = f"page->{w.c_ident}" if v2 else f"page->widgets.{w.c_ident}"
            if widget["type"] == "component":
                comp = widget["component"]
                visual = {prop.key for definition in project.components if definition.name == comp
                          for prop in definition.visual_props}
                fields = []
                for prop in widget.get("props", {}):
                    token = self.strings.get(f"{path}.props.{prop}")
                    if token and prop not in visual:
                        fields.append(f".{prop} = ui_i18n_tr({token})")
                props = f"&(ui_component_{comp}_props_t){{ {', '.join(fields)} }}" if fields else "NULL"
                instance = obj if v2 else f"&page->components.{w.c_ident}"
                c.line(f"ui_component_{comp}_apply_locale({instance}, {props});")
            else:
                label = obj if widget["type"] == "label" else None
                if w.button_label_ident:
                    label = ("page->" if v2 else "page->internal.") + w.button_label_ident
                bound = has_locale_binding(w)
                if bound:
                    c.begin_block(f"if (!page->locale_overrides.{w.c_ident})")
                self._apply_widget(c, path, obj, label, project.lvgl_version)
                if bound:
                    c.end_block()
        c.line("page->restoring_runtime_state = restoring;")
        c.end_block()

    def component_function(self, h, c, component, version, *, v2_access=None):
        name = component.name
        param = "lv_obj_t *component" if v2_access else f"ui_component_{name}_t *comp"
        signature = f"void ui_component_{name}_apply_locale({param}, const ui_component_{name}_props_t *props)"
        h.line(signature + ";")
        c.begin_block(signature)
        c.line("if (!component) return;" if v2_access else "if (!comp || !comp->initialized) return;")
        c.line("(void)props;")
        for w in component.widgets:
            obj = v2_access(w) if v2_access else f"comp->widgets.{w.c_ident}"
            wid = w.user_id if v2_access else w.object_id
            path = f"components.{name}.{wid}"
            label = obj
            if self.widgets[path]["type"] == "button":
                label = f"lv_obj_get_child({obj}, 0)" if v2_access else (
                    f"comp->internal.{w.button_label_ident}" if w.button_label_ident else None)
            bound = v2_component_locale_override(w) if v2_access else has_locale_binding(w)
            if bound:
                override = (f"lv_obj_has_flag({obj}, UI_V2_COMPONENT_TEXT_OVERRIDE_FLAG)" if v2_access
                            else f"comp->locale_overrides.{w.c_ident}")
                c.begin_block(f"if (!{override})")
            self._apply_widget(c, path, obj, label, version, defaults=dict(component.props))
            if bound:
                c.end_block()
        c.end_block()


def emit_router_locale(header, source, project):
    """Both router layouts expose the same active-page accessor."""
    if not project.translations:
        return
    header.include_local("ui_i18n.h")
    signature = "void ui_router_set_locale(ui_router_t *router, ui_locale_t locale)"
    header.line(signature + ";")
    source.begin_block(signature)
    source.line("if (!router || (unsigned)locale >= UI_LOCALE_COUNT) return;")
    source.line("ui_i18n_set_locale(locale);")
    source.line("if (!router->has_page) return;")
    source.begin_block("switch (router->current)")
    for page in project.pages:
        name = page.name
        source.line(f"case UI_PAGE_ID_{name.upper()}: ui_page_{name}_apply_locale(ui_router_page_{name}(router)); break;")
    source.end_block()
    source.end_block()

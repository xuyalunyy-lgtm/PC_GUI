"""Public component props shared by the device emitters. NULL selects the default."""
from codegen.c_support import c_utf8_string
from domain.identifiers import image_symbol


def field_type(component, key):
    for prop in component.visual_props:
        if prop.key == key:
            return "const uint32_t *" if prop.kind == "color" else "const void *"
    return "const char *"


def instance_fields(component, items):
    types = {prop.key: prop.kind for prop in component.visual_props}
    fields = []
    for key, value in items:
        if types.get(key) == "asset":
            expr = "&" + image_symbol(value)
        elif types.get(key) == "color":
            expr = f"&(const uint32_t){{0x{value[1:]}}}"
        else:
            expr = c_utf8_string(value)
        fields.append(f".{key} = {expr}")
    return ", ".join(fields)


def instance_assets(project, widgets):
    assets = {c.name: [prop.key for prop in c.visual_props if prop.kind == "asset"] for c in project.components}
    if not any(assets.values()):
        return
    for w in widgets:
        if hasattr(w, "component_name"):
            name, values = w.component_name, dict(w.component_props)
        else:
            name, values = w.props.get("component"), w.props.get("props", {})
        for key in assets.get(name, ()):
            if key in values:
                yield w, values[key]


def emit_visual_prop(source, prop, obj, version):
    value = f"props->{prop.key}"
    if prop.kind == "asset":
        arg = f"(props && {value}) ? {value} : &{image_symbol(prop.default)}"
        if version == "8":
            source.line(f"if (!ui_image_set_src({obj}, {arg})) return false;")
        else:
            source.line(f"lv_image_set_src({obj}, {arg});")
    else:
        arg = f"(props && {value}) ? *{value} : 0x{prop.default[1:]}"
        source.line(f"lv_obj_set_style_{prop.field}({obj}, lv_color_hex({arg}), LV_PART_MAIN);")

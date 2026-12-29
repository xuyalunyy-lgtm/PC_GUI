"""Extra widget callbacks requested by a native preview build only."""
from __future__ import annotations

from dataclasses import dataclass

from codegen.cwriter import CWriter


@dataclass(frozen=True)
class PreviewHooks:
    # Keep the selection immutable: it is part of the v3/v4 page source cache key.
    demo_widgets: frozenset[tuple[str, str, str]]
    default_glyphs: str = ""

    def demo_call(self, scope: str, name: str, widget_id: str, obj: str) -> str:
        if (scope, name, widget_id) not in self.demo_widgets:
            return ""
        return f"{{ extern void ui_sim_demo_attach(lv_obj_t *); ui_sim_demo_attach({obj}); }}"


LivePreview = bool | PreviewHooks


def emit_demo_call(source: CWriter, preview: LivePreview, scope: str, name: str, widget_id: str, obj: str) -> None:
    if isinstance(preview, PreviewHooks) and (call := preview.demo_call(scope, name, widget_id, obj)):
        source.line(call)

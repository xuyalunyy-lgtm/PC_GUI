"""Extra widget callbacks requested by a native preview build only."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from operator import attrgetter

from codegen.cwriter import CWriter


@dataclass(frozen=True)
class DemoSeries:
    target: tuple[str, str, str]
    kind: str
    prop: str
    interval_ms: int
    values: tuple[int | str | tuple[int, ...], ...]


@dataclass(frozen=True)
class PreviewHooks:
    # Keep the selection immutable: it is part of the v3/v4 page source cache key.
    demo_widgets: frozenset[tuple[str, str, str]]
    default_glyphs: str = ""
    series: tuple[DemoSeries, ...] = ()  # Sorted by qualified target, as in simulator_demo_data.h.

    def demo_call(self, scope: str, name: str, widget_id: str, obj: str) -> str:
        target = (scope, name, widget_id)
        if target not in self.demo_widgets:
            return ""
        if self.series:
            start = bisect_left(self.series, target, key=attrgetter("target"))
            end = bisect_right(self.series, target, key=attrgetter("target"))
            if end > start:
                return (f"{{ extern void ui_sim_series_attach(lv_obj_t *, unsigned, unsigned); "
                        f"ui_sim_series_attach({obj}, {start}, {end}); }}")
        return f"{{ extern void ui_sim_demo_attach(lv_obj_t *); ui_sim_demo_attach({obj}); }}"


LivePreview = bool | PreviewHooks


def emit_demo_call(source: CWriter, preview: LivePreview, scope: str, name: str, widget_id: str, obj: str) -> None:
    if isinstance(preview, PreviewHooks) and (call := preview.demo_call(scope, name, widget_id, obj)):
        source.line(call)

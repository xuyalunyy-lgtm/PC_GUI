"""Concrete uses of a shared definition. Built only while editing that definition."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from itertools import islice


def _references(owner: dict) -> list[tuple[str, str]]:
    return [(w["id"], w["component"]) for w in owner.get("widgets", [])
            if w.get("type") == "component" and w.get("component") and w.get("id")]


class _ReferenceGraph:
    def __init__(self, spec: dict):
        graph = {item["name"]: _references(item) for item in spec.get("components", [])}
        self.children: dict[str, list[tuple[str, str]]] = {}
        self.ordered: dict[str, None] = {}
        self.cycle = False
        self.pages = []
        for page in spec.get("pages", []):
            for widget, name in _references(page):
                if name not in self.ordered:
                    self._visit(graph, name)
                self.pages.append((page["name"], widget, name))

    def _visit(self, graph: dict, root: str) -> None:
        # Process a DAG once. An invalid back edge is never followed recursively.
        stack = [(root, iter(graph.get(root, [])))]
        self.children[root] = []
        while stack:
            name, edges = stack[-1]
            edge = next(edges, None)
            if edge is None:
                self.ordered[name] = None
                stack.pop()
                continue
            _, child = edge
            if child in self.children and child not in self.ordered:
                self.cycle = True
                continue
            self.children[name].append(edge)
            if child not in self.ordered:
                self.children[child] = []
                stack.append((child, iter(graph.get(child, []))))

def instance_counts(project: dict) -> dict:
    """Propagate the number of page instances to each nested child definition."""
    graph = _ReferenceGraph(project)
    counts = Counter(name for _, _, name in graph.pages)
    for name in reversed(graph.ordered):
        for _, child in graph.children[name]:
            counts[child] += counts[name]
    return dict(counts)


class ComponentLocations:
    """Count each occurrence in the definition graph without expanding all paths."""

    PAGE_SIZE = 50

    def __init__(self, spec: dict, target: str):
        graph = _ReferenceGraph(spec)
        self.target = target
        self.children = graph.children
        self.counts = {}
        for name in graph.ordered:
            self.counts[name] = 1 if name == target else sum(self.counts[dep] for _, dep in self.children[name])
        self.pages = [item for item in graph.pages if self.counts[item[2]]]
        self.summary = {
            "definition": target,
            "page_count": len({page for page, _, _ in self.pages}),
            "instance_count": sum(self.counts[name] for _, _, name in self.pages),
            "cycle": graph.cycle,
        }

    def _rows(self, offset: int) -> Iterator[dict]:
        for page, widget, name in self.pages:
            if offset >= self.counts[name]:
                offset -= self.counts[name]
                continue
            stack = [(name, [widget])]
            while stack:
                node, path = stack.pop()
                if offset >= self.counts[node]:
                    offset -= self.counts[node]
                elif node == self.target:
                    yield {"page": page, "widget": widget, "path": path}
                else:
                    stack.extend((child, path + [wid]) for wid, child in reversed(self.children[node])
                                 if self.counts[child])

    def batch(self, offset: int = 0) -> dict:
        offset = max(0, offset)
        rows = list(islice(self._rows(offset), self.PAGE_SIZE))
        end = offset + len(rows)
        return {"ok": True, **self.summary, "rows": rows,
                "next_offset": end if end < self.summary["instance_count"] else None}

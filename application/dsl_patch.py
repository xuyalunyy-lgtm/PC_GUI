#!/usr/bin/env python3
"""JSON Pointer style patches for ProjectDocument DSL snapshots."""
from __future__ import annotations

import copy
from typing import Any


JsonValue = Any
PatchOp = dict[str, Any]


def encode_pointer_token(token: str) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


def decode_pointer_token(token: str) -> str:
    return str(token).replace("~1", "/").replace("~0", "~")


def parse_pointer(pointer: str) -> list[str]:
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise ValueError(f"invalid JSON Pointer: {pointer!r}")
    return [decode_pointer_token(part) for part in pointer[1:].split("/")]


def make_pointer(parts: list[str | int]) -> str:
    if not parts:
        return ""
    return "/" + "/".join(encode_pointer_token(str(part)) for part in parts)


def _resolve_parent(doc: JsonValue, parts: list[str]) -> tuple[JsonValue, str]:
    if not parts:
        raise ValueError("cannot resolve parent of document root")
    node = doc
    for part in parts[:-1]:
        if isinstance(node, list):
            node = node[int(part)]
        elif isinstance(node, dict):
            node = node[part]
        else:
            raise KeyError(make_pointer(parts))
    return node, parts[-1]


def _copy_path(root: JsonValue, parts: list[str]) -> JsonValue:
    """Copy only the containers leading to *parts* (copy-on-write helper).

    The old implementation deep-copied the complete project before applying
    every patch.  For large projects this made a one-field edit proportional
    to the complete document size.  This helper preserves untouched branches
    and gives the caller a mutable root whose modified path is private.
    """
    result = copy.copy(root)
    current_old = root
    current_new = result
    for part in parts:
        if isinstance(current_old, list):
            index = int(part)
            child_old = current_old[index]
            child_new = copy.copy(child_old)
            current_new[index] = child_new
        elif isinstance(current_old, dict):
            if part not in current_old:
                raise KeyError(make_pointer(parts))
            child_old = current_old[part]
            child_new = copy.copy(child_old)
            current_new[part] = child_new
        else:
            raise KeyError(make_pointer(parts))
        current_old = child_old
        current_new = child_new
    return result


def get_value(doc: JsonValue, pointer: str) -> JsonValue:
    node = doc
    for part in parse_pointer(pointer):
        if isinstance(node, list):
            node = node[int(part)]
        elif isinstance(node, dict):
            node = node[part]
        else:
            raise KeyError(pointer)
    return node


def apply_ops(doc: JsonValue, operations: list[PatchOp]) -> JsonValue:
    """Apply RFC6902-style ops with copy-on-write semantics.

    The returned tree never mutates ``doc``.  Only containers on changed
    paths are copied; untouched pages/components remain shared safely with the
    previous immutable document revision.
    """
    result = doc
    for op in operations:
        kind = str(op.get("op", ""))
        path = str(op.get("path", ""))
        if kind not in {"add", "replace", "remove"}:
            raise ValueError(f"unsupported patch op: {kind!r}")
        parts = parse_pointer(path)
        if parts:
            # For list insertion/removal the parent, rather than the ``-``
            # token, is the path that must be copied.
            copy_parts = parts[:-1] if kind in {"add", "remove"} else parts
            result = _copy_path(result, copy_parts)
        if kind == "remove":
            parent, key = _resolve_parent(result, parts)
            if isinstance(parent, list):
                del parent[int(key)]
            else:
                del parent[key]
            continue
        if "value" not in op:
            raise ValueError(f"{kind} requires value")
        value = copy.deepcopy(op["value"])
        if not parts:
            if kind == "replace":
                result = value
                continue
            raise ValueError("cannot add at document root")
        parent, key = _resolve_parent(result, parts)
        if isinstance(parent, list):
            index = len(parent) if key == "-" else int(key)
            if kind == "add":
                parent.insert(index, value)
            else:
                parent[index] = value
        elif isinstance(parent, dict):
            if kind == "replace" and key not in parent:
                raise KeyError(path)
            parent[key] = value
        else:
            raise KeyError(path)
    return result


def _diff_values(before: JsonValue, after: JsonValue, parts: list[str | int]) -> list[PatchOp]:
    # Python container equality treats True, 1 and 1.0 as interchangeable;
    # the serialized DSL and its type checks do not.
    if before is after or (type(before) is type(after) and not isinstance(before, (dict, list)) and before == after):
        return []
    if type(before) is not type(after) or not isinstance(before, (dict, list)):
        return [{"op": "replace", "path": make_pointer(parts), "value": copy.deepcopy(after)}]
    ops: list[PatchOp] = []
    if isinstance(before, dict):
        before_keys = set(before)
        after_keys = set(after)
        for key in sorted(before_keys - after_keys):
            ops.append({"op": "remove", "path": make_pointer([*parts, key])})
        for key in sorted(after_keys - before_keys):
            ops.append({"op": "add", "path": make_pointer([*parts, key]), "value": copy.deepcopy(after[key])})
        for key in sorted(before_keys & after_keys):
            ops.extend(_diff_values(before[key], after[key], [*parts, key]))
        return ops
    # lists: replace whole array when length or membership changes meaningfully
    if len(before) != len(after):
        return [{"op": "replace", "path": make_pointer(parts), "value": copy.deepcopy(after)}]
    for index, (left, right) in enumerate(zip(before, after)):
        ops.extend(_diff_values(left, right, [*parts, index]))
    return ops


def diff_docs(before: JsonValue, after: JsonValue) -> list[PatchOp]:
    """Produce replace/add/remove ops transforming before into after."""
    return _diff_values(before, after, [])

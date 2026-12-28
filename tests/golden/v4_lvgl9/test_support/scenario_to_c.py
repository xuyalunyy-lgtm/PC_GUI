#!/usr/bin/env python3
"""Convert agent-gui-debug-scenario-v1 JSON to a filesystem-free C action array."""
import json, pathlib, re, sys

KINDS = {"data":"UI_SCENARIO_DATA","connection":"UI_SCENARIO_CONNECTION","write_confirmation":"UI_SCENARIO_WRITE_CONFIRMATION","widget_event":"UI_SCENARIO_WIDGET_EVENT","key":"UI_SCENARIO_KEY","navigate":"UI_SCENARIO_NAVIGATE","back":"UI_SCENARIO_BACK","wait":"UI_SCENARIO_WAIT","checkpoint":"UI_SCENARIO_CHECKPOINT","command":"UI_SCENARIO_COMMAND","command_confirmation":"UI_SCENARIO_COMMAND_CONFIRMATION"}
def cstr(value):
    # A C literal with the UTF-8 bytes as hex escapes; JSON's \u escapes are not portable C.
    data = ("" if value is None else str(value)).encode("utf-8")
    out, hexed = [], False
    for b in data:
        c = chr(b)
        if 32 <= b <= 126 and c != '"' and b != 92:
            if hexed and c in "0123456789abcdefABCDEF":
                out.append('""')
            out.append(c)
            hexed = False
        else:
            out.append(chr(92) + "x%02X" % b)
            hexed = True
    # Match the generator's C99 trigraph escaping in this standalone script.
    body = re.sub(r"\?\?(?=[=/'()!<>-])", r"?\\?", "".join(out))
    return '"' + body + '"'
def convert(source, output):
    doc = json.loads(pathlib.Path(source).read_text(encoding="utf-8"))
    if doc.get("schema") != "agent-gui-debug-scenario-v1": raise ValueError("unsupported scenario schema")
    name = re.sub(r"[^A-Za-z0-9_]", "_", pathlib.Path(output).stem)
    rows = []
    for action in doc.get("actions", []):
        target = action.get("target") or {}; value = json.dumps(action.get("value"), ensure_ascii=True, separators=(",",":"))
        rows.append("    {%s,%du,%s,%s,%s,%s,%s,%s,%s,%du,%s,%s,%s,%s,%s,%s,%s}," % (KINDS[action["type"]], int(action.get("at_ms",0)), cstr(target.get("page") or action.get("page")), cstr(target.get("instance_path")), cstr(target.get("widget_id")), cstr(action.get("property")), cstr(action.get("point")), cstr(action.get("event") or action.get("key")), cstr(value), int(action.get("sequence") or 0), cstr(action.get("write_request_id")), "true" if action.get("accepted", action.get("connected", False)) else "false", cstr(action.get("command")), cstr(action.get("command_request_id")), cstr(action.get("session_id")), cstr(json.dumps(action.get("payload"), ensure_ascii=True, separators=(",",":")) if "payload" in action else ""), cstr(json.dumps(action.get("result"), ensure_ascii=True, separators=(",",":")) if "result" in action else "")))
    text = '#include "ui_scenario_runner.h"\nconst ui_scenario_action_t %s[] = {\n%s\n};\nconst size_t %s_count = sizeof(%s)/sizeof(%s[0]);\n' % (name, "\n".join(rows), name, name, name)
    pathlib.Path(output).write_text(text, encoding="utf-8", newline="\n")
if __name__ == "__main__": convert(sys.argv[1], sys.argv[2])

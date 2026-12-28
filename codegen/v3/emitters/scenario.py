"""C test-only runner for semantic .agscenario actions."""
from __future__ import annotations


def emit_scenario_runner() -> tuple[str, str]:
    header = r'''/* Test-only scenario runner. Not linked by the generated production CMake. */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum ui_scenario_action_kind_t {
    UI_SCENARIO_DATA = 0,
    UI_SCENARIO_CONNECTION,
    UI_SCENARIO_WRITE_CONFIRMATION,
    UI_SCENARIO_WIDGET_EVENT,
    UI_SCENARIO_KEY,
    UI_SCENARIO_NAVIGATE,
    UI_SCENARIO_BACK,
    UI_SCENARIO_WAIT,
    UI_SCENARIO_CHECKPOINT,
    UI_SCENARIO_COMMAND,
    UI_SCENARIO_COMMAND_CONFIRMATION
} ui_scenario_action_kind_t;

typedef struct ui_scenario_action_t {
    ui_scenario_action_kind_t kind;
    uint32_t at_ms;
    const char *page;
    const char *instance_path;
    const char *widget_id;
    const char *property;
    const char *point;
    const char *event;
    const char *value_json;
    uint32_t sequence;
    const char *write_request_id;
    bool flag;
    const char *command;
    const char *command_request_id;
    const char *session_id;
    const char *payload_json;
    const char *result_json;
} ui_scenario_action_t;

typedef struct ui_scenario_checkpoint_t {
    uint32_t action_index;
    const char *page;
    const char *focus_widget_id;
    const char *state_json;
} ui_scenario_checkpoint_t;

typedef struct ui_scenario_host_t {
    void *context;
    uint32_t (*now_ms)(void *context);
    bool (*dispatch)(void *context, const ui_scenario_action_t *action);
    bool (*query_checkpoint)(void *context, uint32_t action_index, ui_scenario_checkpoint_t *out);
} ui_scenario_host_t;

typedef struct ui_scenario_runner_t {
    const ui_scenario_action_t *actions;
    size_t count;
    size_t index;
    ui_scenario_host_t host;
    bool initialized;
    bool failed;
} ui_scenario_runner_t;

bool ui_scenario_init(ui_scenario_runner_t *runner, const ui_scenario_action_t *actions, size_t count, const ui_scenario_host_t *host);
bool ui_scenario_step(ui_scenario_runner_t *runner);
bool ui_scenario_query_checkpoint(ui_scenario_runner_t *runner, ui_scenario_checkpoint_t *out);
void ui_scenario_deinit(ui_scenario_runner_t *runner);

#ifdef __cplusplus
}
#endif
'''
    source = r'''#include "ui_scenario_runner.h"
#include <string.h>

bool ui_scenario_init(ui_scenario_runner_t *runner, const ui_scenario_action_t *actions, size_t count, const ui_scenario_host_t *host)
{
    if (!runner || (!actions && count) || !host || !host->dispatch || !host->query_checkpoint) return false;
    memset(runner, 0, sizeof(*runner));
    runner->actions = actions;
    runner->count = count;
    runner->host = *host;
    runner->initialized = true;
    return true;
}

bool ui_scenario_step(ui_scenario_runner_t *runner)
{
    if (!runner || !runner->initialized || runner->failed || runner->index >= runner->count) return false;
    const ui_scenario_action_t *action = &runner->actions[runner->index];
    if (!runner->host.dispatch(runner->host.context, action)) {
        runner->failed = true;
        return false;
    }
    runner->index++;
    return true;
}

bool ui_scenario_query_checkpoint(ui_scenario_runner_t *runner, ui_scenario_checkpoint_t *out)
{
    if (!runner || !runner->initialized || !out || runner->index == 0) return false;
    return runner->host.query_checkpoint(runner->host.context, (uint32_t)(runner->index - 1u), out);
}

void ui_scenario_deinit(ui_scenario_runner_t *runner)
{
    if (runner) memset(runner, 0, sizeof(*runner));
}
'''
    return header, source


def scenario_converter_script() -> str:
    return '''#!/usr/bin/env python3
"""Convert agent-gui-debug-scenario-v1 JSON to a filesystem-free C action array."""
import json, pathlib, re, sys

KINDS = {"data":"UI_SCENARIO_DATA","connection":"UI_SCENARIO_CONNECTION","write_confirmation":"UI_SCENARIO_WRITE_CONFIRMATION","widget_event":"UI_SCENARIO_WIDGET_EVENT","key":"UI_SCENARIO_KEY","navigate":"UI_SCENARIO_NAVIGATE","back":"UI_SCENARIO_BACK","wait":"UI_SCENARIO_WAIT","checkpoint":"UI_SCENARIO_CHECKPOINT","command":"UI_SCENARIO_COMMAND","command_confirmation":"UI_SCENARIO_COMMAND_CONFIRMATION"}
def cstr(value):
    # A C literal with the UTF-8 bytes as hex escapes; JSON's \\u escapes are not portable C.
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
    body = re.sub(r"\\?\\?(?=[=/'()!<>-])", r"?\\\\?", "".join(out))
    return '"' + body + '"'
def convert(source, output):
    doc = json.loads(pathlib.Path(source).read_text(encoding="utf-8"))
    if doc.get("schema") != "agent-gui-debug-scenario-v1": raise ValueError("unsupported scenario schema")
    name = re.sub(r"[^A-Za-z0-9_]", "_", pathlib.Path(output).stem)
    rows = []
    for action in doc.get("actions", []):
        target = action.get("target") or {}; value = json.dumps(action.get("value"), ensure_ascii=True, separators=(",",":"))
        rows.append("    {%s,%du,%s,%s,%s,%s,%s,%s,%s,%du,%s,%s,%s,%s,%s,%s,%s}," % (KINDS[action["type"]], int(action.get("at_ms",0)), cstr(target.get("page") or action.get("page")), cstr(target.get("instance_path")), cstr(target.get("widget_id")), cstr(action.get("property")), cstr(action.get("point")), cstr(action.get("event") or action.get("key")), cstr(value), int(action.get("sequence") or 0), cstr(action.get("write_request_id")), "true" if action.get("accepted", action.get("connected", False)) else "false", cstr(action.get("command")), cstr(action.get("command_request_id")), cstr(action.get("session_id")), cstr(json.dumps(action.get("payload"), ensure_ascii=True, separators=(",",":")) if "payload" in action else ""), cstr(json.dumps(action.get("result"), ensure_ascii=True, separators=(",",":")) if "result" in action else "")))
    text = '#include "ui_scenario_runner.h"\\nconst ui_scenario_action_t %s[] = {\\n%s\\n};\\nconst size_t %s_count = sizeof(%s)/sizeof(%s[0]);\\n' % (name, "\\n".join(rows), name, name, name)
    pathlib.Path(output).write_text(text, encoding="utf-8", newline="\\n")
if __name__ == "__main__": convert(sys.argv[1], sys.argv[2])
'''

/* Test-only scenario runner. Not linked by the generated production CMake. */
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

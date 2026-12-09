#include "ui_scenario_runner.h"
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

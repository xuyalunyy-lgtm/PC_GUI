/* Generated data routing implementation; device data arrives through ui_data_port_t. */
#include "ui_data_bindings.h"
#include "ui_router.h"
#include <stddef.h>
#include <stdio.h>
#include <string.h>

static uint32_t ui_data_bindings_next_session_id = 1u;
static bool ui_data_bindings_enqueue_command_ack(ui_data_bindings_t *bindings, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result);

static void ui_data_bindings_on_command_ack(void *callback_context, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result) {
    ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;
    (void)ui_data_bindings_enqueue_command_ack(bindings, request, accepted, result);
}

static bool ui_data_bindings_is_known_point(const char *point) {
    if (!point) return false;
    if (strcmp(point, "motor_speed") == 0) return true;
    return false;
}

static bool ui_data_bindings_is_known_command(const char *command, const ui_data_value_t *payload) {
    (void)payload;
    if (!command) return false;
    return false;
}

static bool ui_data_bindings_command_requires_confirmation(const char *command) {
    if (!command) return false;
    return false;
}

static uint32_t ui_data_bindings_command_timeout(const char *command) {
    if (!command) return UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;
    return UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;
}

static ui_data_pending_command_t *ui_data_bindings_find_pending_command(ui_data_bindings_t *bindings, uint32_t session_id, uint32_t request_id) {
    if (!bindings) return NULL;
    for (size_t index = 0; index < UI_DATA_COMMAND_QUEUE_CAPACITY; ++index) {
        ui_data_pending_command_t *pending = &bindings->pending_commands[index];
        if (pending->active && pending->request.session_id == session_id && pending->request.command_request_id == request_id) return pending;
    }
    return NULL;
}

static bool ui_data_bindings_can_read(const char *point) {
    if (!point) return false;
    if (strcmp(point, "motor_speed") == 0) return true;
    return false;
}

static bool ui_data_bindings_can_write(const char *point) {
    if (!point) return false;
    if (strcmp(point, "motor_speed") == 0) return false;
    return false;
}

static ui_data_ownership_t ui_data_bindings_ownership(const char *point) {
    if (!point) return UI_DATA_OWNERSHIP_EXTERNAL;
    if (strcmp(point, "motor_speed") == 0) return UI_DATA_OWNERSHIP_EXTERNAL;
    return UI_DATA_OWNERSHIP_EXTERNAL;
}

static ui_data_binding_cache_entry_t *ui_data_bindings_find(ui_data_bindings_t *bindings, const char *point) {
    if (!bindings || !point) return NULL;
    for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index) {
        if (bindings->cache[index].valid && strcmp(bindings->cache[index].point, point) == 0) return &bindings->cache[index];
    }
    return NULL;
}

static const char *ui_data_bindings_canonical_point(const char *point) {
    if (!point) return NULL;
    if (strcmp(point, "motor_speed") == 0) return "motor_speed";
    return NULL;
}

static bool ui_data_bindings_accept_push(const ui_data_bindings_t *bindings, const char *point) {
    if (!bindings || !point) return false;
    if (strcmp(point, "motor_speed") == 0) return true;
    return false;
}

static bool ui_data_value_copy(ui_data_value_t *destination, char *text_storage, size_t capacity, const ui_data_value_t *source) {
    if (!destination || !text_storage || !source) return false;
    *destination = *source;
    if (source->type == UI_DATA_VALUE_STRING) {
        if (!source->as.string) return false;
        size_t length = 0;
        while (length < capacity && source->as.string[length] != '\0') ++length;
        if (length >= capacity) return false;
        memcpy(text_storage, source->as.string, length + 1u);
        destination->as.string = text_storage;
    }
    return true;
}

static bool ui_data_bindings_enqueue(ui_data_bindings_t *bindings, ui_data_event_t *event) {
    if (!bindings || !event) return false;
    uint16_t head = bindings->event_head;
    uint16_t next = (uint16_t)((head + 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);
    if (next == bindings->event_tail) {
        ++bindings->dropped_events;
        return false;
    }
    bindings->events[head] = *event;
    if (event->has_value && event->value.type == UI_DATA_VALUE_STRING) {
        bindings->events[head].value.as.string = bindings->events[head].text;
    }
    bindings->event_head = next;
    return true;
}

static bool ui_data_bindings_enqueue_command_ack(ui_data_bindings_t *bindings, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result) {
    if (!bindings || !request || !request->command) return false;
    uint16_t head = bindings->command_head;
    uint16_t next = (uint16_t)((head + 1u) % UI_DATA_COMMAND_QUEUE_CAPACITY);
    if (next == bindings->command_tail) {
        ++bindings->dropped_commands;
        return false;
    }
    ui_data_command_event_t *event = &bindings->command_events[head];
    memset(event, 0, sizeof(*event));
    size_t command_length = 0u;
    while (command_length < sizeof(event->command) && request->command[command_length] != '\0') ++command_length;
    if (command_length >= sizeof(event->command)) return false;
    memcpy(event->command, request->command, command_length + 1u);
    event->request = *request;
    event->request.command = event->command;
    if (request->payload) {
        if (!ui_data_value_copy(&event->payload, event->payload_text, sizeof(event->payload_text), request->payload)) return false;
        event->has_payload = true;
        event->request.payload = &event->payload;
    }
    if (result) {
        if (!ui_data_value_copy(&event->result, event->result_text, sizeof(event->result_text), result)) return false;
        event->has_result = true;
    }
    event->accepted = accepted;
    bindings->command_head = next;
    return true;
}

static bool ui_data_bindings_remember(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source) {
    const char *canonical_point = ui_data_bindings_canonical_point(point);
    if (!bindings || !canonical_point || !value) return false;
    point = canonical_point;
    ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);
    if (source == UI_DATA_SOURCE_DATA && entry) {
        if (!ui_data_value_copy(&entry->data_value, entry->data_text, sizeof(entry->data_text), value)) return false;
        entry->has_data = true;
    }
    if (source == UI_DATA_SOURCE_DATA && entry && entry->pending_local && ui_data_bindings_ownership(point) == UI_DATA_OWNERSHIP_UI) {
        /* Keep the latest device value even while UI ownership keeps the displayed override. */
        return true;
    }
    if (!entry) {
        for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index) {
            if (!bindings->cache[index].valid) {
                entry = &bindings->cache[index];
                break;
            }
        }
    }
    if (!entry) return false;
    if (entry->valid && source == UI_DATA_SOURCE_SESSION) {
        if (!ui_data_value_copy(&entry->previous_value, entry->previous_text, sizeof(entry->previous_text), &entry->value)) return false;
        entry->previous_source = entry->source;
        entry->previous_pending = entry->pending_local;
        entry->has_previous = true;
    }
    if (!ui_data_value_copy(&entry->value, entry->value_text, sizeof(entry->value_text), value)) return false;
    entry->point = point;
    entry->source = source;
    entry->sequence = ++bindings->sequence;
    entry->pending_local = source == UI_DATA_SOURCE_SESSION;
    if (source == UI_DATA_SOURCE_DATA) {
        if (!ui_data_value_copy(&entry->data_value, entry->data_text, sizeof(entry->data_text), value)) return false;
        entry->has_data = true;
    }
    entry->valid = true;
    return true;
}

static bool ui_data_bindings_apply_internal(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source) {
    if (!bindings || !point || !value) return false;
    if (!ui_data_bindings_is_known_point(point)) return false;
    if (source == UI_DATA_SOURCE_DATA && !ui_data_bindings_can_read(point)) return false;
    ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);
    if (source == UI_DATA_SOURCE_DATA && entry && entry->pending_local && ui_data_bindings_ownership(point) == UI_DATA_OWNERSHIP_UI) {
        if (!ui_data_bindings_remember(bindings, point, value, source)) return false;
        return false;
    }
    if (!ui_data_bindings_remember(bindings, point, value, source)) return false;
    entry = ui_data_bindings_find(bindings, point);
    if (!entry) return false;
    value = &entry->value;
    if (!bindings->router || !ui_router_has_page(bindings->router)) return false;
    bool applied = false;
    bindings->applying = true;
    switch (ui_router_current_page(bindings->router)) {
        case UI_PAGE_ID_MAIN:
            {
                ui_page_main_t *page = ui_router_page_main(bindings->router);
                if (!page) break;
                if (value->type == UI_DATA_VALUE_NUMBER && strcmp(point, "motor_speed") == 0) applied = ui_page_main_set_value(page, UI_PAGE_MAIN_VALUE_SPEED_SLIDER_VALUE, (int32_t)(value)->as.number) || applied;
                break;
            }
        case UI_PAGE_ID_DETAIL:
            {
                ui_page_detail_t *page = ui_router_page_detail(bindings->router);
                if (!page) break;
                break;
            }
        default: break;
    }
    bindings->applying = false;
    return applied;
}

static void ui_data_bindings_unsubscribe_active(ui_data_bindings_t *bindings) {
    if (!bindings || !bindings->port) return;
    if (bindings->port->unsubscribe_sample) {
        bindings->port->unsubscribe_sample(bindings->port->context, ui_data_bindings_on_sample, bindings);
    }
    if (bindings->port->unsubscribe_sample_point) bindings->port->unsubscribe_sample_point(bindings->port->context, "motor_speed", ui_data_bindings_on_sample, bindings);
    if (bindings->subscribed && bindings->port->unsubscribe) {
        bindings->port->unsubscribe(bindings->port->context, ui_data_bindings_on_change, bindings);
    }
    bindings->subscribed = false;
}

static void ui_data_bindings_subscribe_if_active(ui_data_bindings_t *bindings) {
    if (!bindings || !bindings->router || !ui_router_has_page(bindings->router)) return;
    bool sample_subscribed = false;
    if (bindings->port && bindings->port->subscribe_sample_point) {
        sample_subscribed = bindings->port->subscribe_sample_point(bindings->port->context, "motor_speed", ui_data_bindings_on_sample, bindings) || sample_subscribed;
    }
    if (bindings->port && bindings->port->subscribe_sample) {
        if (!sample_subscribed) sample_subscribed = bindings->port->subscribe_sample(bindings->port->context, ui_data_bindings_on_sample, bindings);
    }
    if (!sample_subscribed) {
        if (bindings->port && bindings->port->subscribe)
            bindings->subscribed = bindings->port->subscribe(bindings->port->context, ui_data_bindings_on_change, bindings);
    }
}

void ui_data_bindings_on_change(void *callback_context, const char *point, const ui_data_value_t *value) {
    ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;
    ui_data_event_t event = {0};
    event.kind = UI_DATA_EVENT_CHANGE;
    event.quality = UI_DATA_QUALITY_GOOD;
    event.connected = true;
    event.point = ui_data_bindings_canonical_point(point);
    if (!bindings || !event.point || !ui_data_bindings_accept_push(bindings, event.point) || !ui_data_value_copy(&event.value, event.text, sizeof(event.text), value)) return;
    event.has_value = true;
    (void)ui_data_bindings_enqueue(bindings, &event);
}

void ui_data_bindings_on_sample(void *callback_context, const ui_data_sample_t *sample) {
    ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;
    ui_data_event_t event = {0};
    if (!bindings || !sample || !sample->point) return;
    event.kind = UI_DATA_EVENT_CHANGE;
    event.point = ui_data_bindings_canonical_point(sample->point);
    if (!event.point || !ui_data_bindings_accept_push(bindings, event.point)) return;
    event.device_sequence = sample->device_sequence;
    event.timestamp_ms = sample->timestamp_ms;
    event.quality = sample->quality == UI_DATA_QUALITY_UNKNOWN && sample->connected ? UI_DATA_QUALITY_GOOD : sample->quality;
    event.connected = sample->connected;
    if (sample->connected) {
        if (!ui_data_value_copy(&event.value, event.text, sizeof(event.text), &sample->value)) return;
        event.has_value = true;
    }
    (void)ui_data_bindings_enqueue(bindings, &event);
}

bool ui_data_bindings_apply(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value) {
    return ui_data_bindings_apply_internal(bindings, point, value, UI_DATA_SOURCE_DATA);
}

static void ui_data_bindings_apply_write_ack(ui_data_bindings_t *bindings, const ui_data_write_request_t *request, ui_data_write_status_t status, const ui_data_value_t *confirmed_value) {
    if (!bindings || !request || request->session_id != bindings->session_id) return;
    ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, request->point);
    if (!entry || !entry->write_pending || entry->pending_request_id != request->request_id) return;
    entry->write_pending = false;
    if (status == UI_DATA_WRITE_ACCEPTED) {
        if (ui_data_bindings_ownership(request->point) != UI_DATA_OWNERSHIP_UI) {
            entry->pending_local = false;
            /* A device push accepted after this write has already advanced the entry sequence. The old acknowledgement may close the request, but must never rewind the visible/device cache. */
            if (entry->sequence <= request->point_sequence) (void)ui_data_bindings_apply_internal(bindings, request->point, confirmed_value ? confirmed_value : &entry->value, UI_DATA_SOURCE_DATA);
        }
        entry->has_failed = false;
    }
    else {
        const ui_data_value_t *failed = entry->has_queued ? &entry->queued_value : &entry->value;
        if (ui_data_value_copy(&entry->failed_value, entry->failed_text, sizeof(entry->failed_text), failed)) entry->has_failed = true;
        entry->has_queued = false;
        entry->pending_local = false;
        if (entry->has_previous) {
            ui_data_value_t previous = entry->previous_value;
            ui_data_state_source_t previous_source = entry->previous_source;
            entry->has_previous = false;
            (void)ui_data_bindings_apply_internal(bindings, request->point, &previous, previous_source);
        }
    }
    if (status == UI_DATA_WRITE_ACCEPTED && entry->has_queued) {
        ui_data_value_t queued = {0};
        char queued_text[UI_DATA_POINT_TEXT_CAPACITY] = {0};
        if (!ui_data_value_copy(&queued, queued_text, sizeof(queued_text), &entry->queued_value)) return;
        entry->has_queued = false;
        (void)ui_data_bindings_write(bindings, request->point, &queued);
    }
}

static void ui_data_bindings_on_write_ack(void *callback_context, const ui_data_write_request_t *request, ui_data_write_status_t status, const ui_data_value_t *confirmed_value) {
    ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;
    ui_data_event_t event = {0};
    if (!bindings || !request || request->session_id != bindings->session_id) return;
    event.kind = UI_DATA_EVENT_WRITE_ACK;
    event.point = ui_data_bindings_canonical_point(request->point);
    event.session_id = request->session_id;
    event.point_sequence = request->point_sequence;
    event.request_id = request->request_id;
    event.status = status;
    if (confirmed_value) {
        if (!ui_data_value_copy(&event.value, event.text, sizeof(event.text), confirmed_value)) return;
        event.has_value = true;
    }
    (void)ui_data_bindings_enqueue(bindings, &event);
}

void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms) {
    if (!bindings) return;
    bindings->now_ms = now_ms;
    ui_data_bindings_poll_active(bindings);
    while (bindings->event_tail != bindings->event_head) {
        uint16_t tail = bindings->event_tail;
        ui_data_event_t event = bindings->events[tail];
        if (event.has_value && event.value.type == UI_DATA_VALUE_STRING) {
            event.value.as.string = bindings->events[tail].text;
        }
        if (event.kind == UI_DATA_EVENT_CHANGE) {
            ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, event.point);
            if (!event.connected) {
                if (entry) {
                    entry->timestamp_ms = event.timestamp_ms;
                    entry->quality = event.quality == UI_DATA_QUALITY_UNKNOWN ? UI_DATA_QUALITY_OFFLINE : event.quality;
                    entry->connected = false;
                }
            }
            else if (!event.device_sequence || !entry || event.device_sequence > entry->data_sequence) {
                (void)ui_data_bindings_apply(bindings, event.point, &event.value);
                entry = ui_data_bindings_find(bindings, event.point);
                if (entry && (event.device_sequence || event.quality != UI_DATA_QUALITY_UNKNOWN || event.connected)) {
                    if (event.device_sequence) entry->data_sequence = event.device_sequence;
                    entry->timestamp_ms = event.timestamp_ms;
                    entry->quality = event.quality;
                    entry->connected = event.connected;
                }
            }
        }
        else {
            ui_data_write_request_t request = { event.session_id, event.point_sequence, event.request_id, event.point, NULL };
            ui_data_bindings_apply_write_ack(bindings, &request, event.status, event.has_value ? &event.value : NULL);
        }
        bindings->event_tail = (uint16_t)((tail + 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);
    }
    while (bindings->command_tail != bindings->command_head) {
        uint16_t tail = bindings->command_tail;
        ui_data_command_event_t *event = &bindings->command_events[tail];
        if (bindings->command_ack) {
            bindings->command_ack(bindings->command_ack_context, &event->request, event->accepted, event->has_result ? &event->result : NULL);
        }
        ui_data_pending_command_t *pending = ui_data_bindings_find_pending_command(bindings, event->request.session_id, event->request.command_request_id);
        if (pending) memset(pending, 0, sizeof(*pending));
        bindings->command_tail = (uint16_t)((tail + 1u) % UI_DATA_COMMAND_QUEUE_CAPACITY);
    }
    for (size_t index = 0; index < UI_DATA_COMMAND_QUEUE_CAPACITY; ++index) {
        ui_data_pending_command_t *pending = &bindings->pending_commands[index];
        if (pending->active && pending->timeout_ms && (uint32_t)(now_ms - pending->started_ms) >= pending->timeout_ms) {
            if (pending->requires_confirmation && bindings->command_ack) {
                bindings->command_ack(bindings->command_ack_context, &pending->request, false, NULL);
            }
            memset(pending, 0, sizeof(*pending));
        }
    }
    for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index) {
        ui_data_binding_cache_entry_t *entry = &bindings->cache[index];
        if (entry->valid && entry->write_pending && bindings->write_timeout_ms && (uint32_t)(now_ms - entry->pending_started_ms) >= bindings->write_timeout_ms) {
            ui_data_write_request_t request = { bindings->session_id, entry->pending_point_sequence, entry->pending_request_id, entry->point, NULL };
            ui_data_bindings_apply_write_ack(bindings, &request, UI_DATA_WRITE_TIMEOUT, NULL);
        }
    }
}

void ui_data_bindings_set_write_timeout(ui_data_bindings_t *bindings, uint32_t timeout_ms) {
    if (bindings) bindings->write_timeout_ms = timeout_ms;
}
uint32_t ui_data_bindings_dropped_events(const ui_data_bindings_t *bindings) {
    return bindings ? bindings->dropped_events : 0u;
}
uint32_t ui_data_bindings_dropped_commands(const ui_data_bindings_t *bindings) {
    return bindings ? bindings->dropped_commands : 0u;
}

bool ui_data_bindings_write(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value) {
    if (!bindings || !point || !value || !ui_data_bindings_is_known_point(point) || !ui_data_bindings_can_write(point) || !bindings->port || (!bindings->port->write && !bindings->port->write_async)) return false;
    ui_data_binding_cache_entry_t *before = ui_data_bindings_find(bindings, point);
    if (before && before->write_pending && bindings->port->write_async) {
        if (!ui_data_value_copy(&before->queued_value, before->queued_text, sizeof(before->queued_text), value)) return false;
        before->has_queued = true;
        return true;
    }
    bool had_previous = before && before->valid;
    ui_data_value_t previous_value = {0};
    char previous_text[UI_DATA_POINT_TEXT_CAPACITY] = {0};
    ui_data_state_source_t previous_source = UI_DATA_SOURCE_DESIGN;
    bool previous_pending = false;
    if (had_previous) {
        if (!ui_data_value_copy(&previous_value, previous_text, sizeof(previous_text), &before->value)) return false;
        previous_source = before->source;
        previous_pending = before->pending_local;
    }
    if (!ui_data_bindings_remember(bindings, point, value, UI_DATA_SOURCE_SESSION)) return false;
    ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);
    if (!entry) return false;
    entry->has_failed = false;
    if (bindings->port->write_async) {
        ui_data_write_request_t request = {0};
        entry->write_pending = true;
        entry->pending_request_id = ++bindings->next_request_id;
        entry->pending_point_sequence = entry->sequence;
        entry->pending_started_ms = bindings->now_ms;
        request.session_id = bindings->session_id;
        request.point_sequence = entry->pending_point_sequence;
        request.request_id = entry->pending_request_id;
        request.point = entry->point;
        request.value = &entry->value;
        if (bindings->port->write_async(bindings->port->context, &request, ui_data_bindings_on_write_ack, bindings)) return true;
        entry->write_pending = false;
    }
    bool ok = bindings->port->write ? bindings->port->write(bindings->port->context, point, value) : false;
    if (!ok) {
        entry = ui_data_bindings_find(bindings, point);
        if (!had_previous) {
            if (entry) {
                entry->valid = false;
            }
        }
        else if (entry) {
            if (!ui_data_value_copy(&entry->value, entry->value_text, sizeof(entry->value_text), &previous_value)) return false;
            entry->source = previous_source;
            entry->pending_local = previous_pending;
            entry->has_previous = false;
            (void)ui_data_bindings_apply_internal(bindings, point, &previous_value, previous_source);
            entry->has_previous = false;
        }
    }
    else if (ui_data_bindings_ownership(point) != UI_DATA_OWNERSHIP_UI) {
        entry = ui_data_bindings_find(bindings, point);
        if (entry) entry->pending_local = false;
        (void)ui_data_bindings_apply_internal(bindings, point, value, UI_DATA_SOURCE_DATA);
    }
    return ok;
}

bool ui_data_bindings_retry_failed(ui_data_bindings_t *bindings, const char *point) {
    ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);
    if (!entry || !entry->has_failed || entry->write_pending) return false;
    ui_data_value_t failed = {0};
    char failed_text[UI_DATA_POINT_TEXT_CAPACITY] = {0};
    if (!ui_data_value_copy(&failed, failed_text, sizeof(failed_text), &entry->failed_value)) return false;
    entry->has_failed = false;
    return ui_data_bindings_write(bindings, point, &failed);
}

bool ui_data_bindings_reset_local(ui_data_bindings_t *bindings, const char *point) {
    if (!bindings || !point) return false;
    ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);
    if (!entry || !entry->pending_local) return false;
    entry->pending_local = false;
    if (entry->has_data) {
        return ui_data_bindings_apply_internal(bindings, point, &entry->data_value, UI_DATA_SOURCE_DATA);
    }
    if (bindings->port && bindings->port->read) return ui_data_bindings_refresh_point(bindings, point);
    if (entry->has_previous) {
        ui_data_value_t previous = entry->previous_value;
        ui_data_state_source_t previous_source = entry->previous_source;
        entry->has_previous = false;
        bool restored = ui_data_bindings_apply_internal(bindings, point, &previous, previous_source);
        entry->has_previous = false;
        return restored;
    }
    entry->valid = false;
    return true;
}

static void ui_data_bindings_apply_cached_active(ui_data_bindings_t *bindings) {
    if (!bindings) return;
    for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index) {
        if (bindings->cache[index].valid) (void)ui_data_bindings_apply_internal(bindings, bindings->cache[index].point, &bindings->cache[index].value, bindings->cache[index].source);
    }
}

void ui_data_bindings_bind_active(ui_data_bindings_t *bindings) {
    if (!bindings || !bindings->router || !ui_router_has_page(bindings->router)) return;
    ui_data_bindings_unsubscribe_active(bindings);
    ui_data_bindings_subscribe_if_active(bindings);
    switch (ui_router_current_page(bindings->router)) {
        case UI_PAGE_ID_MAIN:
            {
                ui_page_main_t *page = ui_router_page_main(bindings->router);
                if (!page) break;
                break;
            }
        case UI_PAGE_ID_DETAIL:
            {
                ui_page_detail_t *page = ui_router_page_detail(bindings->router);
                if (!page) break;
                break;
            }
        default: break;
    }
    ui_data_bindings_apply_cached_active(bindings);
}

bool ui_data_bindings_refresh_point(ui_data_bindings_t *bindings, const char *point) {
    if (!bindings || !bindings->port || !bindings->port->read || !point || !ui_data_bindings_can_read(point)) return false;
    ui_data_value_t value = {0};
    if (!bindings->port->read(bindings->port->context, point, &value)) return false;
    return ui_data_bindings_apply(bindings, point, &value);
}

void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings) {
    /* page-show policy only; refresh the visible page, not the whole project. */
    if (!bindings || !bindings->router || !ui_router_has_page(bindings->router)) {
        return;
    }
    switch (ui_router_current_page(bindings->router)) {
        case UI_PAGE_ID_MAIN:
            break;
        case UI_PAGE_ID_DETAIL:
            break;
        default: break;
    }
}

void ui_data_bindings_poll_active(ui_data_bindings_t *bindings) {
    if (!bindings || !bindings->port || !bindings->port->read) return;
    if (!bindings->router || !ui_router_has_page(bindings->router)) {
        return;
    }
    switch (ui_router_current_page(bindings->router)) {
        case UI_PAGE_ID_MAIN:
            break;
        case UI_PAGE_ID_DETAIL:
            break;
        default: break;
    }
}

void ui_data_bindings_set_port(ui_data_bindings_t *bindings, const ui_data_port_t *port) {
    if (!bindings) return;
    ui_data_bindings_unsubscribe_active(bindings);
    bindings->port = port;
    bindings->subscribed = false;
    ui_data_bindings_subscribe_if_active(bindings);
    ui_data_bindings_refresh_active(bindings);
    ui_data_bindings_apply_cached_active(bindings);
}

bool ui_data_bindings_command(ui_data_bindings_t *bindings, const char *command, const ui_data_value_t *payload) {
    if (!bindings || !bindings->port || !bindings->port->command_async || !ui_data_bindings_is_known_command(command, payload)) return false;
    ui_data_pending_command_t *pending = NULL;
    for (size_t index = 0; index < UI_DATA_COMMAND_QUEUE_CAPACITY; ++index) {
        if (!bindings->pending_commands[index].active) { pending = &bindings->pending_commands[index]; break; }
    }
    if (!pending) { ++bindings->dropped_commands; return false; }
    memset(pending, 0, sizeof(*pending));
    size_t command_length = strlen(command);
    if (command_length >= sizeof(pending->command)) return false;
    memcpy(pending->command, command, command_length + 1u);
    pending->request.session_id = bindings->session_id;
    pending->request.command_request_id = bindings->next_command_request_id++;
    if (pending->request.command_request_id == 0u) pending->request.command_request_id = bindings->next_command_request_id++;
    pending->request.request_id = pending->request.command_request_id;
    pending->request.command = pending->command;
    if (payload) {
        if (!ui_data_value_copy(&pending->payload, pending->payload_text, sizeof(pending->payload_text), payload)) return false;
        pending->has_payload = true;
        pending->request.payload = &pending->payload;
    }
    pending->started_ms = bindings->now_ms;
    pending->timeout_ms = ui_data_bindings_command_timeout(command);
    pending->requires_confirmation = ui_data_bindings_command_requires_confirmation(command);
    pending->active = true;
    bool dispatched = bindings->port->command_async(bindings->port->context, &pending->request, pending->requires_confirmation ? ui_data_bindings_on_command_ack : NULL, bindings);
    /* No-confirm adapters must consume/copy the request before returning; there is deliberately no pending command afterward. */
    if (!dispatched || !pending->requires_confirmation) memset(pending, 0, sizeof(*pending));
    return dispatched;
}

void ui_data_bindings_init(ui_data_bindings_t *bindings, ui_router_t *router, const ui_data_port_t *port) {
    if (!bindings) return;
    memset(bindings, 0, sizeof(*bindings));
    bindings->router = router;
    bindings->port = port;
    bindings->session_id = ui_data_bindings_next_session_id++;
    bindings->write_timeout_ms = UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;
    bindings->next_command_request_id = 1u;
    if (bindings->session_id == 0u) bindings->session_id = ui_data_bindings_next_session_id++;
}

void ui_data_bindings_deinit(ui_data_bindings_t *bindings) {
    if (!bindings) return;
    ui_data_bindings_unsubscribe_active(bindings);
    memset(bindings, 0, sizeof(*bindings));
}

void ui_data_bindings_set_command_ack_handler(ui_data_bindings_t *bindings, ui_data_command_ack_cb_t callback, void *callback_context) {
    if (!bindings) return;
    bindings->command_ack = callback;
    bindings->command_ack_context = callback_context;
}

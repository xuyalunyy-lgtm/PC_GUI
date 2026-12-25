/* Generated data routing implementation; device data arrives through ui_data_port_t. */
#include "ui_data_bindings.h"
#include "ui_router.h"
#include <float.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

/* Device values are untrusted: a number is used only when it is finite. */
static bool ui_data_number_is_finite(double number) {
    return number == number && number <= DBL_MAX && number >= -DBL_MAX;
}

/* LVGL values are int32_t; a cast of a double outside that range is undefined, so saturate. */
static int32_t ui_data_to_i32(double number)
{
    if (!(number == number)) return 0;
    if (number >= 2147483647.0) return INT32_MAX;
    if (number <= -2147483648.0) return INT32_MIN;
    return (int32_t)number;
}

static uint32_t ui_data_bindings_next_session_id = 1u;
static bool ui_data_bindings_enqueue_command_ack(ui_data_bindings_t *bindings, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result);

static void ui_data_bindings_on_command_ack(void *callback_context, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result) {
    ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;
    if (!bindings || !request) return;
    /* Command request ids restart with every session: an ack for an earlier session is not this one's. */
    if (request->session_id != bindings->session_id) { ++bindings->late_command_acks; return; }
    (void)ui_data_bindings_enqueue_command_ack(bindings, request, accepted, result);
}

static bool ui_data_bindings_is_known_point(const char *point) {
    if (!point) return false;
    if (strcmp(point, "motor_speed") == 0) return true;
    return false;
}

/* A value is kept only when it has the point's declared type; NaN and infinities are rejected. */
static bool ui_data_bindings_value_ok(const char *point, const ui_data_value_t *value) {
    if (!point || !value) return false;
    if (value->type == UI_DATA_VALUE_NUMBER && !ui_data_number_is_finite(value->as.number)) return false;
    if (value->type == UI_DATA_VALUE_STRING && !value->as.string) return false;
    if (strcmp(point, "motor_speed") == 0) return value->type == UI_DATA_VALUE_NUMBER;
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

/* Kind of result a command's acknowledgement may carry (data_contract result_type; text by default). */
static bool ui_data_bindings_command_result_ok(const char *command, const ui_data_value_t *result) {
    if (!command || !result) return false;
    if (result->type == UI_DATA_VALUE_NUMBER && !ui_data_number_is_finite(result->as.number)) return false;
    return true;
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

static ui_data_point_text_t *ui_data_bindings_point_text(ui_data_bindings_t *bindings, const char *point) {
    if (!bindings || !point) return NULL;
    (void)bindings;
    return NULL;
}

static ui_data_write_text_t *ui_data_bindings_write_text(ui_data_bindings_t *bindings, const char *point) {
    if (!bindings || !point) return NULL;
    (void)bindings;
    return NULL;
}

static bool ui_data_bindings_accept_push(const ui_data_bindings_t *bindings, const char *point) {
    if (!bindings || !point) return false;
    if (strcmp(point, "motor_speed") == 0) return true;
    return false;
}

/* Only a string needs text_storage; numbers, booleans and colours are copied without it. */
static bool ui_data_value_copy(ui_data_value_t *destination, char *text_storage, size_t capacity, const ui_data_value_t *source) {
    if (!destination || !source) return false;
    if (source->type == UI_DATA_VALUE_STRING) {
        if (!text_storage || !source->as.string) return false;
        size_t length = 0;
        while (length < capacity && source->as.string[length] != '\0') ++length;
        if (length >= capacity) return false;
        /* A cached value applied again already lives in text_storage. */
        if (source->as.string != text_storage) memcpy(text_storage, source->as.string, length + 1u);
        *destination = *source;
        destination->as.string = text_storage;
        return true;
    }
    *destination = *source;
    return true;
}

static bool ui_data_value_equal(const ui_data_value_t *left, const ui_data_value_t *right) {
    if (!left || !right || left->type != right->type) return false;
    switch (left->type) {
        case UI_DATA_VALUE_NUMBER: return left->as.number == right->as.number;
        case UI_DATA_VALUE_BOOLEAN: return left->as.boolean == right->as.boolean;
        case UI_DATA_VALUE_COLOR: return left->as.color == right->as.color;
        case UI_DATA_VALUE_STRING: return left->as.string && right->as.string && strcmp(left->as.string, right->as.string) == 0;
        default: return false;
    }
}

/* A text point keeps at most one queued text change: a newer text replaces the one still waiting, as */
/* the latest value wins once both are processed. It takes the waiting one's place when no other event of */
/* the point lies between them; otherwise (a disconnection or a write acknowledgement) the waiting one is */
/* skipped and *older returns it, and the newer one is queued last with its text slot. The oldest event */
/* is left alone: it may be being processed. Returns true when event needs no queue entry of its own. */
static bool ui_data_bindings_replace_queued_text(ui_data_bindings_t *bindings, const ui_data_event_t *event, const ui_data_value_t *value, ui_data_event_t **older) {
    *older = NULL;
    if (event->kind != UI_DATA_EVENT_CHANGE) return false;
    bool passed = false;
    uint16_t index = bindings->event_head;
    while (index != bindings->event_tail) {
        index = (uint16_t)((index + UI_DATA_EVENT_QUEUE_CAPACITY - 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);
        if (index == bindings->event_tail) break;
        ui_data_event_t *queued = &bindings->events[index];
        if (queued->kind == UI_DATA_EVENT_SKIPPED || queued->point != event->point) continue;
        if (queued->kind != UI_DATA_EVENT_CHANGE || !queued->has_text) { passed = true; continue; }
        /* An older device sample than the waiting one would be ignored when processed: drop it now. */
        if (event->device_sequence && queued->device_sequence && event->device_sequence <= queued->device_sequence) return true;
        if (passed) { *older = queued; return false; }
        char *text = bindings->event_texts[queued->text_slot];
        ui_data_value_t copy;
        if (!ui_data_value_copy(&copy, text, sizeof(bindings->event_texts[queued->text_slot]), value)) return false;
        uint16_t slot = queued->text_slot;
        *queued = *event;
        queued->value = copy;
        queued->has_value = true;
        queued->has_text = true;
        queued->text_slot = slot;
        return true;
    }
    return false;
}

/* A free text slot, or -1. When take_ack is set and every slot is taken, the confirmed text of the oldest */
/* queued write acknowledgement (*owner) gives up its slot: the acknowledgement itself stays. */
static int ui_data_bindings_find_text_slot(ui_data_bindings_t *bindings, bool take_ack, ui_data_event_t **owner) {
    *owner = NULL;
    for (int slot = 0; slot < (int)UI_DATA_TEXT_EVENT_QUEUE_CAPACITY; ++slot) {
        if (!bindings->event_text_used[slot]) return slot;
    }
    if (!take_ack) return -1;
    uint16_t index = bindings->event_tail;
    while (index != bindings->event_head) {
        index = (uint16_t)((index + 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);
        if (index == bindings->event_head) break;
        ui_data_event_t *queued = &bindings->events[index];
        if (queued->kind == UI_DATA_EVENT_WRITE_ACK && queued->has_text) { *owner = queued; return queued->text_slot; }
    }
    return -1;
}

/* Events are processed in order. A string value is copied into a text slot, which the event holds until it */
/* is processed. UI_DATA_TEXT_EVENT_QUEUE_CAPACITY (by default text points + writable text points + 1) */
/* holds one queued text change per text point, the event being processed and one confirmed text per */
/* write in flight, and a text change may take an acknowledgement's slot, so a text change is never */
/* dropped for want of a slot. value may be dropped (value_optional) rather than the event when its text */
/* cannot be kept. */
static bool ui_data_bindings_enqueue(ui_data_bindings_t *bindings, ui_data_event_t *event, const ui_data_value_t *value, bool value_optional) {
    if (!bindings || !event) return false;
    uint16_t head = bindings->event_head;
    uint16_t next = (uint16_t)((head + 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);
    event->has_value = false;
    event->has_text = false;
    ui_data_event_t *owner = NULL;
    if (value && value->type == UI_DATA_VALUE_STRING && ui_data_bindings_replace_queued_text(bindings, event, value, &owner)) return true;
    if (next == bindings->event_tail) {
        ++bindings->dropped_events;
        return false;
    }
    if (value && value->type != UI_DATA_VALUE_STRING) {
        event->value = *value;
        event->has_value = true;
    }
    else if (value) {
        int slot = owner ? (int)owner->text_slot : ui_data_bindings_find_text_slot(bindings, !value_optional, &owner);
        if (slot < 0) {
            /* Only when UI_DATA_TEXT_EVENT_QUEUE_CAPACITY is set below text points + 1. */
            if (!value_optional) { ++bindings->dropped_events; return false; }
        }
        else if (!ui_data_value_copy(&event->value, bindings->event_texts[slot], sizeof(bindings->event_texts[slot]), value)) {
            /* Longer than UI_DATA_STRING_CAPACITY - 1 bytes. */
            ++bindings->rejected_values;
            if (!value_optional) return false;
        }
        else {
            event->has_value = true;
            event->has_text = true;
            event->text_slot = (uint16_t)slot;
            bindings->event_text_used[slot] = true;
            if (owner) {
                /* The slot changes hands: a skipped text change, or the confirmed text of an acknowledgement. */
                if (owner->kind == UI_DATA_EVENT_CHANGE) owner->kind = UI_DATA_EVENT_SKIPPED;
                owner->has_text = false;
                owner->has_value = false;
            }
        }
    }
    bindings->events[head] = *event;
    bindings->event_head = next;
    return true;
}

/* Acknowledgements are queued by request id; the drain hands the app the pending command. A text */
/* result longer than UI_DATA_COMMAND_RESULT_CAPACITY - 1 bytes is cut at a UTF-8 character boundary, */
/* and a result the command does not declare is left out: the acknowledgement itself is never dropped. */
static bool ui_data_bindings_enqueue_command_ack(ui_data_bindings_t *bindings, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result) {
    if (!bindings || !request) return false;
    uint16_t head = bindings->command_head;
    uint16_t next = (uint16_t)((head + 1u) % UI_DATA_COMMAND_QUEUE_CAPACITY);
    if (next == bindings->command_tail) {
        ++bindings->dropped_commands;
        return false;
    }
    ui_data_command_event_t *event = &bindings->command_events[head];
    memset(event, 0, sizeof(*event));
    event->session_id = request->session_id;
    event->command_request_id = request->command_request_id;
    event->accepted = accepted;
    if (result && !ui_data_bindings_command_result_ok(request->command, result)) {
        ++bindings->rejected_values;
    }
    else if (result && result->type == UI_DATA_VALUE_STRING) {
        if (result->as.string) {
            size_t length = 0u;
            while (length + 1u < sizeof(event->result_text) && result->as.string[length] != '\0') ++length;
            if (result->as.string[length] != '\0') while (length > 0u && ((unsigned char)result->as.string[length] & 0xC0u) == 0x80u) --length;
            memcpy(event->result_text, result->as.string, length);
            event->result_text[length] = '\0';
            event->result.type = UI_DATA_VALUE_STRING;
            event->result.as.string = event->result_text;
            event->has_result = true;
        }
    }
    else if (result) {
        event->result = *result;
        event->has_result = true;
    }
    bindings->command_head = next;
    return true;
}

static bool ui_data_bindings_remember(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source) {
    const char *canonical_point = ui_data_bindings_canonical_point(point);
    if (!bindings || !canonical_point || !value) return false;
    point = canonical_point;
    /* A wrong type or a NaN must not replace the last good value shown on every page. */
    if (!ui_data_bindings_value_ok(point, value)) { ++bindings->rejected_values; return false; }
    ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);
    if (source == UI_DATA_SOURCE_DATA && entry) {
        if (!ui_data_value_copy(&entry->data_value, entry->text ? entry->text->data_text : NULL, entry->text ? sizeof(entry->text->data_text) : 0u, value)) return false;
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
                entry->text = ui_data_bindings_point_text(bindings, point);
                entry->write_text = ui_data_bindings_write_text(bindings, point);
                break;
            }
        }
    }
    if (!entry) return false;
    if (entry->valid && source == UI_DATA_SOURCE_SESSION) {
        if (!ui_data_value_copy(&entry->previous_value, entry->write_text ? entry->write_text->previous_text : NULL, entry->write_text ? sizeof(entry->write_text->previous_text) : 0u, &entry->value)) return false;
        entry->previous_source = entry->source;
        entry->previous_pending = entry->pending_local;
        entry->has_previous = true;
    }
    if (!ui_data_value_copy(&entry->value, entry->text ? entry->text->value_text : NULL, entry->text ? sizeof(entry->text->value_text) : 0u, value)) return false;
    entry->point = point;
    entry->source = source;
    entry->sequence = ++bindings->sequence;
    entry->pending_local = source == UI_DATA_SOURCE_SESSION;
    if (source == UI_DATA_SOURCE_DATA) {
        if (!ui_data_value_copy(&entry->data_value, entry->text ? entry->text->data_text : NULL, entry->text ? sizeof(entry->text->data_text) : 0u, value)) return false;
        entry->has_data = true;
    }
    entry->valid = true;
    return true;
}

/* Shows value on the widgets of the active page bound to point; the cache is left as it is. */
static bool ui_data_bindings_show(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value) {
    (void)point;
    (void)value;
    if (!bindings->router || !ui_router_has_page(bindings->router)) return false;
    bool applied = false;
    bindings->applying = true;
    switch (ui_router_current_page(bindings->router)) {
        case UI_PAGE_ID_MAIN:
            {
                ui_page_main_t *page = ui_router_page_main(bindings->router);
                if (!page) break;
                if (value->type == UI_DATA_VALUE_NUMBER && strcmp(point, "motor_speed") == 0) applied = ui_page_main_set_value(page, UI_PAGE_MAIN_VALUE_SPEED_SLIDER_VALUE, ui_data_to_i32((value)->as.number)) || applied;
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
    return ui_data_bindings_show(bindings, entry->point, &entry->value);
}

bool ui_data_bindings_show_cached(ui_data_bindings_t *bindings, const char *point) {
    const char *canonical_point = ui_data_bindings_canonical_point(point);
    ui_data_binding_cache_entry_t *entry = bindings && canonical_point ? ui_data_bindings_find(bindings, canonical_point) : NULL;
    return entry && entry->valid && ui_data_bindings_show(bindings, entry->point, &entry->value);
}

static void ui_data_bindings_unsubscribe_page(ui_data_bindings_t *bindings) {
    if (!bindings || !bindings->port) return;
    (void)bindings;
}

static void ui_data_bindings_unsubscribe_active(ui_data_bindings_t *bindings) {
    if (!bindings || !bindings->port) return;
    ui_data_bindings_unsubscribe_page(bindings);
    if (bindings->port->unsubscribe_sample) {
        bindings->port->unsubscribe_sample(bindings->port->context, ui_data_bindings_on_sample, bindings);
    }
    if (bindings->port->unsubscribe_sample_point) bindings->port->unsubscribe_sample_point(bindings->port->context, "motor_speed", ui_data_bindings_on_sample, bindings);
    if (bindings->subscribed && bindings->port->unsubscribe) {
        bindings->port->unsubscribe(bindings->port->context, ui_data_bindings_on_change, bindings);
    }
    bindings->subscribed = false;
    bindings->sample_stream = false;
    bindings->session_points_subscribed = false;
}

static void ui_data_bindings_subscribe_if_active(ui_data_bindings_t *bindings) {
    if (!bindings || !bindings->port || !bindings->router || !ui_router_has_page(bindings->router)) return;
    const ui_data_port_t *port = bindings->port;
    (void)port;
    if (!bindings->session_points_subscribed && !bindings->sample_stream && !bindings->subscribed) {
        bool sample_subscribed = false;
        if (port->subscribe_sample_point) {
            sample_subscribed = port->subscribe_sample_point(port->context, "motor_speed", ui_data_bindings_on_sample, bindings) || sample_subscribed;
        }
        bindings->session_points_subscribed = sample_subscribed;
        if (!sample_subscribed && port->subscribe_sample) bindings->sample_stream = port->subscribe_sample(port->context, ui_data_bindings_on_sample, bindings);
        if (!sample_subscribed && !bindings->sample_stream && port->subscribe) bindings->subscribed = port->subscribe(port->context, ui_data_bindings_on_change, bindings);
    }
}

void ui_data_bindings_on_change(void *callback_context, const char *point, const ui_data_value_t *value) {
    ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;
    ui_data_event_t event = {0};
    event.kind = UI_DATA_EVENT_CHANGE;
    event.quality = UI_DATA_QUALITY_GOOD;
    event.connected = true;
    event.point = ui_data_bindings_canonical_point(point);
    if (!bindings || !event.point || !ui_data_bindings_accept_push(bindings, event.point)) return;
    if (!ui_data_bindings_value_ok(event.point, value)) { ++bindings->rejected_values; return; }
    (void)ui_data_bindings_enqueue(bindings, &event, value, false);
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
    /* A rejected sample changes neither the value nor its quality and timestamp. */
    if (sample->connected && !ui_data_bindings_value_ok(event.point, &sample->value)) { ++bindings->rejected_values; return; }
    (void)ui_data_bindings_enqueue(bindings, &event, sample->connected ? &sample->value : NULL, false);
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
        if (ui_data_value_copy(&entry->failed_value, entry->write_text ? entry->write_text->failed_text : NULL, entry->write_text ? sizeof(entry->write_text->failed_text) : 0u, failed)) entry->has_failed = true;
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
    /* The acknowledgement always closes its request; a confirmed value that cannot be kept is left out. */
    if (confirmed_value && !ui_data_bindings_value_ok(event.point, confirmed_value)) { ++bindings->rejected_values; confirmed_value = NULL; }
    (void)ui_data_bindings_enqueue(bindings, &event, confirmed_value, true);
}

void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms) {
    if (!bindings) return;
    bindings->now_ms = now_ms;
    ui_data_bindings_poll_active(bindings);
    while (bindings->event_tail != bindings->event_head) {
        uint16_t tail = bindings->event_tail;
        ui_data_event_t event = bindings->events[tail];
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
        else if (event.kind == UI_DATA_EVENT_WRITE_ACK) {
            ui_data_write_request_t request = { event.session_id, event.point_sequence, event.request_id, event.point, NULL };
            ui_data_bindings_apply_write_ack(bindings, &request, event.status, event.has_value ? &event.value : NULL);
        }
        if (event.has_text) bindings->event_text_used[event.text_slot] = false;
        bindings->event_tail = (uint16_t)((tail + 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);
    }
    while (bindings->command_tail != bindings->command_head) {
        uint16_t tail = bindings->command_tail;
        ui_data_command_event_t *event = &bindings->command_events[tail];
        /* One command gets at most one acknowledgement: an ack after the timeout already reported it, or for a */
        /* command of an earlier session, finds no pending command and is only counted. */
        ui_data_pending_command_t *pending = ui_data_bindings_find_pending_command(bindings, event->session_id, event->command_request_id);
        if (!pending) {
            ++bindings->late_command_acks;
        }
        else {
            if (bindings->command_ack) bindings->command_ack(bindings->command_ack_context, &pending->request, event->accepted, event->has_result ? &event->result : NULL);
            memset(pending, 0, sizeof(*pending));
        }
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
uint32_t ui_data_bindings_rejected_values(const ui_data_bindings_t *bindings) {
    return bindings ? bindings->rejected_values : 0u;
}
uint32_t ui_data_bindings_dropped_commands(const ui_data_bindings_t *bindings) {
    return bindings ? bindings->dropped_commands : 0u;
}
uint32_t ui_data_bindings_late_command_acks(const ui_data_bindings_t *bindings) {
    return bindings ? bindings->late_command_acks : 0u;
}

bool ui_data_bindings_write(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value) {
    if (!bindings || !point || !value || !ui_data_bindings_is_known_point(point) || !ui_data_bindings_can_write(point) || !bindings->port || (!bindings->port->write && !bindings->port->write_async)) return false;
    ui_data_binding_cache_entry_t *before = ui_data_bindings_find(bindings, point);
    /* The same value is already on its way to the device (nothing newer since): no second write. */
    if (before && before->write_pending && !before->has_queued && before->source == UI_DATA_SOURCE_SESSION && before->sequence == before->pending_point_sequence && ui_data_value_equal(&before->value, value)) return true;
    if (before && before->write_pending && bindings->port->write_async) {
        if (!ui_data_value_copy(&before->queued_value, before->write_text ? before->write_text->queued_text : NULL, before->write_text ? sizeof(before->write_text->queued_text) : 0u, value)) return false;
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
            if (!ui_data_value_copy(&entry->value, entry->text ? entry->text->value_text : NULL, entry->text ? sizeof(entry->text->value_text) : 0u, &previous_value)) return false;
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
    ui_data_bindings_unsubscribe_page(bindings);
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

lv_event_code_t ui_data_bindings_write_event(void) {
    static uint32_t code;
    if (!code) code = lv_event_register_id();
    return (lv_event_code_t)code;
}

void ui_data_bindings_write_widget(lv_obj_t *obj, lv_event_code_t trigger) {
    /* Only the data writers listen to this private event; the user's VALUE_CHANGED/READY actions do not run. */
    if (obj) lv_obj_send_event(obj, ui_data_bindings_write_event(), &trigger);
}

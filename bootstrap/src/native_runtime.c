/* Cappu M0 fixture runtime: host tickets, diagnostics and outcome reporting.
 * Source functions and branches are emitted separately as direct C code. */
#include <stdio.h>
#include <stddef.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

typedef struct {
    const char *type_name;
    const char *caps_json;
    unsigned held;
    unsigned char initial[CP_CAP_STORAGE], active[CP_CAP_STORAGE], spent[CP_CAP_STORAGE];
} cp_record;

typedef struct { size_t resource, capability; } cp_cap_event;

typedef struct {
    const char *source;
    const char *choices;
    size_t choices_used, fuel, cleanup_depth, call_depth;
    cp_record *issued;
    size_t *consumed;
    size_t count, capacity, consumed_count;
    cp_cap_event *cap_events;
    size_t cap_event_count, cap_event_capacity;
} cp_context;

_Noreturn void cp_fail(cp_context *ctx, size_t line, size_t column,
                       const char *code, const char *message) {
    fprintf(stderr, "%s:%zu:%zu: error[%s]: %s\n",
            ctx->source, line, column, code, message);
    exit(3);
}

void cp_tick(cp_context *ctx, size_t line, size_t column) {
    if (ctx->fuel == 0) cp_fail(ctx, line, column, "E4004", "execution fuel exhausted");
    --ctx->fuel;
}

int cp_choice(cp_context *ctx, size_t line, size_t column) {
    char choice = ctx->choices[ctx->choices_used];
    if (!choice) cp_fail(ctx, line, column, "E4002",
        "missing issue choice; pass --choices with one 0/1 bit per optional acquisition");
    ++ctx->choices_used;
    return choice == '1';
}

size_t cp_issue(cp_context *ctx, const char *name, const char *caps,
                const unsigned char *initial) {
    if (ctx->count == ctx->capacity) {
        size_t capacity = ctx->capacity ? ctx->capacity * 2 : 16;
        if (capacity <= ctx->capacity || capacity > SIZE_MAX / sizeof(cp_record)
            || capacity > SIZE_MAX / sizeof(size_t))
            cp_fail(ctx, 1, 1, "E4005", "resource ledger capacity exceeded");
        cp_record *issued = (cp_record *)realloc(ctx->issued, capacity * sizeof(cp_record));
        if (!issued) cp_fail(ctx, 1, 1, "E4005", "resource ledger allocation failed");
        ctx->issued = issued;
        size_t *consumed = (size_t *)realloc(ctx->consumed, capacity * sizeof(size_t));
        if (!consumed) cp_fail(ctx, 1, 1, "E4005", "resource ledger allocation failed");
        ctx->consumed = consumed;
        ctx->capacity = capacity;
    }
    size_t id = ctx->count++;
    ctx->issued[id] = (cp_record){.type_name = name, .caps_json = caps};
    memcpy(ctx->issued[id].initial, initial, CP_CAP_STORAGE);
    memcpy(ctx->issued[id].active, initial, CP_CAP_STORAGE);
    return id;
}

/* Capability indices are generated in lexical order, with no fixed bit limit. */
int cp_has_active(const cp_record *record) {
    for (size_t k = 0; k != CP_CAP_COUNT; ++k)
        if (record->active[k]) return 1;
    return 0;
}

void cp_require_caps(cp_context *ctx, size_t id, const char *name,
                     const unsigned char *caps, size_t line, size_t column) {
    if (id >= ctx->count || strcmp(ctx->issued[id].type_name, name) != 0
        || memcmp(ctx->issued[id].active, caps, CP_CAP_STORAGE) != 0)
        cp_fail(ctx, line, column, "E4003", "resource has the wrong active capabilities");
}

void cp_require_borrowed_caps(cp_context *ctx, size_t id, const char *name,
                              const unsigned char *caps, size_t line, size_t column) {
    if (id >= ctx->count || strcmp(ctx->issued[id].type_name, name) != 0)
        cp_fail(ctx, line, column, "E4003", "borrowed resource has the wrong identity or class");
    for (size_t k = 0; k != CP_CAP_COUNT; ++k)
        if (caps[k] && !ctx->issued[id].active[k])
            cp_fail(ctx, line, column, "E4003", "borrowed resource lacks a required capability");
}

void cp_require_reference(cp_context *ctx, const void *actual, const void *expected,
                          size_t line, size_t column) {
    if (actual != expected)
        cp_fail(ctx, line, column, "E4003", "returned reference violates public source path");
}

void cp_consume(cp_context *ctx, size_t id, const unsigned char *caps,
                size_t line, size_t column) {
    if (id >= ctx->count)
        cp_fail(ctx, line, column, "E4003", "invalid resource");
    cp_record *record = &ctx->issued[id];
    size_t count = 0;
    for (size_t k = 0; k != CP_CAP_COUNT; ++k) {
        if (!caps[k]) continue;
        if (!record->active[k] || record->spent[k])
            cp_fail(ctx, line, column, "E4003", "capability was absent or consumed twice");
        ++count;
    }
    if (!count) cp_fail(ctx, line, column, "E4003", "empty capability consumption");
    if (count > SIZE_MAX - ctx->cap_event_count)
        cp_fail(ctx, line, column, "E4005", "capability ledger capacity exceeded");
    size_t needed = ctx->cap_event_count + count;
    if (needed > ctx->cap_event_capacity) {
        size_t capacity = ctx->cap_event_capacity ? ctx->cap_event_capacity : 16;
        while (capacity < needed) {
            if (capacity > SIZE_MAX / 2) { capacity = needed; break; }
            capacity *= 2;
        }
        if (capacity > SIZE_MAX / sizeof(cp_cap_event))
            cp_fail(ctx, line, column, "E4005", "capability ledger capacity exceeded");
        cp_cap_event *events = (cp_cap_event *)realloc(ctx->cap_events,
                                                     capacity * sizeof(cp_cap_event));
        if (!events) cp_fail(ctx, line, column, "E4005", "capability ledger allocation failed");
        ctx->cap_events = events;
        ctx->cap_event_capacity = capacity;
    }
    for (size_t k = 0; k != CP_CAP_COUNT; ++k) {
        if (!caps[k]) continue;
        record->active[k] = 0;
        record->spent[k] = 1;
        ctx->cap_events[ctx->cap_event_count++] = (cp_cap_event){id, k};
    }
    if (!cp_has_active(record))
        ctx->consumed[ctx->consumed_count++] = id;
}

void cp_hold(cp_context *ctx, size_t id) {
    if (id >= ctx->count)
        cp_fail(ctx, 1, 1, "E4003", "invalid returned resource");
    /* A capless opaque shell carries no linear obligation. */
    if (!cp_has_active(&ctx->issued[id])) return;
    if (ctx->issued[id].held)
        cp_fail(ctx, 1, 1, "E4003", "returned resource does not have a unique owner");
    ctx->issued[id].held = 1;
}

void cp_require_consumed(cp_context *ctx, size_t id, const unsigned char *caps,
                         size_t line, size_t column) {
    if (id >= ctx->count)
        cp_fail(ctx, line, column, "E4003", "invalid resource in consumption contract");
    for (size_t k = 0; k != CP_CAP_COUNT; ++k)
        if (caps[k] && !ctx->issued[id].spent[k])
            cp_fail(ctx, line, column, "E4003", "owned input consumption contract was not fulfilled");
}

void cp_require_preserved(cp_context *ctx, size_t expected, size_t actual,
                         const char *name, const unsigned char *caps,
                         size_t line, size_t column) {
    if (expected != actual)
        cp_fail(ctx, line, column, "E4003", "owned input identity was not preserved at its declared output location");
    cp_require_caps(ctx, actual, name, caps, line, column);
}

void cp_validate(cp_context *ctx) {
    for (size_t i = 0; i < ctx->count; ++i) {
        const cp_record *record = &ctx->issued[i];
        for (size_t k = 0; k != CP_CAP_COUNT; ++k)
            if (record->initial[k] != record->active[k] * record->held + record->spent[k])
                cp_fail(ctx, 1, 1, "E4003", "capability ledger contains an outstanding obligation");
    }
}

void cp_outcome_tail(cp_context *ctx) {
    fputs(",\"issued\":[", stdout);
    for (size_t i = 0; i < ctx->count; ++i) {
        if (i) putchar(',');
        printf("{\"id\":%zu,\"type\":\"%s\",\"capabilities\":%s}",
               i, ctx->issued[i].type_name, ctx->issued[i].caps_json);
    }
    fputs("],\"consumed\":[", stdout);
    for (size_t i = 0; i < ctx->consumed_count; ++i) {
        if (i) fputs(", ", stdout);
        printf("%zu", ctx->consumed[i]);
    }
    fputs("],\"capabilities_consumed\":[", stdout);
    for (size_t i = 0; i < ctx->cap_event_count; ++i) {
        if (i) putchar(',');
        cp_cap_event event = ctx->cap_events[i];
        printf("{\"resource\":%zu,\"capability\":\"%s\"}",
               event.resource, cp_cap_names[event.capability]);
    }
    printf("],\"choices_used\":%zu}\n", ctx->choices_used);
    free(ctx->issued);
    free(ctx->consumed);
    free(ctx->cap_events);
}

_Noreturn void cp_usage(const char *message) {
    fprintf(stderr, "cappu native: %s\nUsage: program [--choices 01...] [--fuel N]\n", message);
    exit(2);
}

void cp_arguments(cp_context *ctx, int argc, char **argv) {
    for (int i = 1; i < argc; i += 2) {
        if (i + 1 >= argc) cp_usage("missing option value");
        const char *value = argv[i + 1];
        if (strcmp(argv[i], "--choices") == 0) {
            for (const char *p = value; *p; ++p)
                if (*p != '0' && *p != '1') cp_usage("--choices accepts only 0 and 1");
            ctx->choices = value;
        } else if (strcmp(argv[i], "--fuel") == 0) {
            if (!*value) cp_usage("--fuel needs a nonnegative integer");
            size_t fuel = 0;
            for (const char *p = value; *p; ++p) {
                if (*p < '0' || *p > '9' || fuel > (SIZE_MAX - (size_t)(*p - '0')) / 10)
                    cp_usage("--fuel needs a nonnegative integer");
                fuel = fuel * 10 + (size_t)(*p - '0');
            }
            ctx->fuel = fuel;
        } else cp_usage("unknown option");
    }
}

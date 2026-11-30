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
    unsigned consumed;
} cp_record;

typedef struct {
    const char *source;
    const char *choices;
    size_t choices_used, fuel;
    cp_record *issued;
    size_t *consumed;
    size_t count, capacity, consumed_count;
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

size_t cp_issue(cp_context *ctx, const char *name, const char *caps) {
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
    ctx->issued[id] = (cp_record){name, caps, 0, 0};
    return id;
}

void cp_consume(cp_context *ctx, size_t id, size_t line, size_t column) {
    if (id >= ctx->count || ctx->issued[id].consumed)
        cp_fail(ctx, line, column, "E4003", "invalid or already consumed resource");
    ctx->issued[id].consumed = 1;
    ctx->consumed[ctx->consumed_count++] = id;
}

void cp_hold(cp_context *ctx, size_t id) {
    if (id >= ctx->count || ctx->issued[id].consumed || ctx->issued[id].held)
        cp_fail(ctx, 1, 1, "E4003", "returned resource does not have a unique owner");
    ctx->issued[id].held = 1;
}

void cp_require_consumed(cp_context *ctx, size_t id, size_t line, size_t column) {
    if (id >= ctx->count || !ctx->issued[id].consumed)
        cp_fail(ctx, line, column, "E4003", "owned input consumption contract was not fulfilled");
}

void cp_require_preserved(cp_context *ctx, size_t expected, size_t actual,
                         size_t line, size_t column) {
    if (expected != actual || expected >= ctx->count || ctx->issued[expected].consumed)
        cp_fail(ctx, line, column, "E4003", "owned input identity was not preserved in the return value");
}

void cp_validate(cp_context *ctx) {
    for (size_t i = 0; i < ctx->count; ++i) {
        if (ctx->issued[i].held + ctx->issued[i].consumed != 1)
            cp_fail(ctx, 1, 1, "E4003", "resource ledger contains an outstanding obligation");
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
    printf("],\"choices_used\":%zu}\n", ctx->choices_used);
    free(ctx->issued);
    free(ctx->consumed);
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

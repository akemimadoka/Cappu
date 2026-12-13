typedef struct cap_frame { struct cap_frame *parent; cap_value values[]; } cap_frame;
static cap_frame *cap_stack;
static unsigned cap_depth;
static uint64_t cap_fuel = UINT64_C(100000);
static _Noreturn void cap_fail(unsigned code, size_t at, const char *message) {
    size_t line = 1, column = 1;
    for (size_t i = 0; i < at && i < cap_source_length; ++i) {
        unsigned char b = cap_source[i];
        if (b == 10) { ++line; column = 1; }
        else if ((b & 192u) != 128u) { ++column; }
    }
    while (cap_stack) {
        cap_frame *p = cap_stack->parent;
        free(cap_stack); cap_stack = p;
    }
    fprintf(stderr, "input:%zu:%zu: error[E%04u]: %s\n", line, column, code, message);
    exit(3);
}
static _Noreturn void cap_trap(unsigned code, size_t at) {
    cap_fail(code, at, code == 4010 ? "integer domain error" : "execution resource limit");
}
static inline void cap_step(size_t at) {
    if (!cap_fuel) cap_trap(4004, at);
    --cap_fuel;
}
static cap_frame *cap_enter(size_t count, size_t at) {
    if (cap_depth >= 128 || count > (SIZE_MAX - sizeof(cap_frame)) / sizeof(cap_value))
        cap_trap(4004, at);
    cap_frame *f = calloc(1, sizeof(cap_frame) + count * sizeof(cap_value));
    if (!f) cap_trap(4004, at);
    f->parent = cap_stack; cap_stack = f; ++cap_depth;
    return f;
}
static void cap_leave(cap_frame *f) {
    cap_stack = f->parent; --cap_depth; free(f);
}
static inline int32_t cap_i32(unsigned op, int32_t a, int32_t b, size_t at) {
    int64_t value;
    if (op == 1) value = (int64_t)a + b;
    else if (op == 2) value = (int64_t)a - b;
    else if (op == 3) value = (int64_t)a * b;
    else {
        if (b == 0 || (a == INT32_MIN && b == -1)) cap_trap(4010, at);
        if (op == 4) value = a / b;
        else if (op == 5) value = a % b;
        else cap_trap(4004, at);
    }
    if (value < INT32_MIN || value > INT32_MAX) cap_trap(4010, at);
    return (int32_t)value;
}
static inline uint64_t cap_unsigned(unsigned op, uint64_t a, uint64_t b, uint64_t limit, size_t at) {
    if (op == 1) { if (a > limit - b) cap_trap(4010, at); return a + b; }
    if (op == 2) { if (a < b) cap_trap(4010, at); return a - b; }
    if (op == 3) { if (b && a > limit / b) cap_trap(4010, at); return a * b; }
    if (op == 4 || op == 5) {
        if (!b) cap_trap(4010, at);
        return op == 4 ? a / b : a % b;
    }
    cap_trap(4004, at);
}
/* Results and diagnostics are byte streams: keep LF unchanged on Windows,
   as the Stage 0 runtime does when it writes stdout / stderr. */
static void cap_binary_stdio(void) {
#ifdef _WIN32
    int out = _fileno(stdout), err = _fileno(stderr);
    if (out >= 0) (void)_setmode(out, _O_BINARY);
    if (err >= 0) (void)_setmode(err, _O_BINARY);
#endif
}
static int cap_configure(int argc, char **argv) {
    cap_binary_stdio();
    if (argc == 1) return 0;
    if (argc != 3 || strcmp(argv[1], "--fuel") != 0 || !argv[2][0]) return 2;
    uint64_t n = 0;
    for (const unsigned char *p = (const unsigned char *)argv[2]; *p; ++p) {
        if (*p < 48 || *p > 57) return 2;
        unsigned digit = *p - 48;
        if (n > (UINT64_MAX - digit) / 10) return 2;
        n = n * 10 + digit;
    }
    cap_fuel = n; return 0;
}
static inline void cap_print_i32(int32_t value) {
    printf("{\"status\":\"returned\",\"value\":%" PRId32 ",\"issued\":[],\"consumed\":[],\"capabilities_consumed\":[],\"choices_used\":0}\n", value);
}
static inline void cap_print_uint(uint64_t value) {
    printf("{\"status\":\"returned\",\"value\":%" PRIu64 ",\"issued\":[],\"consumed\":[],\"capabilities_consumed\":[],\"choices_used\":0}\n", value);
}
static inline void cap_print_bool(bool value) {
    printf("{\"status\":\"returned\",\"value\":%s,\"issued\":[],\"consumed\":[],\"capabilities_consumed\":[],\"choices_used\":0}\n", value ? "true" : "false");
}
static inline void cap_print_void(void) {
    puts("{\"status\":\"returned\",\"value\":null,\"issued\":[],\"consumed\":[],\"capabilities_consumed\":[],\"choices_used\":0}");
}

/* Checked scalar operations. No signed C overflow or invalid division is evaluated. */
#include <inttypes.h>
#include <limits.h>

_Noreturn void cp_scalar_trap(cp_context *ctx, size_t line, size_t column) {
    cp_fail(ctx, line, column, "E4010", "integer operation is outside its defined domain");
}

int32_t cp_i32_add(cp_context *ctx, int32_t a, int32_t b, size_t line, size_t column) {
    int64_t value = (int64_t)a + (int64_t)b;
    if (value < INT32_MIN || value > INT32_MAX) cp_scalar_trap(ctx, line, column);
    return (int32_t)value;
}
int32_t cp_i32_sub(cp_context *ctx, int32_t a, int32_t b, size_t line, size_t column) {
    int64_t value = (int64_t)a - (int64_t)b;
    if (value < INT32_MIN || value > INT32_MAX) cp_scalar_trap(ctx, line, column);
    return (int32_t)value;
}
int32_t cp_i32_mul(cp_context *ctx, int32_t a, int32_t b, size_t line, size_t column) {
    int64_t value = (int64_t)a * (int64_t)b;
    if (value < INT32_MIN || value > INT32_MAX) cp_scalar_trap(ctx, line, column);
    return (int32_t)value;
}
int32_t cp_i32_div(cp_context *ctx, int32_t a, int32_t b, size_t line, size_t column) {
    if (b == 0 || (a == INT32_MIN && b == -1)) cp_scalar_trap(ctx, line, column);
    return a / b;
}
int32_t cp_i32_rem(cp_context *ctx, int32_t a, int32_t b, size_t line, size_t column) {
    if (b == 0 || (a == INT32_MIN && b == -1)) cp_scalar_trap(ctx, line, column);
    return a % b;
}
int32_t cp_i32_neg(cp_context *ctx, int32_t value, size_t line, size_t column) {
    if (value == INT32_MIN) cp_scalar_trap(ctx, line, column);
    return -value;
}

uint8_t cp_u8_add(cp_context *ctx, uint8_t a, uint8_t b, size_t line, size_t column) {
    unsigned int value = (unsigned int)a + b;
    if (value > UINT8_MAX) cp_scalar_trap(ctx, line, column);
    return (uint8_t)value;
}
uint8_t cp_u8_sub(cp_context *ctx, uint8_t a, uint8_t b, size_t line, size_t column) {
    if (a < b) cp_scalar_trap(ctx, line, column);
    return a - b;
}
uint8_t cp_u8_mul(cp_context *ctx, uint8_t a, uint8_t b, size_t line, size_t column) {
    unsigned int value = (unsigned int)a * b;
    if (value > UINT8_MAX) cp_scalar_trap(ctx, line, column);
    return (uint8_t)value;
}
uint8_t cp_u8_div(cp_context *ctx, uint8_t a, uint8_t b, size_t line, size_t column) {
    if (!b) cp_scalar_trap(ctx, line, column);
    return a / b;
}
uint8_t cp_u8_rem(cp_context *ctx, uint8_t a, uint8_t b, size_t line, size_t column) {
    if (!b) cp_scalar_trap(ctx, line, column);
    return a % b;
}

uint32_t cp_u32_add(cp_context *ctx, uint32_t a, uint32_t b, size_t line, size_t column) {
    uint64_t value = (uint64_t)a + (uint64_t)b;
    if (value > UINT32_MAX) cp_scalar_trap(ctx, line, column);
    return (uint32_t)value;
}
uint32_t cp_u32_sub(cp_context *ctx, uint32_t a, uint32_t b, size_t line, size_t column) {
    if (a < b) cp_scalar_trap(ctx, line, column);
    return a - b;
}
uint32_t cp_u32_mul(cp_context *ctx, uint32_t a, uint32_t b, size_t line, size_t column) {
    uint64_t value = (uint64_t)a * (uint64_t)b;
    if (value > UINT32_MAX) cp_scalar_trap(ctx, line, column);
    return (uint32_t)value;
}
uint32_t cp_u32_div(cp_context *ctx, uint32_t a, uint32_t b, size_t line, size_t column) {
    if (b == 0) cp_scalar_trap(ctx, line, column);
    return a / b;
}
uint32_t cp_u32_rem(cp_context *ctx, uint32_t a, uint32_t b, size_t line, size_t column) {
    if (b == 0) cp_scalar_trap(ctx, line, column);
    return a % b;
}

size_t cp_usize_add(cp_context *ctx, size_t a, size_t b, size_t line, size_t column) {
    if (a > SIZE_MAX - b) cp_scalar_trap(ctx, line, column);
    return a + b;
}
size_t cp_usize_sub(cp_context *ctx, size_t a, size_t b, size_t line, size_t column) {
    if (a < b) cp_scalar_trap(ctx, line, column);
    return a - b;
}
size_t cp_usize_mul(cp_context *ctx, size_t a, size_t b, size_t line, size_t column) {
    if (b && a > SIZE_MAX / b) cp_scalar_trap(ctx, line, column);
    return a * b;
}
size_t cp_usize_div(cp_context *ctx, size_t a, size_t b, size_t line, size_t column) {
    if (!b) cp_scalar_trap(ctx, line, column);
    return a / b;
}
size_t cp_usize_rem(cp_context *ctx, size_t a, size_t b, size_t line, size_t column) {
    if (!b) cp_scalar_trap(ctx, line, column);
    return a % b;
}

typedef struct { const uint8_t *p; uint64_t n; } cap_slice;
typedef union { int32_t i; bool b; uint8_t u8; uint32_t u32; uint64_t z; cap_slice s; const uint8_t *r; } cap_value;

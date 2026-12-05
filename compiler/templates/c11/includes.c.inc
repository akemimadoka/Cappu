#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>
#include <limits.h>
_Static_assert(CHAR_BIT == 8 && sizeof(size_t) == 8, "Cappu scalar target requires an eight-bit byte and 64-bit size_t");
typedef union { int32_t i; bool b; uint8_t u8; uint32_t u32; uint64_t z; } cap_value;

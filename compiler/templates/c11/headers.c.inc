#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>
#include <limits.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
_Static_assert(CHAR_BIT == 8 && sizeof(size_t) == 8, "Cappu scalar target requires an eight-bit byte and 64-bit size_t");

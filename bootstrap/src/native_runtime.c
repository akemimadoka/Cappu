/* Cappu M0 fixture runtime: host tickets, diagnostics and outcome reporting.
 * Source functions and branches are emitted separately as direct C code. */
#include <stdio.h>
#include <stddef.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <fcntl.h>
#include <io.h>
#include <sys/stat.h>
#else
#include <signal.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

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
    const char *input_path, *output_path;
    char **prog_argv;
    int prog_argc;
#ifdef _WIN32
    char **win_argv;
    int win_argc;
#endif
    size_t choices_used, fuel, cleanup_depth, call_depth;
    size_t heap_live, heap_budget;
    int heap_limited, trace_heap;
    uint8_t exit_status;
    cp_record *issued;
    size_t *consumed;
    size_t count, capacity, consumed_count;
    cp_cap_event *cap_events;
    size_t cap_event_count, cap_event_capacity;
} cp_context;

void cp_source_at(const char **source, size_t *line);

_Noreturn void cp_fail(cp_context *ctx, size_t line, size_t column,
                       const char *code, const char *message) {
    const char *source = ctx->source;
    cp_source_at(&source, &line);
    fprintf(stderr, "%s:%zu:%zu: error[%s]: %s\n",
            source, line, column, code, message);
    exit(3);
}

void cp_tick(cp_context *ctx, size_t line, size_t column) {
    if (ctx->fuel == 0) cp_fail(ctx, line, column, "E4004", "execution fuel exhausted");
    --ctx->fuel;
}

/* Generated typed heap slots own this allocation. Zero storage uses a
 * distinguished non-null value that is never passed to malloc or free. */
void *cp_heap_reserve(cp_context *ctx, size_t size, size_t align) {
    if (size == 0) {
        ++ctx->heap_live;
        return ctx;
    }
    void *address = NULL;
    if (size <= PTRDIFF_MAX && align <= _Alignof(max_align_t) &&
        (!ctx->heap_limited || ctx->heap_budget != 0))
        address = malloc(size);
    if (!address) {
        if (ctx->trace_heap) fprintf(stderr, "heap[failed:%zu:%zu]\n", size, align);
        return NULL;
    }
    if (ctx->heap_limited) --ctx->heap_budget;
    ++ctx->heap_live;
    if (ctx->trace_heap) fprintf(stderr, "heap[allocated:%zu:%zu]\n", size, align);
    return address;
}

void cp_heap_release(cp_context *ctx, void *address, size_t line, size_t column) {
    if (!address || ctx->heap_live == 0)
        cp_fail(ctx, line, column, "E4003", "invalid heap release");
    --ctx->heap_live;
    if (address != (void *)ctx) {
        free(address);
        if (ctx->trace_heap) fputs("heap[released]\n", stderr);
    }
}

typedef struct { void *data; size_t len, cap; } cp_vector;
typedef struct { void *data; size_t size, align; } cp_block;
/* D056 unit 2a: an inline region owner. Its chunks form a singly linked list,
 * newest first, each chunk starting with the next pointer. */
typedef struct { void *chunks; } cp_arena;

/* Destroying or resetting a region frees every chunk, newest first. */
void cp_arena_release(cp_context *ctx, cp_arena *arena, size_t line, size_t column) {
    void *chunk = arena->chunks;
    arena->chunks = NULL;
    while (chunk) {
        void *next = *(void **)chunk;
        cp_heap_release(ctx, chunk, line, column);
        chunk = next;
    }
}

int cp_layout_valid(size_t size, size_t align) {
    return align >= 1 && (align & (align - 1)) == 0 &&
           size <= (size_t)PTRDIFF_MAX - (align - 1);
}

/* Over-allocated aligned block storage for arbitrary power-of-two alignments:
 * stores the original malloc pointer in the word immediately preceding the
 * aligned address, keeping cp_block at 3*sizeof(size_t) and portable across
 * C11 platforms (including Windows MSVC/MinGW without C11 aligned_alloc). */
static void *cp_aligned_alloc(cp_context *ctx, size_t size, size_t align) {
    if (size == 0) return (void *)(uintptr_t)align;
    void *aligned = NULL;
    if (cp_layout_valid(size, align) &&
        (!ctx->heap_limited || ctx->heap_budget != 0)) {
        size_t extra = (align - 1) + sizeof(void *);
        if (size <= SIZE_MAX - extra) {
            void *raw = malloc(size + extra);
            if (raw) {
                uintptr_t base = (uintptr_t)raw + sizeof(void *);
                uintptr_t mask = (uintptr_t)(align - 1);
                uintptr_t addr = (base + mask) & ~mask;
                ((void **)addr)[-1] = raw;
                aligned = (void *)addr;
            }
        }
    }
    if (!aligned) {
        if (ctx->trace_heap) fprintf(stderr, "heap[failed:%zu:%zu]\n", size, align);
        return NULL;
    }
    if (ctx->heap_limited) --ctx->heap_budget;
    ++ctx->heap_live;
    if (ctx->trace_heap) fprintf(stderr, "heap[allocated:%zu:%zu]\n", size, align);
    return aligned;
}

static void cp_aligned_free(cp_context *ctx, void *aligned, size_t line, size_t column) {
    if (!aligned || ctx->heap_live == 0)
        cp_fail(ctx, line, column, "E4003", "invalid heap release");
    --ctx->heap_live;
    void *raw = ((void **)aligned)[-1];
    free(raw);
    if (ctx->trace_heap) fputs("heap[released]\n", stderr);
}

int cp_block_alloc(cp_context *ctx, size_t size, size_t align, cp_block *out) {
    if (!cp_layout_valid(size, align)) return 2;
    if (size == 0) {
        out->data = (void *)(uintptr_t)align;
        out->size = 0;
        out->align = align;
        return 0;
    }
    void *data = cp_aligned_alloc(ctx, size, align);
    if (!data) return 1;
    out->data = data;
    out->size = size;
    out->align = align;
    return 0;
}

uint8_t cp_block_try_grow(cp_context *ctx, cp_block *block, size_t new_size,
                          size_t new_align, size_t line, size_t column) {
    if (!cp_layout_valid(new_size, new_align)) return 2;
    if (block->size == 0 && new_size == 0) {
        block->data = (void *)(uintptr_t)new_align;
        block->align = new_align;
        return 0;
    }
    if (new_size == 0) {
        cp_aligned_free(ctx, block->data, line, column);
        block->data = (void *)(uintptr_t)new_align;
        block->size = 0;
        block->align = new_align;
        return 0;
    }
    void *data = cp_aligned_alloc(ctx, new_size, new_align);
    if (!data) return 1;
    if (block->size > 0) {
        size_t keep = block->size < new_size ? block->size : new_size;
        memcpy(data, block->data, keep);
        cp_aligned_free(ctx, block->data, line, column);
    }
    block->data = data;
    block->size = new_size;
    block->align = new_align;
    return 0;
}

void cp_block_dealloc(cp_context *ctx, cp_block block, size_t line, size_t column) {
    if (block.size == 0) return;
    cp_aligned_free(ctx, block.data, line, column);
}

int cp_vec_grow(cp_context *ctx, cp_vector *vector, size_t size, size_t align,
                size_t line, size_t column) {
    if (vector->len < vector->cap) return 1;
    size_t maximum = size ? (size_t)PTRDIFF_MAX / size : SIZE_MAX;
    if (vector->cap >= maximum) return 0;
    size_t capacity = vector->cap > maximum / 2 ? maximum : vector->cap * 2;
    if (capacity == 0) capacity = 1;
    if (size) {
        void *data = cp_heap_reserve(ctx, capacity * size, align);
        if (!data) return 0;
        if (vector->data) {
            memcpy(data, vector->data, vector->len * size);
            cp_heap_release(ctx, vector->data, line, column);
        }
        vector->data = data;
    }
    vector->cap = capacity;
    return 1;
}

/* D056 unit 2b: Vec<T, ArenaHandle<@r>> keeps the Global vector prefix and
 * adds the handle. Its storage is region chunks, so growth never releases. */
typedef struct { void *data; size_t len, cap; cp_arena *arena; } cp_arena_vector;

/* A chunk is a max-aligned header holding the next pointer, then the payload.
 * Budget and trace events describe the payload request, as on the VM. */
static void *cp_arena_chunk(cp_context *ctx, cp_arena *arena, size_t size, size_t align) {
    size_t header = sizeof(void *) > _Alignof(max_align_t) ? sizeof(void *) : _Alignof(max_align_t);
    void *chunk = NULL;
    if (size <= PTRDIFF_MAX - header && align <= _Alignof(max_align_t) &&
        (!ctx->heap_limited || ctx->heap_budget != 0))
        chunk = malloc(header + size);
    if (!chunk) {
        if (ctx->trace_heap) fprintf(stderr, "heap[failed:%zu:%zu]\n", size, align);
        return NULL;
    }
    if (ctx->heap_limited) --ctx->heap_budget;
    ++ctx->heap_live;
    if (ctx->trace_heap) fprintf(stderr, "heap[allocated:%zu:%zu]\n", size, align);
    *(void **)chunk = arena->chunks;
    arena->chunks = chunk;
    return (char *)chunk + header;
}

int cp_arena_vec_grow(cp_context *ctx, cp_arena_vector *vector, size_t size, size_t align,
                      size_t line, size_t column) {
    (void)line;
    (void)column;
    if (vector->len < vector->cap) return 1;
    size_t maximum = size ? (size_t)PTRDIFF_MAX / size : SIZE_MAX;
    if (vector->cap >= maximum) return 0;
    size_t capacity = vector->cap > maximum / 2 ? maximum : vector->cap * 2;
    if (capacity == 0) capacity = 1;
    if (size) {
        void *data = cp_arena_chunk(ctx, vector->arena, capacity * size, align);
        if (!data) return 0;
        if (vector->data) memcpy(data, vector->data, vector->len * size);
        vector->data = data;
    }
    vector->cap = capacity;
    return 1;
}

#ifdef _WIN32
static wchar_t *cp_utf8_to_wide(const char *utf8) {
    int needed = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, utf8, -1, NULL, 0);
    if (needed <= 0) return NULL;
    wchar_t *wide = (wchar_t *)malloc((size_t)needed * sizeof(wchar_t));
    if (!wide) return NULL;
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, utf8, -1, wide, needed) <= 0) {
        free(wide);
        return NULL;
    }
    return wide;
}

static wchar_t *cp_utf8_to_wide_path(const char *utf8) {
    wchar_t *raw = cp_utf8_to_wide(utf8);
    if (!raw) return NULL;
    if (raw[0] == L'\\' && raw[1] == L'\\' && (raw[2] == L'?' || raw[2] == L'.') && raw[3] == L'\\') {
        return raw;
    }
    DWORD full_len = GetFullPathNameW(raw, 0, NULL, NULL);
    if (full_len == 0 || full_len < 248) {
        return raw;
    }
    wchar_t *full = (wchar_t *)malloc((size_t)full_len * sizeof(wchar_t));
    if (!full) {
        free(raw);
        return NULL;
    }
    DWORD written = GetFullPathNameW(raw, full_len, full, NULL);
    free(raw);
    if (written == 0 || written >= full_len) {
        free(full);
        return NULL;
    }
    if (full[0] == L'\\' && full[1] == L'\\') {
        /* UNC path \\server\share\... -> \\?\UNC\server\share\... */
        size_t rest_len = wcslen(full + 2);
        wchar_t *ext = (wchar_t *)malloc((8 + rest_len + 1) * sizeof(wchar_t));
        if (!ext) { free(full); return NULL; }
        memcpy(ext, L"\\\\?\\UNC\\", 8 * sizeof(wchar_t));
        memcpy(ext + 8, full + 2, (rest_len + 1) * sizeof(wchar_t));
        free(full);
        return ext;
    }
    size_t len = wcslen(full);
    wchar_t *ext = (wchar_t *)malloc((4 + len + 1) * sizeof(wchar_t));
    if (!ext) { free(full); return NULL; }
    memcpy(ext, L"\\\\?\\", 4 * sizeof(wchar_t));
    memcpy(ext + 4, full, (len + 1) * sizeof(wchar_t));
    free(full);
    return ext;
}

static char *cp_wide_to_utf8(const wchar_t *wide, size_t wlen) {
    if (wlen == 0) {
        char *empty = (char *)malloc(1);
        if (empty) empty[0] = '\0';
        return empty;
    }
    int needed = WideCharToMultiByte(CP_UTF8, 0, wide, (int)wlen, NULL, 0, NULL, NULL);
    if (needed <= 0) return NULL;
    char *utf8 = (char *)malloc((size_t)needed + 1);
    if (!utf8) return NULL;
    if (WideCharToMultiByte(CP_UTF8, 0, wide, (int)wlen, utf8, needed, NULL, NULL) <= 0) {
        free(utf8);
        return NULL;
    }
    utf8[needed] = '\0';
    return utf8;
}

static int cp_win32_parse_argv(const wchar_t *cmd, char ***out_argv, int *out_argc) {
    size_t cap = 8, count = 0;
    char **argv = (char **)malloc(cap * sizeof(char *));
    if (!argv) return 0;
    const wchar_t *p = cmd;
    /* Skip argv[0] (executable path) using standard Windows rules. */
    if (*p == L'"') {
        ++p;
        while (*p && *p != L'"') ++p;
        if (*p == L'"') ++p;
    } else {
        while (*p && *p != L' ' && *p != L'\t') ++p;
    }
    argv[count++] = cp_wide_to_utf8(L"", 0);
    if (!argv[0]) { free(argv); return 0; }

    size_t buf_cap = 64;
    wchar_t *buf = (wchar_t *)malloc(buf_cap * sizeof(wchar_t));
    if (!buf) { free(argv[0]); free(argv); return 0; }

    while (*p) {
        while (*p == L' ' || *p == L'\t') ++p;
        if (!*p) break;
        size_t len = 0;
        int in_quotes = 0;
        while (*p) {
            size_t bs = 0;
            while (*p == L'\\') { ++bs; ++p; }
            if (*p == L'"') {
                size_t emit = bs / 2;
                if (len + emit + 2 > buf_cap) {
                    while (len + emit + 2 > buf_cap) buf_cap *= 2;
                    wchar_t *grown = (wchar_t *)realloc(buf, buf_cap * sizeof(wchar_t));
                    if (!grown) goto fail;
                    buf = grown;
                }
                for (size_t k = 0; k < emit; ++k) buf[len++] = L'\\';
                if (bs % 2 == 1) {
                    buf[len++] = L'"';
                    ++p;
                } else if (in_quotes && p[1] == L'"') {
                    buf[len++] = L'"';
                    p += 2;
                } else {
                    in_quotes = !in_quotes;
                    ++p;
                }
            } else {
                if (len + bs + 2 > buf_cap) {
                    while (len + bs + 2 > buf_cap) buf_cap *= 2;
                    wchar_t *grown = (wchar_t *)realloc(buf, buf_cap * sizeof(wchar_t));
                    if (!grown) goto fail;
                    buf = grown;
                }
                for (size_t k = 0; k < bs; ++k) buf[len++] = L'\\';
                if (!*p || (!in_quotes && (*p == L' ' || *p == L'\t'))) break;
                buf[len++] = *p++;
            }
        }
        char *utf8 = cp_wide_to_utf8(buf, len);
        if (!utf8) goto fail;
        if (count == cap) {
            cap *= 2;
            char **grown = (char **)realloc(argv, cap * sizeof(char *));
            if (!grown) { free(utf8); goto fail; }
            argv = grown;
        }
        argv[count++] = utf8;
    }
    free(buf);
    *out_argv = argv;
    *out_argc = (int)count;
    return 1;
fail:
    free(buf);
    for (size_t i = 0; i < count; ++i) free(argv[i]);
    free(argv);
    return 0;
}

static FILE *cp_open_read_utf8(const char *path) {
    wchar_t *wpath = cp_utf8_to_wide_path(path);
    if (!wpath) { errno = EINVAL; return NULL; }
    FILE *stream = _wfopen(wpath, L"rb");
    int saved = errno;
    free(wpath);
    errno = saved;
    return stream;
}
#endif

/* The runtime grants access only to the two paths passed explicitly by the caller. */
uint8_t cp_read_input(cp_context *ctx, cp_vector *target, size_t line, size_t column) {
    if (!ctx->input_path) return 1;
#ifdef _WIN32
    FILE *input = cp_open_read_utf8(ctx->input_path);
#else
    FILE *input = fopen(ctx->input_path, "rb");
#endif
    if (!input) return 2;
    cp_vector pending = {0};
    uint8_t status = 0;
    int byte;
    while ((byte = fgetc(input)) != EOF) {
        if (!cp_vec_grow(ctx, &pending, 1, 1, line, column)) {
            status = 4;
            break;
        }
        ((uint8_t *)pending.data)[pending.len++] = (uint8_t)byte;
    }
    if (status == 0 && ferror(input)) status = 3;
    if (fclose(input) != 0 && status == 0) status = 3;
    if (status == 0) {
        if (target->data) cp_heap_release(ctx, target->data, line, column);
        *target = pending;
    } else if (pending.data) {
        cp_heap_release(ctx, pending.data, line, column);
    }
    return status;
}

FILE *cp_create_output(const char *path) {
#ifdef _WIN32
    /* Some MinGW targets use an MSVCRT without the C11 fopen x mode. */
    wchar_t *wpath = cp_utf8_to_wide_path(path);
    if (!wpath) { errno = EINVAL; return NULL; }
    int fd = _wopen(wpath, _O_WRONLY | _O_CREAT | _O_EXCL | _O_BINARY, _S_IREAD | _S_IWRITE);
    int saved = errno;
    free(wpath);
    if (fd < 0) { errno = saved; return NULL; }
    FILE *stream = _fdopen(fd, "wb");
    if (!stream) {
        saved = errno;
        _close(fd);
        errno = saved;
    }
    return stream;
#else
    return fopen(path, "wbx");
#endif
}

uint8_t cp_write_output(cp_context *ctx, const cp_vector *source) {
    if (!ctx->output_path) return 1;
    FILE *output = cp_create_output(ctx->output_path);
    if (!output) return 2;
    uint8_t status = 0;
    if (source->len && fwrite(source->data, 1, source->len, output) != source->len)
        status = 3;
    if (fclose(output) != 0) status = 3;
    return status;
}

static int cp_valid_utf8(const uint8_t *bytes, size_t len) {
    size_t i = 0;
    while (i < len) {
        uint8_t b0 = bytes[i];
        if (b0 < 0x80) {
            ++i;
        } else if ((b0 & 0xE0) == 0xC0) {
            if (i + 1 >= len) return 0;
            uint8_t b1 = bytes[i + 1];
            if ((b1 & 0xC0) != 0x80 || b0 < 0xC2) return 0;
            i += 2;
        } else if ((b0 & 0xF0) == 0xE0) {
            if (i + 2 >= len) return 0;
            uint8_t b1 = bytes[i + 1], b2 = bytes[i + 2];
            if ((b1 & 0xC0) != 0x80 || (b2 & 0xC0) != 0x80) return 0;
            if (b0 == 0xE0 && b1 < 0xA0) return 0;
            if (b0 == 0xED && b1 >= 0xA0) return 0;
            i += 3;
        } else if ((b0 & 0xF8) == 0xF0) {
            if (i + 3 >= len) return 0;
            uint8_t b1 = bytes[i + 1], b2 = bytes[i + 2], b3 = bytes[i + 3];
            if ((b1 & 0xC0) != 0x80 || (b2 & 0xC0) != 0x80 || (b3 & 0xC0) != 0x80) return 0;
            if (b0 == 0xF0 && b1 < 0x90) return 0;
            if (b0 > 0xF4 || (b0 == 0xF4 && b1 >= 0x90)) return 0;
            i += 4;
        } else {
            return 0;
        }
    }
    return 1;
}

static char *cp_copy_path_cstr(const cp_vector *path) {
    if (path->len == 0) return NULL;
    const uint8_t *bytes = (const uint8_t *)path->data;
    for (size_t i = 0; i < path->len; ++i) {
        if (bytes[i] == 0) return NULL;
    }
    if (!cp_valid_utf8(bytes, path->len)) return NULL;
    if (path->len == SIZE_MAX) return NULL;
    char *cstr = (char *)malloc(path->len + 1);
    if (!cstr) return NULL;
    memcpy(cstr, bytes, path->len);
    cstr[path->len] = '\0';
    return cstr;
}

static int cp_path_is_dir(const char *path) {
#ifdef _WIN32
    wchar_t *wpath = cp_utf8_to_wide_path(path);
    if (!wpath) return 0;
    DWORD attrs = GetFileAttributesW(wpath);
    free(wpath);
    return attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_DIRECTORY) != 0;
#else
    struct stat st;
    if (stat(path, &st) != 0) return 0;
    return S_ISDIR(st.st_mode);
#endif
}

static uint8_t cp_errno_status(int err, const char *path) {
    if (cp_path_is_dir(path)) return 6;
    if (err == ENOENT) return 1;
    if (err == EACCES || err == EPERM) return 2;
    if (err == EEXIST) return 3;
    if (err == EISDIR) return 6;
    return 7;
}

size_t cp_arg_count(cp_context *ctx) {
    return ctx->prog_argc > 0 ? (size_t)ctx->prog_argc : 0;
}

uint8_t cp_arg_read(cp_context *ctx, cp_vector *target, size_t index,
                    size_t line, size_t column) {
    if (ctx->prog_argc <= 0 || index >= (size_t)ctx->prog_argc) return 8;
    const char *arg = ctx->prog_argv[index];
    size_t len = strlen(arg);
    cp_vector pending = {0};
    uint8_t status = 0;
    for (size_t i = 0; i < len; ++i) {
        if (!cp_vec_grow(ctx, &pending, 1, 1, line, column)) {
            status = 4;
            break;
        }
        ((uint8_t *)pending.data)[pending.len++] = (uint8_t)arg[i];
    }
    if (status == 0) {
        if (target->data) cp_heap_release(ctx, target->data, line, column);
        *target = pending;
    } else if (pending.data) {
        cp_heap_release(ctx, pending.data, line, column);
    }
    return status;
}

uint8_t cp_read_file(cp_context *ctx, cp_vector *target, const cp_vector *path,
                     size_t line, size_t column) {
    char *cpath = cp_copy_path_cstr(path);
    if (!cpath) return 5;
    if (cp_path_is_dir(cpath)) {
        free(cpath);
        return 6;
    }
    errno = 0;
#ifdef _WIN32
    FILE *input = cp_open_read_utf8(cpath);
#else
    FILE *input = fopen(cpath, "rb");
#endif
    if (!input) {
        uint8_t status = cp_errno_status(errno, cpath);
        free(cpath);
        return status;
    }
    free(cpath);
    cp_vector pending = {0};
    uint8_t status = 0;
    int byte;
    while ((byte = fgetc(input)) != EOF) {
        if (!cp_vec_grow(ctx, &pending, 1, 1, line, column)) {
            status = 4;
            break;
        }
        ((uint8_t *)pending.data)[pending.len++] = (uint8_t)byte;
    }
    if (status == 0 && ferror(input)) status = 7;
    if (fclose(input) != 0 && status == 0) status = 7;
    if (status == 0) {
        if (target->data) cp_heap_release(ctx, target->data, line, column);
        *target = pending;
    } else if (pending.data) {
        cp_heap_release(ctx, pending.data, line, column);
    }
    return status;
}

uint8_t cp_write_file(const cp_vector *source, const cp_vector *path) {
    char *cpath = cp_copy_path_cstr(path);
    if (!cpath) return 5;
    errno = 0;
    FILE *output = cp_create_output(cpath);
    if (!output) {
        uint8_t status = cp_errno_status(errno, cpath);
        free(cpath);
        return status;
    }
    free(cpath);
    uint8_t status = 0;
    if (source->len && fwrite(source->data, 1, source->len, output) != source->len)
        status = 7;
    if (fclose(output) != 0) status = 7;
    return status;
}

static uint8_t cp_write_stream(FILE *stream, const cp_vector *source) {
    uint8_t status = 0;
#ifdef _WIN32
    fflush(stream);
    int fd = _fileno(stream);
    int prev_mode = (fd >= 0) ? _setmode(fd, _O_BINARY) : -1;
#endif
    if (source->len && fwrite(source->data, 1, source->len, stream) != source->len)
        status = 7;
    if (fflush(stream) != 0) status = 7;
#ifdef _WIN32
    if (prev_mode != -1) _setmode(fd, prev_mode);
#endif
    return status;
}

uint8_t cp_write_stdout(const cp_vector *source) {
    return cp_write_stream(stdout, source);
}

uint8_t cp_write_stderr(const cp_vector *source) {
    return cp_write_stream(stderr, source);
}

#ifdef _WIN32
static uint8_t cp_win32_error_status(DWORD err) {
    if (err == ERROR_FILE_NOT_FOUND || err == ERROR_PATH_NOT_FOUND) return 1;
    if (err == ERROR_ACCESS_DENIED) return 2;
    if (err == ERROR_ALREADY_EXISTS || err == ERROR_FILE_EXISTS) return 3;
    return 7;
}
#endif

uint8_t cp_mkdir(const cp_vector *path) {
    char *cpath = cp_copy_path_cstr(path);
    if (!cpath) return 5;
#ifdef _WIN32
    wchar_t *wpath = cp_utf8_to_wide_path(cpath);
    free(cpath);
    if (!wpath) return 5;
    BOOL ok = CreateDirectoryW(wpath, NULL);
    DWORD err = ok ? 0 : GetLastError();
    free(wpath);
    return ok ? 0 : cp_win32_error_status(err);
#else
    errno = 0;
    int rc = mkdir(cpath, 0777);
    int err = errno;
    free(cpath);
    if (rc == 0) return 0;
    if (err == ENOENT) return 1;
    if (err == EACCES || err == EPERM) return 2;
    if (err == EEXIST) return 3;
    return 7;
#endif
}

uint8_t cp_remove_file(const cp_vector *path) {
    char *cpath = cp_copy_path_cstr(path);
    if (!cpath) return 5;
    if (cp_path_is_dir(cpath)) {
        free(cpath);
        return 6;
    }
#ifdef _WIN32
    wchar_t *wpath = cp_utf8_to_wide_path(cpath);
    free(cpath);
    if (!wpath) return 5;
    BOOL ok = DeleteFileW(wpath);
    DWORD err = ok ? 0 : GetLastError();
    free(wpath);
    return ok ? 0 : cp_win32_error_status(err);
#else
    errno = 0;
    int rc = unlink(cpath);
    int err = errno;
    free(cpath);
    if (rc == 0) return 0;
    if (err == ENOENT) return 1;
    if (err == EACCES || err == EPERM) return 2;
    if (err == EISDIR) return 6;
    return 7;
#endif
}

static int cp_path_exists_non_dir(const char *path) {
#ifdef _WIN32
    wchar_t *wpath = cp_utf8_to_wide_path(path);
    if (!wpath) return 0;
    DWORD attrs = GetFileAttributesW(wpath);
    free(wpath);
    return attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_DIRECTORY) == 0;
#else
    struct stat st;
    if (stat(path, &st) != 0) return 0;
    return !S_ISDIR(st.st_mode);
#endif
}

uint8_t cp_rename(const cp_vector *from, const cp_vector *to) {
    char *cfrom = cp_copy_path_cstr(from);
    char *cto = cp_copy_path_cstr(to);
    if (!cfrom || !cto) {
        free(cfrom);
        free(cto);
        return 5;
    }
    if (cp_path_exists_non_dir(cfrom) && cp_path_is_dir(cto)) {
        free(cfrom);
        free(cto);
        return 6;
    }
#ifdef _WIN32
    wchar_t *wfrom = cp_utf8_to_wide_path(cfrom);
    wchar_t *wto = cp_utf8_to_wide_path(cto);
    free(cfrom);
    free(cto);
    if (!wfrom || !wto) {
        free(wfrom);
        free(wto);
        return 5;
    }
    BOOL ok = MoveFileExW(wfrom, wto, MOVEFILE_REPLACE_EXISTING);
    DWORD err = ok ? 0 : GetLastError();
    free(wfrom);
    free(wto);
    return ok ? 0 : cp_win32_error_status(err);
#else
    errno = 0;
    int rc = rename(cfrom, cto);
    int err = errno;
    free(cfrom);
    free(cto);
    if (rc == 0) return 0;
    if (err == ENOENT) return 1;
    if (err == EACCES || err == EPERM) return 2;
    if (err == EISDIR) return 6;
    return 7;
#endif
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
    if (ctx->heap_live != 0)
        cp_fail(ctx, 1, 1, "E4003", "normal exit retains private heap storage");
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
#ifdef _WIN32
    if (ctx->win_argv) {
        for (int i = 0; i < ctx->win_argc; ++i) free(ctx->win_argv[i]);
        free(ctx->win_argv);
    }
#endif
}

_Noreturn void cp_usage(const char *message) {
    fprintf(stderr, "cappu native: %s\nUsage: program [--choices 01...] [--fuel N] [--heap-budget N] [--trace-heap yes|no] [--input path] [--output path] [-- arg...]\n", message);
    exit(2);
}

void cp_arguments(cp_context *ctx, int argc, char **argv) {
#ifdef _WIN32
    if (cp_win32_parse_argv(GetCommandLineW(), &ctx->win_argv, &ctx->win_argc)) {
        argc = ctx->win_argc;
        argv = ctx->win_argv;
    }
#else
    /* Match Rust runtime behavior so writing to a broken pipe yields EPIPE -> IoFailure
     * instead of terminating the process with SIGPIPE. */
    signal(SIGPIPE, SIG_IGN);
#endif
    for (int i = 1; i < argc; i += 2) {
        if (strcmp(argv[i], "--") == 0) {
            ctx->prog_argv = argv + i + 1;
            ctx->prog_argc = argc - (i + 1);
            return;
        }
        if (i + 1 >= argc) cp_usage("missing option value");
        const char *value = argv[i + 1];
        if (strcmp(argv[i], "--choices") == 0) {
            for (const char *p = value; *p; ++p)
                if (*p != '0' && *p != '1') cp_usage("--choices accepts only 0 and 1");
            ctx->choices = value;
        } else if (strcmp(argv[i], "--fuel") == 0 || strcmp(argv[i], "--heap-budget") == 0) {
            const int fuel_option = strcmp(argv[i], "--fuel") == 0;
            const char *error = fuel_option ? "--fuel needs a nonnegative integer" : "--heap-budget needs a nonnegative integer";
            if (!*value) cp_usage(error);
            size_t number = 0;
            for (const char *p = value; *p; ++p) {
                if (*p < '0' || *p > '9' || number > (SIZE_MAX - (size_t)(*p - '0')) / 10)
                    cp_usage(error);
                number = number * 10 + (size_t)(*p - '0');
            }
            if (fuel_option) ctx->fuel = number;
            else {
                ctx->heap_limited = 1;
                ctx->heap_budget = number;
            }
        } else if (strcmp(argv[i], "--trace-heap") == 0) {
            if (strcmp(value, "yes") == 0) ctx->trace_heap = 1;
            else if (strcmp(value, "no") == 0) ctx->trace_heap = 0;
            else cp_usage("--trace-heap accepts yes or no");
        } else if (strcmp(argv[i], "--input") == 0) {
            ctx->input_path = value;
        } else if (strcmp(argv[i], "--output") == 0) {
            ctx->output_path = value;
        } else cp_usage("unknown option");
    }
}

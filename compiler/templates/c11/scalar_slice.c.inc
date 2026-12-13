static inline const uint8_t *cap_slice_get(cap_slice s, uint64_t i, size_t at) {
    if (i >= s.n) cap_fail(4006, at, "slice index out of bounds");
    return s.p + i;
}
static inline cap_slice cap_slice_sub(cap_slice s, uint64_t first, uint64_t end, size_t at) {
    if (first > end || end > s.n) cap_fail(4006, at, "slice range out of bounds");
    return (cap_slice){s.p + first, end - first};
}

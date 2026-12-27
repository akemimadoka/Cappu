"""The allocation sweep must reject any acceptance or output caused by a failed growth."""
import unittest

from compiler import allocation_faults as f

SOURCE = '''
int cp_vec_grow(cp_context *ctx, cp_vector *vector, size_t size, size_t align,
                size_t line, size_t column) {
    if (vector->len < vector->cap) return 1;
    return 0;
}
'''


class AllocationFaults(unittest.TestCase):
    def test_failure_follows_the_capacity_check(self):
        text = f.instrument(SOURCE)
        self.assertLess(text.index('return 1;'), text.index(f.VARIABLE))
        self.assertLess(text.index(f.VARIABLE), text.rindex('return 0;'))

    def test_changed_runtime_is_not_silently_uninstrumented(self):
        for source in ('', SOURCE + SOURCE, SOURCE.replace('vector->len < vector->cap', 'spare(vector)')):
            with self.assertRaises(ValueError):
                f.instrument(source)

    def test_refused_program_must_stay_refused_without_output(self):
        refused = (4, 11, None)
        self.assertIsNone(f.wrong(refused, (4, 7, None)))
        self.assertIsNone(f.wrong(refused, (None, None, None)))
        self.assertIsNotNone(f.wrong(refused, (0, 0, b'c')))
        self.assertIsNotNone(f.wrong(refused, (0, 0, None)))
        self.assertIsNotNone(f.wrong(refused, (4, 7, b'c')))

    def test_accepted_program_keeps_its_c(self):
        accepted = (0, 0, b'c')
        self.assertIsNone(f.wrong(accepted, (0, 0, b'c')))
        self.assertIsNone(f.wrong(accepted, (4, 7, None)))
        self.assertIsNotNone(f.wrong(accepted, (0, 0, b'd')))
        self.assertIsNotNone(f.wrong(accepted, (0, 0, None)))


if __name__ == '__main__':
    unittest.main()

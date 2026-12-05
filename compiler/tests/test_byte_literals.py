"""The verifiers' independent byte-literal decoder (spec 4.1, L92)."""
import unittest

from compiler.verify_lexer import DIAGNOSTICS, REQUIRED, byte_literal_value

BS, Q, DQ = chr(92), chr(39), chr(34)


def literal(body):
    return "b" + Q + body + Q


class ByteLiteralDecoder(unittest.TestCase):
    def test_accepted_forms_decode_to_their_values(self):
        for body, value in [
            ("A", 65), (" ", 32), ("~", 126), (DQ, 34),
            (BS + "n", 10), (BS + "r", 13), (BS + "t", 9), (BS + "0", 0),
            (BS + BS, 92), (BS + Q, 39), (BS + DQ, 34),
            (BS + "x7f", 127), (BS + "xFF", 255), (BS + "x00", 0),
        ]:
            self.assertEqual(byte_literal_value(literal(body)), value, body)

    def test_malformed_and_unprefixed_forms_have_no_value(self):
        for spelling in [
            literal(""), literal("ab"), literal(BS + "q"), literal(BS + "x4"),
            literal(BS + "xG0"), literal(chr(0xE9)), literal("\t"), literal(Q),
            literal(BS), "b" + Q + "A", Q + "A" + Q, "b" + DQ + "A" + DQ, "65",
        ]:
            self.assertIsNone(byte_literal_value(spelling), spelling)

    def test_new_cases_and_diagnostics_are_registered(self):
        self.assertEqual(DIAGNOSTICS[5], "malformed_byte_literal")
        self.assertEqual(DIAGNOSTICS[6], "reserved_literal")
        self.assertTrue({f"C{i}" for i in range(1100, 1112)} <= REQUIRED["lexer"])
        self.assertTrue({"C1112", "C1113"} <= REQUIRED["parser"])
        self.assertTrue({f"C{i}" for i in range(1114, 1120)} <= REQUIRED["typed"])


if __name__ == "__main__":
    unittest.main()

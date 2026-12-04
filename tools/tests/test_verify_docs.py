"""Documentation link and heading-anchor checks must catch broken or forbidden links."""
from pathlib import Path
import tempfile
import unittest

from tools import check_docs


class DocsCheckTests(unittest.TestCase):
    def test_valid_local_links_and_cjk_anchors_pass_and_code_blocks_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "docs/target.md").write_text(
                "# 标题示例\n\n## §2.1 透明结构与 `Vec<T>`\n",
                encoding="utf-8",
            )
            (root / "docs/with space.md").write_text("# Space Doc\n", encoding="utf-8")
            source = root / "docs/index.md"
            source.write_text(
                "见 [目标](target.md#标题示例)、[小节](target.md#21-透明结构与-vect)、"
                "[空格](<with space.md#space-doc>) 和 [引用][ref]。\n"
                "外部链接 [site](https://example.com/x) 不离线请求。\n"
                "单反引号 `[broken](missing.md)` 与双反引号 ``[sample](missing.md)`` 及 "
                "三反引号 ```a `` [sample](missing.md)``` 均忽略。\n"
                "```markdown\n[fenced](missing.md)\n[ref-fenced]: missing.md\n```\n"
                "[ref]: target.md#标题示例\n",
                encoding="utf-8",
            )
            result = check_docs.check_docs(
                root, files=[source, root / "docs/target.md", root / "docs/with space.md"]
            )
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["links"], 4)

    def test_double_backtick_code_span_ignores_code_but_catches_real_broken_link_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            page = root / "docs/page.md"
            page.write_text(
                "Safe ``[sample](missing.md)`` and real [bad](actually-missing.md).\n",
                encoding="utf-8",
            )
            result = check_docs.check_docs(root, files=[page])
            self.assertEqual(result["links"], 1)
            self.assertEqual(len(result["errors"]), 1, result)
            self.assertIn("actually-missing.md", result["errors"][0])

    def test_broken_file_anchor_escape_reference_angle_and_build_links_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "build").mkdir()
            (root / "build/report.json").write_text("{}", encoding="utf-8")
            (root / "docs/target.md").write_text("# Real Heading\n", encoding="utf-8")
            for name, content, fragment in [
                ("missing-file", "Link: [x](missing.md)\n", "broken link target"),
                ("missing-anchor", "Link: [x](target.md#no-such-heading)\n", "missing heading anchor"),
                ("forbidden-build", "Link: [x](../build/report.json)\n", "build/"),
                ("escape-root", "Link: [x](../../outside.md)\n", "escapes repository root"),
                ("angle-missing", "Link: [bad](<missing file.md>)\n", "broken link target"),
                ("ref-missing", "Use [bad][target].\n\n[target]: missing.md\n", "broken link target"),
                ("ref-angle-missing", "Use [bad][target].\n\n[target]: <missing file.md>\n", "broken link target"),
                (
                    "ref-forbidden-build",
                    "See [evidence][report].\n\n[report]: ../build/missing-report.json\n",
                    "build/",
                ),
            ]:
                with self.subTest(name=name):
                    page = root / "docs/page.md"
                    page.write_text(content, encoding="utf-8")
                    result = check_docs.check_docs(root, files=[page, root / "docs/target.md"])
                    self.assertEqual(result["links"], 1, result)
                    self.assertEqual(len(result["errors"]), 1, result)
                    self.assertIn(fragment, result["errors"][0])


if __name__ == "__main__":
    unittest.main()

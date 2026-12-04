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
            source = root / "docs/index.md"
            source.write_text(
                "见 [目标](target.md#标题示例) 和 [小节](target.md#21-透明结构与-vect)。\n"
                "外部链接 [site](https://example.com/x) 不离线请求。\n"
                "行内代码 `[broken](missing.md)` 忽略。\n"
                "```markdown\n[fenced](missing.md)\n```\n",
                encoding="utf-8",
            )
            result = check_docs.check_docs(root, files=[source, root / "docs/target.md"])
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["links"], 2)

    def test_broken_file_anchor_escape_and_build_links_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "build").mkdir()
            (root / "build/report.json").write_text("{}", encoding="utf-8")
            (root / "docs/target.md").write_text("# Real Heading\n", encoding="utf-8")
            for name, link, fragment in [
                ("missing-file", "[x](missing.md)", "broken link target"),
                ("missing-anchor", "[x](target.md#no-such-heading)", "missing heading anchor"),
                ("forbidden-build", "[x](../build/report.json)", "build/"),
                ("escape-root", "[x](../../outside.md)", "escapes repository root"),
            ]:
                with self.subTest(name=name):
                    page = root / "docs/page.md"
                    page.write_text(f"Link: {link}\n", encoding="utf-8")
                    result = check_docs.check_docs(root, files=[page, root / "docs/target.md"])
                    self.assertEqual(len(result["errors"]), 1, result)
                    self.assertIn(fragment, result["errors"][0])


if __name__ == "__main__":
    unittest.main()

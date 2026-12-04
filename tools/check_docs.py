"""Verify local Markdown links, heading anchors, and forbidden build/ links."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
EXTERNAL_PREFIXES = ("http://", "https://", "mailto:")


def github_slug(heading):
    """Approximate GitHub Flavored Markdown heading anchor generation."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", heading)
    text = text.replace("`", "")
    chars = []
    for ch in text.strip().lower():
        if ch == " " or ch == "-":
            chars.append("-")
        elif ch == "_":
            chars.append("_")
        elif unicodedata.category(ch)[0] in ("L", "N"):
            chars.append(ch)
    return "".join(chars)


def parse_markdown(text):
    """Return (anchors, links) from Markdown text outside fenced/inline code."""
    anchors = set()
    counts = {}
    links = []
    fence_char = None
    fence_len = 0
    for lineno, line in enumerate(text.splitlines(), start=1):
        match = FENCE_RE.match(line)
        if match:
            token = match.group(1)
            if fence_char is None:
                fence_char, fence_len = token[0], len(token)
            elif token[0] == fence_char and len(token) >= fence_len:
                fence_char, fence_len = None, 0
            continue
        if fence_char is not None:
            continue
        heading = HEADING_RE.match(line)
        if heading:
            base = github_slug(heading.group(2))
            if base:
                seen = counts.get(base, 0)
                counts[base] = seen + 1
                anchors.add(base if seen == 0 else f"{base}-{seen}")
        scrubbed = INLINE_CODE_RE.sub("", line)
        for link in LINK_RE.finditer(scrubbed):
            links.append((lineno, link.group(1)))
    return anchors, links


def tracked_markdown_files(root=ROOT):
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.md"],
        cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
    )
    if result.returncode != 0:
        return sorted(path for path in root.rglob("*.md")
                      if "build" not in path.relative_to(root).parts
                      and ".git" not in path.relative_to(root).parts)
    return sorted(root / name for name in result.stdout.decode("utf-8").split("\0")
                  if name and (root / name).is_file())


def check_docs(root=ROOT, files=None):
    """Validate local links, heading anchors, and forbidden build/ references."""
    root = Path(root).resolve()
    md_files = list(files) if files is not None else tracked_markdown_files(root)
    anchor_cache = {}
    parsed = {}
    for path in md_files:
        text = path.read_text(encoding="utf-8")
        anchors, links = parse_markdown(text)
        anchor_cache[path.resolve()] = anchors
        parsed[path.resolve()] = links

    errors = []
    checked_links = 0
    for path, links in parsed.items():
        rel_source = path.relative_to(root).as_posix()
        for lineno, raw_target in links:
            target = raw_target.strip()
            if target.startswith(EXTERNAL_PREFIXES):
                continue
            checked_links += 1
            if "#" in target:
                file_part, fragment = target.split("#", 1)
            else:
                file_part, fragment = target, None
            if file_part:
                resolved = (path.parent / unquote(file_part)).resolve()
                try:
                    rel_target = resolved.relative_to(root).as_posix()
                except ValueError:
                    errors.append(f"{rel_source}:{lineno}: link escapes repository root: {raw_target}")
                    continue
                if rel_target == "build" or rel_target.startswith("build/"):
                    errors.append(f"{rel_source}:{lineno}: links into untracked build/ are forbidden: {raw_target}")
                    continue
                if not resolved.exists():
                    errors.append(f"{rel_source}:{lineno}: broken link target: {raw_target}")
                    continue
            else:
                resolved = path
            if fragment is not None:
                anchor = unquote(fragment).lower()
                if resolved.suffix == ".md":
                    if resolved not in anchor_cache:
                        anchor_cache[resolved], _ = parse_markdown(resolved.read_text(encoding="utf-8"))
                    if anchor not in anchor_cache[resolved]:
                        errors.append(f"{rel_source}:{lineno}: missing heading anchor #{fragment} in {resolved.relative_to(root).as_posix()}")
    return {"files": len(md_files), "links": checked_links, "errors": errors}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    result = check_docs(args.root)
    if result["errors"]:
        for error in result["errors"]:
            print(error, file=sys.stderr)
        print(f"verification[docs_error]: {len(result['errors'])} broken documentation link(s)", file=sys.stderr)
        return 1
    print(f"docs-check: verified {result['links']} local links across {result['files']} markdown files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

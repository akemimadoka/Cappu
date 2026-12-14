#!/usr/bin/env python3
"""Minimal stdio LSP server for Cappu backed by `cappu check --format json` (Issue #64 T3).

Zero third-party dependencies: uses only the Python 3 standard library.
Implements LSP 3.17 framing, lifecycle, position encoding negotiation,
open/save diagnostics with snapshot version guards, and top-level document symbols.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import threading
import tomllib
from typing import Any, Callable
from urllib.parse import unquote, urlparse

SUPPORTED_ENCODINGS = ("utf-16", "utf-8", "utf-32")

# LSP SymbolKind constants (LSP 3.17 §3.16)
SYMBOL_KIND_CLASS = 5
SYMBOL_KIND_INTERFACE = 11
SYMBOL_KIND_FUNCTION = 12
SYMBOL_KIND_STRUCT = 23

# LSP CompletionItemKind constants (LSP 3.17 §3.17)
COMPLETION_KIND_FUNCTION = 3
COMPLETION_KIND_CLASS = 7
COMPLETION_KIND_INTERFACE = 8
COMPLETION_KIND_MODULE = 9
COMPLETION_KIND_KEYWORD = 14
COMPLETION_KIND_STRUCT = 22

CAPPU_KEYWORDS = (
    "fn", "let", "mut", "return", "if", "else", "while", "match", "break", "continue",
    "type", "class", "concept", "union", "pub", "import", "as", "copy", "true", "false",
    "ensures", "requires", "borrows", "ownership", "pure", "trap", "try", "with",
)

CAPPU_BUILTIN_TYPES = (
    "void", "bool", "i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64", "usize",
    "Option", "Result", "Vec", "Owned", "Slice", "Arena", "Ptr", "Global",
)

# LSP MessageType constants
MSG_ERROR = 1
MSG_WARNING = 2
MSG_INFO = 3


def strip_windows_verbatim(path_str: str) -> str:
    if path_str.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path_str[len("\\\\?\\UNC\\"):]
    if path_str.startswith("\\\\?\\") and len(path_str) >= 6 and path_str[4].isalpha() and path_str[5] == ":":
        return path_str[4:]
    return path_str


def uri_to_path(uri: str) -> Path | None:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    raw_path = unquote(parsed.path)
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        raw_path = f"//{parsed.netloc}{raw_path}"
    elif os.name == "nt" and len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
        raw_path = raw_path[1:]
    return Path(raw_path)


def path_to_uri(path: Path) -> str:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    cleaned = Path(strip_windows_verbatim(str(resolved)))
    return cleaned.as_uri()


def utf8_bytes_offset_to_position(raw: bytes, byte_offset: int, encoding: str = "utf-16") -> dict[str, int]:
    """Convert a 0-based UTF-8 byte offset in raw bytes into an LSP `{line, character}`."""
    clamped = max(0, min(byte_offset, len(raw)))
    prefix = raw[:clamped]
    line = prefix.count(b"\n")
    line_bytes = prefix.rsplit(b"\n", 1)[-1]
    if line_bytes.endswith(b"\r") and clamped < len(raw) and raw[clamped:clamped + 1] == b"\n":
        line_bytes = line_bytes[:-1]
    line_text = line_bytes.decode("utf-8", errors="replace")
    if encoding == "utf-8":
        character = len(line_text.encode("utf-8"))
    elif encoding == "utf-32":
        character = len(line_text)
    else:
        character = len(line_text.encode("utf-16-le")) // 2
    return {"line": line, "character": character}


def utf8_byte_offset_to_position(text: str, byte_offset: int, encoding: str = "utf-16") -> dict[str, int]:
    """Convert a 0-based UTF-8 byte offset in `text` into an LSP `{line, character}`."""
    return utf8_bytes_offset_to_position(text.encode("utf-8"), byte_offset, encoding)


def lsp_position_to_utf8_byte_offset(raw: bytes, position: dict[str, Any], encoding: str = "utf-16") -> int:
    """Convert an LSP `{line, character}` into a 0-based UTF-8 byte offset in `raw`."""
    if not isinstance(position, dict):
        return 0
    target_line = max(0, int(position.get("line", 0)))
    target_char = max(0, int(position.get("character", 0)))
    lines = raw.splitlines(keepends=True)
    if not lines:
        return 0
    if target_line >= len(lines):
        return len(raw)
    line_start = sum(len(l) for l in lines[:target_line])
    line_raw = lines[target_line]
    if line_raw.endswith(b"\r\n"):
        line_content = line_raw[:-2]
    elif line_raw.endswith(b"\n") or line_raw.endswith(b"\r"):
        line_content = line_raw[:-1]
    else:
        line_content = line_raw
    if encoding == "utf-8":
        return line_start + min(target_char, len(line_content))
    line_text = line_content.decode("utf-8", errors="replace")
    if encoding == "utf-32":
        prefix_text = line_text[:target_char]
        return line_start + len(prefix_text.encode("utf-8"))
    # Default: UTF-16 code units.
    units = 0
    byte_off = 0
    for ch in line_text:
        ch_units = len(ch.encode("utf-16-le")) // 2
        if units + ch_units > target_char:
            break
        units += ch_units
        byte_off += len(ch.encode("utf-8"))
    return line_start + min(byte_off, len(line_content))


def _default_end_offset(raw: bytes, byte_start: int) -> int:
    n = len(raw)
    if byte_start >= n:
        return n
    b = raw[byte_start]
    if b in (ord("\r"), ord("\n")):
        return byte_start
    if (b"A"[0] <= b <= b"Z"[0]) or (b"a"[0] <= b <= b"z"[0]) or (b"0"[0] <= b <= b"9"[0]) or b == ord("_"):
        end = byte_start + 1
        while end < n and (
            (b"A"[0] <= raw[end] <= b"Z"[0])
            or (b"a"[0] <= raw[end] <= b"z"[0])
            or (b"0"[0] <= raw[end] <= b"9"[0])
            or raw[end] == ord("_")
        ):
            end += 1
        return end
    # Advance by one UTF-8 code point.
    end = byte_start + 1
    while end < n and (raw[end] & 0xC0) == 0x80:
        end += 1
    return end


def span_to_lsp_range_bytes(raw: bytes, span: dict[str, Any] | None, encoding: str = "utf-16") -> dict[str, dict[str, int]]:
    if not isinstance(span, dict) or not isinstance(span.get("byte_start"), int):
        zero = {"line": 0, "character": 0}
        return {"start": zero, "end": dict(zero)}
    byte_start = span["byte_start"]
    byte_end = span.get("byte_end")
    if not isinstance(byte_end, int) or byte_end < byte_start:
        byte_end = _default_end_offset(raw, max(0, min(byte_start, len(raw))))
    start = utf8_bytes_offset_to_position(raw, byte_start, encoding)
    end = utf8_bytes_offset_to_position(raw, byte_end, encoding)
    return {"start": start, "end": end}


def span_to_lsp_range(text: str, span: dict[str, Any] | None, encoding: str = "utf-16") -> dict[str, dict[str, int]]:
    return span_to_lsp_range_bytes(text.encode("utf-8"), span, encoding)


def find_check_target(file_path: Path) -> Path:
    """Return the nearest ancestor `cappu.toml` if present, otherwise `file_path`."""
    current = file_path.parent
    while True:
        candidate = current / "cappu.toml"
        if candidate.is_file():
            return candidate
        if current.parent == current:
            return file_path
        current = current.parent


@dataclass
class DeclarationInfo:
    name: str
    keyword: str
    kind: int
    is_pub: bool
    start_byte: int
    end_byte: int
    name_start: int
    name_end: int
    signature: str
    doc: str = ""


@dataclass
class ModuleImportInfo:
    origin: str
    module_path: str
    alias: str
    path_start: int
    path_end: int
    alias_start: int
    alias_end: int


@dataclass
class ItemImportInfo:
    origin: str
    module_path: str
    orig_name: str
    local_name: str
    orig_start: int
    orig_end: int
    local_start: int
    local_end: int


def _tokenize_cappu(raw: bytes) -> list[tuple[str, int, int, int]]:
    """Lex Cappu source into `(text, start_byte, end_byte, brace_depth)` tokens, skipping comments/literals."""
    n = len(raw)
    i = 0
    brace_depth = 0
    tokens: list[tuple[str, int, int, int]] = []

    while i < n:
        b = raw[i]
        if b in (ord(" "), ord("\t"), ord("\r"), ord("\n")):
            i += 1
            continue
        if raw[i:i + 2] == b"//":
            while i < n and raw[i] != ord("\n"):
                i += 1
            continue
        if raw[i:i + 2] == b"/*":
            depth = 1
            i += 2
            while i < n and depth > 0:
                if raw[i:i + 2] == b"/*":
                    depth += 1
                    i += 2
                elif raw[i:i + 2] == b"*/":
                    depth -= 1
                    i += 2
                else:
                    i += 1
            continue
        if raw[i:i + 2] == b"b'":
            i += 2
            while i < n:
                if raw[i] == ord("\\") and i + 1 < n:
                    i += 2
                elif raw[i] == ord("'"):
                    i += 1
                    break
                else:
                    i += 1
            continue
        if raw[i:i + 2] == b'b"':
            i += 2
            while i < n:
                if raw[i] == ord("\\") and i + 1 < n:
                    i += 2
                elif raw[i] in (ord('"'), ord("\n")):
                    i += 1
                    break
                else:
                    i += 1
            continue
        if b == ord('"'):
            i += 1
            while i < n:
                if raw[i] == ord("\\") and i + 1 < n:
                    i += 2
                elif raw[i] in (ord('"'), ord("\n")):
                    i += 1
                    break
                else:
                    i += 1
            continue
        if b == ord("{"):
            tokens.append(("{", i, i + 1, brace_depth))
            brace_depth += 1
            i += 1
            continue
        if b == ord("}"):
            brace_depth = max(0, brace_depth - 1)
            tokens.append(("}", i, i + 1, brace_depth))
            i += 1
            continue
        if b == ord(";"):
            tokens.append((";", i, i + 1, brace_depth))
            i += 1
            continue
        if raw[i:i + 2] in (b"::", b"==", b"->", b"=>"):
            tokens.append((raw[i:i + 2].decode("ascii"), i, i + 2, brace_depth))
            i += 2
            continue
        if b in (ord("="), ord(":"), ord("<"), ord(">"), ord("("), ord(")"), ord(","), ord(".")):
            tokens.append((chr(b), i, i + 1, brace_depth))
            i += 1
            continue
        if (b"A"[0] <= b <= b"Z"[0]) or (b"a"[0] <= b <= b"z"[0]) or b == ord("_"):
            start = i
            i += 1
            while i < n and (
                (b"A"[0] <= raw[i] <= b"Z"[0])
                or (b"a"[0] <= raw[i] <= b"z"[0])
                or (b"0"[0] <= raw[i] <= b"9"[0])
                or raw[i] == ord("_")
            ):
                i += 1
            tokens.append((raw[start:i].decode("ascii"), start, i, brace_depth))
            continue
        i += 1
    return tokens


def _extract_leading_doc(raw: bytes, decl_start: int) -> str:
    """Extract contiguous leading `//` comment lines directly above `decl_start`."""
    line_start = raw.rfind(b"\n", 0, decl_start) + 1
    if line_start == 0:
        return ""
    prev_lines = raw[:line_start].decode("utf-8", errors="replace").splitlines()
    doc_lines: list[str] = []
    for line in reversed(prev_lines):
        stripped = line.strip()
        if stripped.startswith("///"):
            doc_lines.append(stripped[3:].strip())
        elif stripped.startswith("//"):
            doc_lines.append(stripped[2:].strip())
        else:
            break
    doc_lines.reverse()
    return "\n".join(doc_lines).strip()


def _format_signature(raw: bytes, start_b: int, header_end: int) -> str:
    snippet = raw[start_b:header_end].decode("utf-8", errors="replace").strip()
    lines = [" ".join(line.split()) for line in snippet.splitlines() if line.strip()]
    joined = " ".join(lines)
    if len(joined) > 220:
        joined = joined[:217] + "..."
    return joined


def extract_declarations(text: str) -> list[DeclarationInfo]:
    """Extract top-level Cappu declarations (`fn`, `class`, `struct`, `union`, `type`, `concept`) with signatures & docs."""
    raw = text.encode("utf-8")
    tokens = _tokenize_cappu(raw)
    decl_kinds = {
        "fn": SYMBOL_KIND_FUNCTION,
        "class": SYMBOL_KIND_CLASS,
        "struct": SYMBOL_KIND_STRUCT,
        "union": SYMBOL_KIND_STRUCT,
        "type": SYMBOL_KIND_STRUCT,
        "concept": SYMBOL_KIND_INTERFACE,
    }
    modifier_tokens = {"pub", "pure", "copy", "unsafe"}
    total = len(tokens)

    def _is_ident(tok_text: str) -> bool:
        return bool(tok_text) and (tok_text[0].isalpha() or tok_text[0] == "_")

    def _is_type_decl_head(pos: int) -> bool:
        tok_text, _s, _e, depth = tokens[pos]
        if depth != 0 or tok_text != "type":
            return False
        if pos > 0 and tokens[pos - 1][0] == "::" and tokens[pos - 1][3] == 0:
            return False
        if pos + 1 >= total:
            return False
        next_tok, _ns, _ne, next_depth = tokens[pos + 1]
        if next_depth != 0 or not _is_ident(next_tok):
            return False
        cur = pos + 2
        if cur < total and tokens[cur][0] == "<" and tokens[cur][3] == 0:
            angle_depth = 0
            while cur < total:
                c_tok, _cs, _ce, c_depth = tokens[cur]
                if c_depth != 0 or c_tok in ("{", "}", ";"):
                    return False
                if c_tok == "<":
                    angle_depth += 1
                elif c_tok == ">":
                    angle_depth -= 1
                    if angle_depth == 0:
                        cur += 1
                        break
                cur += 1
            else:
                return False
        return cur < total and tokens[cur][0] == "=" and tokens[cur][3] == 0

    decls: list[DeclarationInfo] = []
    idx = 0
    while idx < total:
        tok, start_b, _end_b, depth = tokens[idx]
        if depth == 0 and tok in decl_kinds and idx + 1 < total:
            if tok == "type" and not _is_type_decl_head(idx):
                idx += 1
                continue
            name_tok, name_start, name_end, name_depth = tokens[idx + 1]
            if name_depth == 0 and _is_ident(name_tok):
                # Look backwards for contiguous modifiers (`pub`, `pure`, `copy`) at depth 0.
                sig_start = start_b
                is_pub = False
                back = idx - 1
                while back >= 0 and tokens[back][3] == 0 and tokens[back][0] in modifier_tokens:
                    if tokens[back][0] == "pub":
                        is_pub = True
                    sig_start = tokens[back][1]
                    back -= 1
                decl_end = name_end
                header_end = name_end
                scan = idx + 2
                saw_block = False
                saw_eq = False
                while scan < total:
                    s_tok, s_start, s_end, s_depth = tokens[scan]
                    if s_tok == "=" and s_depth == 0 and not saw_block:
                        saw_eq = True
                    elif s_tok == "{" and s_depth == 0:
                        if not saw_block:
                            header_end = s_start
                        saw_block = True
                    elif s_tok == "}" and s_depth == 0 and saw_block:
                        decl_end = s_end
                        if tok == "type" and scan + 1 < total and tokens[scan + 1][0] == ";" and tokens[scan + 1][3] == 0:
                            scan += 1
                            decl_end = tokens[scan][2]
                        break
                    elif s_tok == ";" and s_depth == 0 and not saw_block:
                        decl_end = s_end
                        header_end = s_end
                        break
                    elif s_depth == 0 and s_tok in decl_kinds and not saw_block:
                        if tok == "type" and s_tok == "union" and saw_eq:
                            scan += 1
                            continue
                        if s_tok == "type" and not _is_type_decl_head(scan):
                            scan += 1
                            continue
                        break
                    scan += 1
                if tok == "type" and saw_block:
                    sig = _format_signature(raw, sig_start, decl_end)
                else:
                    sig = _format_signature(raw, sig_start, max(header_end, name_end))
                doc = _extract_leading_doc(raw, sig_start)
                decls.append(DeclarationInfo(
                    name=name_tok,
                    keyword=tok,
                    kind=decl_kinds[tok],
                    is_pub=is_pub,
                    start_byte=start_b,
                    end_byte=decl_end,
                    name_start=name_start,
                    name_end=name_end,
                    signature=sig,
                    doc=doc,
                ))
                idx = scan
                continue
        idx += 1
    return decls


def extract_document_symbols(text: str, encoding: str = "utf-16") -> list[dict[str, Any]]:
    """Extract top-level Cappu declarations (`fn`, `class`, `struct`, `union`, `type`, `concept`)."""
    raw = text.encode("utf-8")
    return [
        {
            "name": d.name,
            "kind": d.kind,
            "range": {
                "start": utf8_bytes_offset_to_position(raw, d.start_byte, encoding),
                "end": utf8_bytes_offset_to_position(raw, d.end_byte, encoding),
            },
            "selectionRange": {
                "start": utf8_bytes_offset_to_position(raw, d.name_start, encoding),
                "end": utf8_bytes_offset_to_position(raw, d.name_end, encoding),
            },
        }
        for d in extract_declarations(text)
    ]


def extract_imports(text: str) -> tuple[list[ModuleImportInfo], list[ItemImportInfo]]:
    """Parse top-level Cappu `import` statements (including D053 flat imports)."""
    raw = text.encode("utf-8")
    tokens = _tokenize_cappu(raw)
    total = len(tokens)
    mod_imports: list[ModuleImportInfo] = []
    item_imports: list[ItemImportInfo] = []

    def _is_ident(tok_text: str) -> bool:
        return bool(tok_text) and (tok_text[0].isalpha() or tok_text[0] == "_")

    idx = 0
    while idx < total:
        tok, _s, _e, depth = tokens[idx]
        if depth == 0 and tok == "import" and idx + 1 < total:
            cur = idx + 1
            if cur >= total or tokens[cur][3] != 0 or not _is_ident(tokens[cur][0]):
                idx += 1
                continue
            origin = tokens[cur][0]
            path_start = tokens[cur][1]
            cur += 1
            segments: list[tuple[str, int, int]] = []
            saw_item_group = False
            while cur + 1 < total and tokens[cur][0] == "::" and tokens[cur][3] == 0:
                nxt = tokens[cur + 1]
                if nxt[0] == "{":
                    saw_item_group = True
                    cur += 2
                    break
                if _is_ident(nxt[0]):
                    segments.append((nxt[0], nxt[1], nxt[2]))
                    cur += 2
                else:
                    break
            if not segments:
                idx = cur
                continue
            module_path = "::".join(seg[0] for seg in segments)
            path_end = segments[-1][2]
            if saw_item_group:
                # Parse `{item, item as local, ...};`
                while cur < total and tokens[cur][0] != "}":
                    if tokens[cur][0] == ",":
                        cur += 1
                        continue
                    if not _is_ident(tokens[cur][0]):
                        cur += 1
                        continue
                    orig_name, orig_s, orig_e, _ = tokens[cur]
                    local_name, local_s, local_e = orig_name, orig_s, orig_e
                    cur += 1
                    if cur + 1 < total and tokens[cur][0] == "as" and _is_ident(tokens[cur + 1][0]):
                        local_name, local_s, local_e, _ = tokens[cur + 1]
                        cur += 2
                    item_imports.append(ItemImportInfo(
                        origin=origin,
                        module_path=module_path,
                        orig_name=orig_name,
                        local_name=local_name,
                        orig_start=orig_s,
                        orig_end=orig_e,
                        local_start=local_s,
                        local_end=local_e,
                    ))
                while cur < total and tokens[cur][0] not in (";", "}"):
                    cur += 1
                idx = cur + 1
                continue
            # Module import: optional `as alias`
            alias, alias_s, alias_e = segments[-1]
            if cur + 1 < total and tokens[cur][0] == "as" and tokens[cur][3] == 0 and _is_ident(tokens[cur + 1][0]):
                alias, alias_s, alias_e, _ = tokens[cur + 1]
                cur += 2
            mod_imports.append(ModuleImportInfo(
                origin=origin,
                module_path=module_path,
                alias=alias,
                path_start=path_start,
                path_end=path_end,
                alias_start=alias_s,
                alias_end=alias_e,
            ))
            while cur < total and tokens[cur][0] != ";":
                cur += 1
            idx = cur + 1
            continue
        idx += 1
    return mod_imports, item_imports


def _is_link_or_junction(path: Path) -> bool:
    """Return True if `path` is a symbolic link, Windows directory junction, or reparse point."""
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction):
        try:
            if is_junction():
                return True
        except OSError:
            return True
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return True
        if os.name == "nt":
            file_attrs = getattr(st, "st_file_attributes", 0)
            if file_attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400):
                return True
    except OSError:
        return True
    return False


def _discover_source_modules(pkg_root: Path, source_rel: str) -> dict[str, Path]:
    """Discover `.cappu` modules under `pkg_root / source_rel` per D070 without following links or junctions."""
    if source_rel == ".":
        src_root = pkg_root
    else:
        rel_path = Path(source_rel)
        if rel_path.is_absolute() or ".." in rel_path.parts or not rel_path.parts:
            return {}
        cur = pkg_root
        for part in rel_path.parts:
            cur = cur / part
            if _is_link_or_junction(cur):
                return {}
        src_root = cur
    if _is_link_or_junction(src_root) or not src_root.is_dir():
        return {}
    modules: dict[str, Path] = {}

    def _walk(directory: Path, prefix: list[str]) -> None:
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            if _is_link_or_junction(entry):
                continue
            if entry.is_dir():
                nested_manifest = entry / "cappu.toml"
                if not _is_link_or_junction(nested_manifest) and nested_manifest.is_file():
                    continue
                _walk(entry, prefix + [name])
            elif entry.is_file() and name.endswith(".cappu"):
                stem = name[:-len(".cappu")]
                if stem:
                    mod_name = "::".join(prefix + [stem])
                    modules[mod_name] = entry

    _walk(src_root, [])
    return modules


def resolve_project_modules(manifest_path: Path) -> dict[tuple[str, str], Path]:
    """Resolve `(origin, module_path) -> file_path` for a `cappu.toml` package and its direct dependencies.

    Supports both explicit `[modules]` and D070 `[package] source` discovery (default `"src"`).
    """
    if not manifest_path.is_file():
        return {}
    result: dict[tuple[str, str], Path] = {}

    def _load_pkg(mpath: Path, origin_name: str, load_deps: bool) -> None:
        try:
            data = tomllib.loads(mpath.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            return
        pkg_root = mpath.parent
        raw_modules = data.get("modules")
        if isinstance(raw_modules, dict):
            for mod_name, rel_path in raw_modules.items():
                if isinstance(mod_name, str) and isinstance(rel_path, str):
                    candidate = (pkg_root / rel_path).resolve()
                    if candidate.is_file():
                        result[(origin_name, mod_name)] = candidate
        else:
            pkg_tbl = data.get("package")
            source_rel = "src"
            if isinstance(pkg_tbl, dict) and isinstance(pkg_tbl.get("source"), str):
                source_rel = pkg_tbl["source"]
            for mod_name, fpath in _discover_source_modules(pkg_root, source_rel).items():
                result[(origin_name, mod_name)] = fpath.resolve()

        if load_deps:
            deps = data.get("dependencies")
            if isinstance(deps, dict):
                for dep_alias, dep_rel in deps.items():
                    if isinstance(dep_alias, str) and isinstance(dep_rel, str):
                        dep_manifest = (pkg_root / dep_rel).resolve()
                        if dep_manifest.is_file():
                            _load_pkg(dep_manifest, dep_alias, load_deps=False)

    _load_pkg(manifest_path.resolve(), "root", load_deps=True)
    return result


def _is_ident_byte(b: int) -> bool:
    return (b"A"[0] <= b <= b"Z"[0]) or (b"a"[0] <= b <= b"z"[0]) or (b"0"[0] <= b <= b"9"[0]) or b == ord("_")


def identifier_at_offset(raw: bytes, byte_offset: int) -> tuple[str | None, str, int, int] | None:
    """Return `(qualifier, name, start_byte, end_byte)` for the identifier at `byte_offset`, if any."""
    n = len(raw)
    if n == 0:
        return None
    pos = max(0, min(byte_offset, n))
    if pos == n or not _is_ident_byte(raw[pos]):
        if pos > 0 and _is_ident_byte(raw[pos - 1]):
            pos -= 1
        else:
            return None
    start = pos
    while start > 0 and _is_ident_byte(raw[start - 1]):
        start -= 1
    end = pos + 1
    while end < n and _is_ident_byte(raw[end]):
        end += 1
    name = raw[start:end].decode("ascii", errors="replace")
    if not name or name[0].isdigit():
        return None
    # Check for immediate `qualifier::` prefix.
    qualifier: str | None = None
    q_end = start
    while q_end > 0 and raw[q_end - 1] in (ord(" "), ord("\t")):
        q_end -= 1
    if q_end >= 2 and raw[q_end - 2:q_end] == b"::":
        q_end -= 2
        while q_end > 0 and raw[q_end - 1] in (ord(" "), ord("\t")):
            q_end -= 1
        q_start = q_end
        while q_start > 0 and _is_ident_byte(raw[q_start - 1]):
            q_start -= 1
        if q_start < q_end:
            cand = raw[q_start:q_end].decode("ascii", errors="replace")
            if cand and not cand[0].isdigit():
                qualifier = cand
    return (qualifier, name, start, end)


def completion_context_at_offset(raw: bytes, byte_offset: int) -> tuple[str, str | None, str]:
    """Classify completion context at `byte_offset` as `('member', qualifier, prefix)` or `('general', None, prefix)`."""
    pos = max(0, min(byte_offset, len(raw)))
    p_start = pos
    while p_start > 0 and _is_ident_byte(raw[p_start - 1]):
        p_start -= 1
    prefix = raw[p_start:pos].decode("ascii", errors="replace")
    q_end = p_start
    while q_end > 0 and raw[q_end - 1] in (ord(" "), ord("\t")):
        q_end -= 1
    if q_end >= 2 and raw[q_end - 2:q_end] == b"::":
        q_end -= 2
        while q_end > 0 and raw[q_end - 1] in (ord(" "), ord("\t")):
            q_end -= 1
        q_start = q_end
        while q_start > 0 and _is_ident_byte(raw[q_start - 1]):
            q_start -= 1
        if q_start < q_end:
            qualifier = raw[q_start:q_end].decode("ascii", errors="replace")
            if qualifier and not qualifier[0].isdigit():
                return ("member", qualifier, prefix)
    return ("general", None, prefix)


def _symbol_kind_to_completion_kind(sym_kind: int) -> int:
    if sym_kind == SYMBOL_KIND_FUNCTION:
        return COMPLETION_KIND_FUNCTION
    if sym_kind == SYMBOL_KIND_CLASS:
        return COMPLETION_KIND_CLASS
    if sym_kind == SYMBOL_KIND_INTERFACE:
        return COMPLETION_KIND_INTERFACE
    return COMPLETION_KIND_STRUCT


def call_context_at_offset(raw: bytes, byte_offset: int) -> tuple[str | None, str, int] | None:
    """Return `(qualifier, fn_name, active_param_index)` for the innermost enclosing call at `byte_offset`."""
    prefix_raw = raw[:max(0, min(byte_offset, len(raw)))]
    tokens = _tokenize_cappu(prefix_raw)
    if not tokens:
        return None

    def _is_ident(tok_text: str) -> bool:
        return bool(tok_text) and (tok_text[0].isalpha() or tok_text[0] == "_")

    # Stack entries: [qualifier_or_None, fn_name_or_None, comma_count, angle_depth, brace_depth]
    stack: list[list[Any]] = []
    for i, (tok, _s, _e, _depth) in enumerate(tokens):
        if tok == "(":
            qual: str | None = None
            fn_name: str | None = None
            if (
                i > 0
                and _is_ident(tokens[i - 1][0])
                and tokens[i - 1][0] not in CAPPU_KEYWORDS
                and not (i >= 2 and tokens[i - 2][0] == ".")
            ):
                fn_name = tokens[i - 1][0]
                if i >= 3 and tokens[i - 2][0] == "::" and _is_ident(tokens[i - 3][0]):
                    qual = tokens[i - 3][0]
            stack.append([qual, fn_name, 0, 0, 0])
        elif tok == ")":
            if stack:
                stack.pop()
        elif tok == "{":
            if stack:
                stack[-1][4] += 1
        elif tok == "}":
            if stack and stack[-1][4] > 0:
                stack[-1][4] -= 1
            else:
                stack.clear()
        elif tok == "<" and stack and stack[-1][4] == 0:
            if i > 0 and tokens[i - 1][0] == "::":
                stack[-1][3] += 1
        elif tok == ">" and stack and stack[-1][3] > 0:
            stack[-1][3] -= 1
        elif tok == "," and stack and stack[-1][3] == 0 and stack[-1][4] == 0:
            stack[-1][2] += 1
        elif tok == ";":
            # Don't cross statement boundaries when tracking call arguments.
            stack.clear()

    for frame in reversed(stack):
        if frame[1] is not None:
            return (frame[0], frame[1], frame[2])
    return None


def parse_fn_parameters(signature: str) -> list[str]:
    """Extract parameter strings from a normalized function signature header."""
    open_idx = signature.find("(")
    if open_idx == -1:
        return []
    params: list[str] = []
    depth_paren = 0
    depth_angle = 0
    depth_brace = 0
    cur_start = open_idx + 1
    for i in range(open_idx + 1, len(signature)):
        ch = signature[i]
        if ch == "(":
            depth_paren += 1
        elif ch == ")":
            if depth_paren == 0 and depth_angle == 0 and depth_brace == 0:
                piece = signature[cur_start:i].strip()
                if piece:
                    params.append(piece)
                return params
            depth_paren = max(0, depth_paren - 1)
        elif ch == "<":
            depth_angle += 1
        elif ch == ">":
            depth_angle = max(0, depth_angle - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        elif ch == "," and depth_paren == 0 and depth_angle == 0 and depth_brace == 0:
            piece = signature[cur_start:i].strip()
            if piece:
                params.append(piece)
            cur_start = i + 1
    return params


@dataclass
class CheckResult:
    ok: bool
    report: dict[str, Any] | None = None
    error: str | None = None


VALID_CATEGORY_EXITS = {
    "ok": 0,
    "invalid_program": 1,
    "unsupported": 2,
    "runtime": 3,
    "build": 4,
    "io": 4,
}


def _is_valid_diagnostic(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    code = item.get("code")
    message = item.get("message")
    file_path = item.get("file")
    if not (isinstance(code, str) and code and isinstance(message, str) and isinstance(file_path, str) and file_path):
        return False
    span = item.get("span")
    if span is None:
        return True
    if not isinstance(span, dict):
        return False
    byte_start = span.get("byte_start")
    byte_end = span.get("byte_end")
    if type(byte_start) is not int or byte_start < 0:
        return False
    if byte_end is not None and (type(byte_end) is not int or byte_end < byte_start):
        return False
    return True


def _buffer_matches_disk(path: Path | None, text: str) -> bool:
    if path is None:
        return False
    try:
        return path.read_bytes() == text.encode("utf-8")
    except OSError:
        return False


def run_compiler_check(
    compiler_cmd: list[str],
    target: Path,
    timeout: float = 30.0,
) -> CheckResult:
    """Invoke `cappu check <target> --format json` and validate schema v1 and exit status."""
    try:
        completed = subprocess.run(
            [*compiler_cmd, "check", str(target), "--format", "json"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        return CheckResult(ok=False, error=f"cappu compiler not found ({compiler_cmd[0]}): {exc}")
    except subprocess.TimeoutExpired:
        return CheckResult(ok=False, error=f"cappu check timed out after {timeout:.0f}s for {target}")
    except OSError as exc:
        return CheckResult(ok=False, error=f"failed to run cappu check: {exc}")

    stdout = completed.stdout.decode("utf-8", errors="replace").strip()
    stderr = completed.stderr.decode("utf-8", errors="replace").strip()
    if not stdout:
        detail = stderr or f"exit {completed.returncode}"
        return CheckResult(ok=False, error=f"cappu check produced no JSON output: {detail}")
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return CheckResult(ok=False, error=f"invalid JSON from cappu check: {exc}")
    exit_code = payload.get("exit_code") if isinstance(payload, dict) else None
    status = payload.get("status") if isinstance(payload, dict) else None
    category = payload.get("category") if isinstance(payload, dict) else None
    diagnostics = payload.get("diagnostics") if isinstance(payload, dict) else None
    expected_cat_exit = VALID_CATEGORY_EXITS.get(category) if isinstance(category, str) else None
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != 1
        or status not in ("ok", "error")
        or not isinstance(diagnostics, list)
        or type(exit_code) is not int
        or exit_code != completed.returncode
        or expected_cat_exit != exit_code
        or (status == "ok") != (completed.returncode == 0)
        or (status == "ok" and diagnostics != [])
        or (status == "error" and not diagnostics)
        or not all(_is_valid_diagnostic(item) for item in diagnostics)
    ):
        return CheckResult(
            ok=False,
            error=f"inconsistent or malformed cappu JSON diagnostic payload (process exit {completed.returncode})",
        )
    return CheckResult(ok=True, report=payload)


@dataclass
class DocumentState:
    uri: str
    path: Path | None
    version: int | None
    text: str
    generation: int = 0
    dirty: bool = False
    published_uris: set[str] = field(default_factory=set)


class CappuLspServer:
    """Stateful LSP 3.17 server with snapshot version guards and injectable transport/runner."""

    def __init__(
        self,
        compiler_cmd: list[str],
        send_message: Callable[[dict[str, Any]], None],
        *,
        check_runner: Callable[[list[str], Path], CheckResult] | None = None,
        async_checks: bool = False,
    ) -> None:
        self.compiler_cmd = compiler_cmd
        self._send = send_message
        self._check_runner = check_runner or run_compiler_check
        self._async_checks = async_checks
        self._lock = threading.Lock()
        self.position_encoding = "utf-16"
        self.initialized = False
        self.shutdown_requested = False
        self.exit_code: int | None = None
        self.documents: dict[str, DocumentState] = {}
        self.workspace_roots: list[Path] = []
        self._generations: dict[str, int] = {}
        self._workers: list[threading.Thread] = []

    def _negotiate_encoding(self, params: dict[str, Any]) -> str:
        general = (params.get("capabilities") or {}).get("general") or {}
        client_encodings = general.get("positionEncodings")
        if isinstance(client_encodings, list):
            for enc in client_encodings:
                if enc in SUPPORTED_ENCODINGS:
                    return enc
        return "utf-16"

    def _next_generation(self, uri: str) -> int:
        gen = self._generations.get(uri, 0) + 1
        self._generations[uri] = gen
        return gen

    def _read_disk_bytes(self, path: Path) -> bytes:
        try:
            return path.read_bytes()
        except OSError:
            return b""

    def _publish_diagnostics(self, uri: str, diagnostics: list[dict[str, Any]], version: int | None = None) -> None:
        params: dict[str, Any] = {"uri": uri, "diagnostics": diagnostics}
        if version is not None:
            params["version"] = version
        self._send({"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics", "params": params})

    def _notify_message(self, msg_type: int, message: str) -> None:
        self._send({
            "jsonrpc": "2.0",
            "method": "window/showMessage",
            "params": {"type": msg_type, "message": message},
        })
        self._send({
            "jsonrpc": "2.0",
            "method": "window/logMessage",
            "params": {"type": msg_type, "message": message},
        })

    def _run_check_for_snapshot(
        self,
        uri: str,
        path: Path,
        version: int | None,
        generation: int,
        open_snapshots: dict[str, tuple[int, int | None, bool]],
    ) -> None:
        target = find_check_target(path)
        result = self._check_runner(self.compiler_cmd, target)
        with self._lock:
            doc = self.documents.get(uri)
            if doc is None or self._generations.get(uri) != generation or doc.version != version or doc.dirty:
                return
            encoding = self.position_encoding
            previous_uris = set(doc.published_uris)

        if not result.ok or result.report is None:
            # Never clear or fake "clean" diagnostics when the compiler check could not complete.
            self._notify_message(MSG_ERROR, f"Cappu check failed: {result.error or 'unknown error'}")
            return

        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in result.report.get("diagnostics", []):
            diag_file = item.get("file") or str(path)
            diag_path = Path(strip_windows_verbatim(str(diag_file)))
            diag_uri = path_to_uri(diag_path)
            # Convert byte offsets directly against the disk bytes checked by the compiler.
            diag_bytes = self._read_disk_bytes(diag_path)
            lsp_range = span_to_lsp_range_bytes(diag_bytes, item.get("span"), encoding)
            grouped.setdefault(diag_uri, []).append({
                "range": lsp_range,
                "severity": 1,
                "code": item.get("code", "E0000"),
                "source": "cappu",
                "message": item.get("message", ""),
            })

        def _can_publish(target_uri: str) -> tuple[bool, int | None]:
            open_doc = self.documents.get(target_uri)
            if open_doc is None:
                return True, None
            if open_doc.dirty:
                return False, None
            snap = open_snapshots.get(target_uri)
            if snap is not None:
                snap_gen, snap_ver, snap_dirty = snap
                if snap_dirty or open_doc.generation != snap_gen or open_doc.version != snap_ver:
                    return False, None
                return True, snap_ver
            # Document was opened after this check started; do not overwrite its own check.
            return False, None

        to_publish: list[tuple[str, list[dict[str, Any]], int | None]] = []
        with self._lock:
            doc = self.documents.get(uri)
            if doc is None or self._generations.get(uri) != generation or doc.version != version or doc.dirty:
                return
            new_uris = set(grouped.keys())
            to_clear = (previous_uris | {uri}) - new_uris
            retained_uris: set[str] = set()
            for clear_uri in sorted(to_clear):
                allowed, pub_ver = _can_publish(clear_uri)
                if allowed:
                    to_publish.append((clear_uri, [], pub_ver))
                elif clear_uri in previous_uris:
                    retained_uris.add(clear_uri)
            for diag_uri in sorted(grouped.keys()):
                allowed, pub_ver = _can_publish(diag_uri)
                if allowed:
                    to_publish.append((diag_uri, grouped[diag_uri], pub_ver))
                    retained_uris.add(diag_uri)
                elif diag_uri in previous_uris:
                    retained_uris.add(diag_uri)
            doc.published_uris = retained_uris

        for target_uri, diags, pub_ver in to_publish:
            self._publish_diagnostics(target_uri, diags, pub_ver)

    def _schedule_check(
        self,
        uri: str,
        path: Path | None,
        version: int | None,
        generation: int,
        open_snapshots: dict[str, tuple[int, int | None, bool]],
    ) -> None:
        if path is None:
            return
        if self._async_checks:
            worker = threading.Thread(
                target=self._run_check_for_snapshot,
                args=(uri, path, version, generation, open_snapshots),
                daemon=True,
            )
            with self._lock:
                self._workers = [w for w in self._workers if w.is_alive()]
                self._workers.append(worker)
            worker.start()
        else:
            self._run_check_for_snapshot(uri, path, version, generation, open_snapshots)

    def wait_idle(self, timeout: float = 10.0) -> None:
        with self._lock:
            workers = list(self._workers)
        for worker in workers:
            worker.join(timeout=timeout)

    def handle_message(self, message: dict[str, Any]) -> None:
        if not isinstance(message, dict):
            return
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}

        if method == "initialize":
            self.position_encoding = self._negotiate_encoding(params)
            self.workspace_roots = self._extract_workspace_roots(params)
            self.initialized = True
            self._send({
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "capabilities": {
                        "positionEncoding": self.position_encoding,
                        "textDocumentSync": {
                            "openClose": True,
                            "change": 1,
                            "save": {"includeText": True},
                        },
                        "documentSymbolProvider": True,
                        "definitionProvider": True,
                        "hoverProvider": True,
                        "completionProvider": {
                            "triggerCharacters": [":"],
                        },
                        "referencesProvider": True,
                        "workspaceSymbolProvider": True,
                        "signatureHelpProvider": {
                            "triggerCharacters": ["(", ","],
                        },
                        "renameProvider": {
                            "prepareProvider": True,
                        },
                    },
                    "serverInfo": {
                        "name": "cappu-lsp",
                        "version": "0.3.0",
                    },
                },
            })
            return

        if method == "initialized":
            return

        if method == "shutdown":
            self.shutdown_requested = True
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": None})
            return

        if method == "exit":
            self.exit_code = 0 if self.shutdown_requested else 1
            return

        if not self.initialized:
            if msg_id is not None:
                self._send({
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {
                        "code": -32002,
                        "message": "ServerNotInitialized",
                    },
                })
            return

        if method == "textDocument/didOpen":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            if not isinstance(uri, str):
                return
            path = uri_to_path(uri)
            version = td.get("version")
            text = td.get("text", "")
            is_dirty = not _buffer_matches_disk(path, text)
            with self._lock:
                gen = self._next_generation(uri)
                self.documents[uri] = DocumentState(
                    uri=uri, path=path, version=version, text=text, generation=gen, dirty=is_dirty
                )
                snapshots = {u: (d.generation, d.version, d.dirty) for u, d in self.documents.items()}
            if not is_dirty:
                self._schedule_check(uri, path, version, gen, snapshots)
            return

        if method == "textDocument/didChange":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            changes = params.get("contentChanges") or []
            if not isinstance(uri, str):
                return
            with self._lock:
                doc = self.documents.get(uri)
                if doc is None:
                    return
                if changes and isinstance(changes[-1], dict) and isinstance(changes[-1].get("text"), str):
                    doc.text = changes[-1]["text"]
                if "version" in td:
                    doc.version = td["version"]
                doc.dirty = True
                doc.generation = self._next_generation(uri)
            return

        if method == "textDocument/didSave":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            if not isinstance(uri, str):
                return
            with self._lock:
                doc = self.documents.get(uri)
                path = doc.path if doc is not None else uri_to_path(uri)
                if doc is not None:
                    saved_text = params.get("text")
                    if isinstance(saved_text, str):
                        # didSave.text is the saved snapshot and may lag behind a newer
                        # didChange already applied to doc.text. Never overwrite doc.text;
                        # mark clean only when saved_text, doc.text, and disk bytes all match.
                        is_dirty = (saved_text != doc.text) or (not _buffer_matches_disk(path, doc.text))
                    else:
                        # Without didSave.text, mark clean only if the current buffer matches disk.
                        is_dirty = not _buffer_matches_disk(path, doc.text)
                    version = doc.version
                    gen = self._next_generation(uri)
                    doc.generation = gen
                    doc.dirty = is_dirty
                else:
                    text = params.get("text", "")
                    is_dirty = not _buffer_matches_disk(path, text)
                    version = None
                    gen = self._next_generation(uri)
                    self.documents[uri] = DocumentState(
                        uri=uri, path=path, version=version, text=text, generation=gen, dirty=is_dirty
                    )
                snapshots = {u: (d.generation, d.version, d.dirty) for u, d in self.documents.items()}
            if not is_dirty:
                self._schedule_check(uri, path, version, gen, snapshots)
            return

        if method == "textDocument/didClose":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            if not isinstance(uri, str):
                return
            with self._lock:
                doc = self.documents.pop(uri, None)
                self._next_generation(uri)
            clear_uris = (doc.published_uris | {uri}) if doc is not None else {uri}
            for target_uri in sorted(clear_uris):
                self._publish_diagnostics(target_uri, [])
            return

        if method == "textDocument/documentSymbol":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            text, _path, encoding = self._read_document(uri)
            symbols = extract_document_symbols(text, encoding)
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": symbols})
            return

        if method == "textDocument/definition":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            position = params.get("position") or {}
            result = self._handle_definition(uri, position)
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})
            return

        if method == "textDocument/hover":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            position = params.get("position") or {}
            result = self._handle_hover(uri, position)
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})
            return

        if method == "textDocument/completion":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            position = params.get("position") or {}
            result = self._handle_completion(uri, position)
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})
            return

        if method == "textDocument/references":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            position = params.get("position") or {}
            ctx = params.get("context") or {}
            include_decl = bool(ctx.get("includeDeclaration", True))
            result = self._handle_references(uri, position, include_decl)
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})
            return

        if method == "workspace/symbol":
            query = params.get("query") or ""
            result = self._handle_workspace_symbol(query if isinstance(query, str) else "")
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})
            return

        if method == "textDocument/signatureHelp":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            position = params.get("position") or {}
            result = self._handle_signature_help(uri, position)
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})
            return

        if method == "textDocument/prepareRename":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            position = params.get("position") or {}
            result = self._handle_prepare_rename(uri, position)
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})
            return

        if method == "textDocument/rename":
            td = params.get("textDocument") or {}
            uri = td.get("uri")
            position = params.get("position") or {}
            new_name = params.get("newName")
            result, err_msg = self._handle_rename(uri, position, new_name)
            if err_msg is not None:
                self._send({
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": err_msg},
                })
            else:
                self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})
            return

        if msg_id is not None:
            self._send({
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {
                    "code": -32601,
                    "message": f"Method not found: {method}",
                },
            })

    def _read_document(self, uri: Any) -> tuple[str, Path | None, str]:
        with self._lock:
            doc = self.documents.get(uri) if isinstance(uri, str) else None
            encoding = self.position_encoding
        if doc is not None:
            return doc.text, doc.path, encoding
        if isinstance(uri, str):
            path = uri_to_path(uri)
            if path is not None and path.is_file():
                try:
                    return path.read_bytes().decode("utf-8", errors="replace"), path, encoding
                except OSError:
                    return "", path, encoding
            return "", path, encoding
        return "", None, encoding

    def _read_path_text(self, target_path: Path) -> str:
        target_uri = path_to_uri(target_path)
        with self._lock:
            doc = self.documents.get(target_uri)
        if doc is not None:
            return doc.text
        try:
            return target_path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def _project_modules_for(self, file_path: Path | None) -> dict[tuple[str, str], Path]:
        if file_path is None:
            return {}
        target = find_check_target(file_path)
        if target.name != "cappu.toml":
            return {}
        return resolve_project_modules(target)

    def _resolve_symbol_at(
        self,
        uri: Any,
        position: dict[str, Any],
    ) -> tuple[Path | None, str, DeclarationInfo | None, tuple[int, int] | None, str]:
        """Resolve symbol or module at `position`.

        Returns `(target_path, target_text, decl_or_none, source_byte_span, module_label)`.
        """
        text, file_path, encoding = self._read_document(uri)
        if not text:
            return None, "", None, None, ""
        raw = text.encode("utf-8")
        offset = lsp_position_to_utf8_byte_offset(raw, position, encoding)
        mod_imports, item_imports = extract_imports(text)
        project_modules = self._project_modules_for(file_path)

        # 1. Cursor directly on an `import ...::{item as local}` entry.
        for item in item_imports:
            if item.orig_start <= offset <= item.orig_end or item.local_start <= offset <= item.local_end:
                mod_file = project_modules.get((item.origin, item.module_path))
                if mod_file is not None:
                    mod_text = self._read_path_text(mod_file)
                    span = (item.orig_start, item.orig_end) if item.orig_start <= offset <= item.orig_end else (item.local_start, item.local_end)
                    for d in extract_declarations(mod_text):
                        if d.name == item.orig_name:
                            return mod_file, mod_text, d, span, f"{item.origin}::{item.module_path}"
                    return mod_file, mod_text, None, span, f"{item.origin}::{item.module_path}"

        # 2. Cursor directly on a module import path or alias.
        for imp in mod_imports:
            if imp.path_start <= offset <= imp.path_end or imp.alias_start <= offset <= imp.alias_end:
                mod_file = project_modules.get((imp.origin, imp.module_path))
                if mod_file is not None:
                    span = (imp.alias_start, imp.alias_end) if imp.alias_start <= offset <= imp.alias_end else (imp.path_start, imp.path_end)
                    return mod_file, self._read_path_text(mod_file), None, span, f"{imp.origin}::{imp.module_path}"

        ident = identifier_at_offset(raw, offset)
        if ident is None:
            return None, "", None, None, ""
        qualifier, name, start_b, end_b = ident

        # 3. Qualified `alias::name`.
        if qualifier is not None:
            for imp in mod_imports:
                if imp.alias == qualifier:
                    mod_file = project_modules.get((imp.origin, imp.module_path))
                    if mod_file is not None:
                        mod_text = self._read_path_text(mod_file)
                        for d in extract_declarations(mod_text):
                            if d.name == name:
                                return mod_file, mod_text, d, (start_b, end_b), f"{imp.origin}::{imp.module_path}"
            return None, "", None, (start_b, end_b), ""

        # 4. Local declaration in current document.
        for d in extract_declarations(text):
            if d.name == name:
                label = file_path.name if file_path is not None else ""
                return file_path, text, d, (start_b, end_b), label

        # 5. Unqualified imported item (`import pkg::mod::{name}` or `as name`).
        for item in item_imports:
            if item.local_name == name:
                mod_file = project_modules.get((item.origin, item.module_path))
                if mod_file is not None:
                    mod_text = self._read_path_text(mod_file)
                    for d in extract_declarations(mod_text):
                        if d.name == item.orig_name:
                            return mod_file, mod_text, d, (start_b, end_b), f"{item.origin}::{item.module_path}"

        # 6. Unqualified module alias (e.g. cursor on `bytes` in `bytes::push_byte`).
        for imp in mod_imports:
            if imp.alias == name:
                mod_file = project_modules.get((imp.origin, imp.module_path))
                if mod_file is not None:
                    return mod_file, self._read_path_text(mod_file), None, (start_b, end_b), f"{imp.origin}::{imp.module_path}"

        return None, "", None, (start_b, end_b), ""

    def _handle_definition(self, uri: Any, position: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            encoding = self.position_encoding
        target_path, target_text, decl, _span, _label = self._resolve_symbol_at(uri, position)
        if target_path is None:
            return None
        target_uri = path_to_uri(target_path)
        if decl is None:
            zero = {"line": 0, "character": 0}
            return {"uri": target_uri, "range": {"start": zero, "end": dict(zero)}}
        target_raw = target_text.encode("utf-8")
        return {
            "uri": target_uri,
            "range": {
                "start": utf8_bytes_offset_to_position(target_raw, decl.name_start, encoding),
                "end": utf8_bytes_offset_to_position(target_raw, decl.name_end, encoding),
            },
        }

    def _handle_hover(self, uri: Any, position: dict[str, Any]) -> dict[str, Any] | None:
        text, _file_path, encoding = self._read_document(uri)
        target_path, _target_text, decl, span, module_label = self._resolve_symbol_at(uri, position)
        if target_path is None:
            return None
        parts: list[str] = []
        if decl is not None:
            parts.append(f"```cappu\n{decl.signature}\n```")
            if decl.doc:
                parts.append(decl.doc)
            if module_label:
                parts.append(f"*Defined in `{module_label}`*")
        else:
            if module_label:
                parts.append(f"```cappu\nmodule {module_label}\n```")
            parts.append(f"`{target_path.name}`")
        hover: dict[str, Any] = {
            "contents": {
                "kind": "markdown",
                "value": "\n\n".join(parts),
            }
        }
        if span is not None and text:
            raw = text.encode("utf-8")
            hover["range"] = {
                "start": utf8_bytes_offset_to_position(raw, span[0], encoding),
                "end": utf8_bytes_offset_to_position(raw, span[1], encoding),
            }
        return hover

    def _handle_completion(self, uri: Any, position: dict[str, Any]) -> list[dict[str, Any]]:
        text, file_path, encoding = self._read_document(uri)
        if not text:
            return []
        raw = text.encode("utf-8")
        offset = lsp_position_to_utf8_byte_offset(raw, position, encoding)
        ctx_kind, qualifier, prefix = completion_context_at_offset(raw, offset)
        mod_imports, item_imports = extract_imports(text)
        project_modules = self._project_modules_for(file_path)

        items: list[dict[str, Any]] = []
        seen: set[str] = set()

        if ctx_kind == "member" and qualifier is not None:
            for imp in mod_imports:
                if imp.alias == qualifier:
                    mod_file = project_modules.get((imp.origin, imp.module_path))
                    if mod_file is not None:
                        mod_text = self._read_path_text(mod_file)
                        decls = extract_declarations(mod_text)
                        candidates = [d for d in decls if d.is_pub]
                        for d in candidates:
                            if prefix and not d.name.startswith(prefix):
                                continue
                            if d.name in seen:
                                continue
                            seen.add(d.name)
                            entry: dict[str, Any] = {
                                "label": d.name,
                                "kind": _symbol_kind_to_completion_kind(d.kind),
                                "detail": d.signature,
                            }
                            if d.doc:
                                entry["documentation"] = {"kind": "markdown", "value": d.doc}
                            items.append(entry)
            return items

        # General completion: local declarations, imported items, module aliases, builtin types, keywords.
        for d in extract_declarations(text):
            if prefix and not d.name.startswith(prefix):
                continue
            if d.name in seen:
                continue
            seen.add(d.name)
            entry = {
                "label": d.name,
                "kind": _symbol_kind_to_completion_kind(d.kind),
                "detail": d.signature,
            }
            if d.doc:
                entry["documentation"] = {"kind": "markdown", "value": d.doc}
            items.append(entry)

        for item in item_imports:
            if prefix and not item.local_name.startswith(prefix):
                continue
            if item.local_name in seen:
                continue
            seen.add(item.local_name)
            detail = f"{item.origin}::{item.module_path}::{item.orig_name}"
            comp_kind = COMPLETION_KIND_FUNCTION
            mod_file = project_modules.get((item.origin, item.module_path))
            if mod_file is not None:
                for d in extract_declarations(self._read_path_text(mod_file)):
                    if d.name == item.orig_name:
                        detail = d.signature
                        comp_kind = _symbol_kind_to_completion_kind(d.kind)
                        break
            items.append({
                "label": item.local_name,
                "kind": comp_kind,
                "detail": detail,
            })

        for imp in mod_imports:
            if prefix and not imp.alias.startswith(prefix):
                continue
            if imp.alias in seen:
                continue
            seen.add(imp.alias)
            items.append({
                "label": imp.alias,
                "kind": COMPLETION_KIND_MODULE,
                "detail": f"module {imp.origin}::{imp.module_path}",
            })

        for ty in CAPPU_BUILTIN_TYPES:
            if prefix and not ty.startswith(prefix):
                continue
            if ty in seen:
                continue
            seen.add(ty)
            items.append({"label": ty, "kind": COMPLETION_KIND_STRUCT, "detail": "builtin type"})

        for kw in CAPPU_KEYWORDS:
            if prefix and not kw.startswith(prefix):
                continue
            if kw in seen:
                continue
            seen.add(kw)
            items.append({"label": kw, "kind": COMPLETION_KIND_KEYWORD})

        return items

    def _extract_workspace_roots(self, params: dict[str, Any]) -> list[Path]:
        roots: list[Path] = []
        seen: set[Path] = set()
        folders = params.get("workspaceFolders")
        if isinstance(folders, list):
            for entry in folders:
                if isinstance(entry, dict) and isinstance(entry.get("uri"), str):
                    p = uri_to_path(entry["uri"])
                    if p is not None:
                        rp = p.resolve()
                        if rp not in seen:
                            seen.add(rp)
                            roots.append(rp)
        root_uri = params.get("rootUri")
        if isinstance(root_uri, str):
            p = uri_to_path(root_uri)
            if p is not None:
                rp = p.resolve()
                if rp not in seen:
                    seen.add(rp)
                    roots.append(rp)
        root_path = params.get("rootPath")
        if isinstance(root_path, str) and root_path:
            rp = Path(root_path).resolve()
            if rp not in seen:
                seen.add(rp)
                roots.append(rp)
        return roots

    def _collect_workspace_files(self, anchor_path: Path | None = None) -> dict[Path, str]:
        """Return `{resolved_file_path: module_label}` across workspace manifests and open documents."""
        files: dict[Path, str] = {}
        manifests: list[Path] = []
        seen_manifests: set[Path] = set()

        def _add_manifest(mpath: Path) -> None:
            if _is_link_or_junction(mpath) or not mpath.is_file():
                return
            rm = mpath.resolve()
            if rm not in seen_manifests:
                seen_manifests.add(rm)
                manifests.append(rm)

        if anchor_path is not None:
            target = find_check_target(anchor_path)
            if target.name == "cappu.toml":
                _add_manifest(target)

        with self._lock:
            open_docs = list(self.documents.values())
            roots = list(self.workspace_roots)

        for doc in open_docs:
            if doc.path is not None:
                target = find_check_target(doc.path)
                if target.name == "cappu.toml":
                    _add_manifest(target)

        for root in roots:
            if _is_link_or_junction(root) or not root.is_dir():
                continue
            _add_manifest(root / "cappu.toml")
            try:
                children = sorted(root.iterdir(), key=lambda p: p.name)
            except OSError:
                children = []
            for child in children:
                if child.name.startswith(".") or _is_link_or_junction(child) or not child.is_dir():
                    continue
                _add_manifest(child / "cappu.toml")

        for mpath in manifests:
            mods = resolve_project_modules(mpath)
            for (origin, mod_path), fpath in mods.items():
                rf = fpath.resolve()
                if rf not in files:
                    files[rf] = f"{origin}::{mod_path}"

        for doc in open_docs:
            if doc.path is not None:
                rf = doc.path.resolve()
                if rf not in files:
                    files[rf] = doc.path.name

        if anchor_path is not None:
            ra = anchor_path.resolve()
            if ra not in files and anchor_path.is_file():
                files[ra] = anchor_path.name

        return files

    def _handle_references(
        self,
        uri: Any,
        position: dict[str, Any],
        include_declaration: bool,
    ) -> list[dict[str, Any]]:
        with self._lock:
            encoding = self.position_encoding
        target_path, target_text, decl, _span, _label = self._resolve_symbol_at(uri, position)
        if target_path is None or decl is None:
            return []
        target_resolved = target_path.resolve()
        target_uri = path_to_uri(target_resolved)
        results: list[tuple[str, int, int, dict[str, Any]]] = []
        seen_locs: set[tuple[str, int, int]] = set()

        def _add_ref(ref_uri: str, raw: bytes, s_b: int, e_b: int) -> None:
            if not include_declaration and ref_uri == target_uri and s_b == decl.name_start and e_b == decl.name_end:
                return
            key = (ref_uri, s_b, e_b)
            if key in seen_locs:
                return
            seen_locs.add(key)
            start_pos = utf8_bytes_offset_to_position(raw, s_b, encoding)
            end_pos = utf8_bytes_offset_to_position(raw, e_b, encoding)
            results.append((
                ref_uri,
                start_pos["line"],
                start_pos["character"],
                {"uri": ref_uri, "range": {"start": start_pos, "end": end_pos}},
            ))

        def _is_unqualified_symbol_ref(toks: list[tuple[str, int, int, int]], idx: int) -> bool:
            if idx > 0 and toks[idx - 1][0] in ("::", "."):
                return False
            if idx + 1 < len(toks) and toks[idx + 1][0] == ":":
                return False
            return True

        # Always scan defining file for unqualified references (skipping `other::name`,
        # `.field` projections, and `field:` declarations/literals).
        target_raw = target_text.encode("utf-8")
        target_tokens = _tokenize_cappu(target_raw)
        for idx, (tok, s_b, e_b, _depth) in enumerate(target_tokens):
            if tok != decl.name:
                continue
            if not _is_unqualified_symbol_ref(target_tokens, idx):
                continue
            _add_ref(target_uri, target_raw, s_b, e_b)

        # If `pub`, scan other workspace / project files that import `target_resolved`.
        if decl.is_pub:
            _cur_text, cur_path, _enc = self._read_document(uri)
            candidates = self._collect_workspace_files(cur_path or target_resolved)
            for fpath in sorted(candidates.keys()):
                if fpath == target_resolved:
                    continue
                ftext = self._read_path_text(fpath)
                if not ftext:
                    continue
                mod_imports, item_imports = extract_imports(ftext)
                fmods = self._project_modules_for(fpath)
                matching_aliases: set[str] = set()
                for imp in mod_imports:
                    mf = fmods.get((imp.origin, imp.module_path))
                    if mf is not None and mf.resolve() == target_resolved:
                        matching_aliases.add(imp.alias)
                matching_locals: set[str] = set()
                fraw = ftext.encode("utf-8")
                furi = path_to_uri(fpath)
                for item in item_imports:
                    mf = fmods.get((item.origin, item.module_path))
                    if mf is not None and mf.resolve() == target_resolved and item.orig_name == decl.name:
                        matching_locals.add(item.local_name)
                        _add_ref(furi, fraw, item.orig_start, item.orig_end)
                        if item.local_name != item.orig_name:
                            _add_ref(furi, fraw, item.local_start, item.local_end)
                if not matching_aliases and not matching_locals:
                    continue
                ftokens = _tokenize_cappu(fraw)
                for idx, (tok, s_b, e_b, _depth) in enumerate(ftokens):
                    if tok == decl.name and idx >= 2 and ftokens[idx - 1][0] == "::" and ftokens[idx - 2][0] in matching_aliases:
                        _add_ref(furi, fraw, s_b, e_b)
                    elif tok in matching_locals and _is_unqualified_symbol_ref(ftokens, idx):
                        _add_ref(furi, fraw, s_b, e_b)

        results.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[3] for item in results]

    def _handle_workspace_symbol(self, query: str) -> list[dict[str, Any]]:
        with self._lock:
            encoding = self.position_encoding
        needle = query.lower()
        files = self._collect_workspace_files()
        symbols: list[dict[str, Any]] = []
        for fpath in sorted(files.keys()):
            label = files[fpath]
            text = self._read_path_text(fpath)
            if not text:
                continue
            raw = text.encode("utf-8")
            furi = path_to_uri(fpath)
            for d in extract_declarations(text):
                if needle and needle not in d.name.lower():
                    continue
                symbols.append({
                    "name": d.name,
                    "kind": d.kind,
                    "containerName": label,
                    "location": {
                        "uri": furi,
                        "range": {
                            "start": utf8_bytes_offset_to_position(raw, d.name_start, encoding),
                            "end": utf8_bytes_offset_to_position(raw, d.name_end, encoding),
                        },
                    },
                })
                if len(symbols) >= 200:
                    return symbols
        return symbols

    def _handle_signature_help(self, uri: Any, position: dict[str, Any]) -> dict[str, Any] | None:
        text, file_path, encoding = self._read_document(uri)
        if not text:
            return None
        raw = text.encode("utf-8")
        offset = lsp_position_to_utf8_byte_offset(raw, position, encoding)
        call_ctx = call_context_at_offset(raw, offset)
        if call_ctx is None:
            return None
        qualifier, fn_name, active_param = call_ctx
        mod_imports, item_imports = extract_imports(text)
        project_modules = self._project_modules_for(file_path)

        target_decl: DeclarationInfo | None = None
        if qualifier is not None:
            for imp in mod_imports:
                if imp.alias == qualifier:
                    mod_file = project_modules.get((imp.origin, imp.module_path))
                    if mod_file is not None:
                        for d in extract_declarations(self._read_path_text(mod_file)):
                            if d.name == fn_name and d.keyword == "fn" and d.is_pub:
                                target_decl = d
                                break
                    if target_decl is not None:
                        break
        else:
            for d in extract_declarations(text):
                if d.name == fn_name and d.keyword == "fn":
                    target_decl = d
                    break
            if target_decl is None:
                for item in item_imports:
                    if item.local_name == fn_name:
                        mod_file = project_modules.get((item.origin, item.module_path))
                        if mod_file is not None:
                            for d in extract_declarations(self._read_path_text(mod_file)):
                                if d.name == item.orig_name and d.keyword == "fn" and d.is_pub:
                                    target_decl = d
                                    break
                        if target_decl is not None:
                            break

        if target_decl is None:
            return None
        params_list = parse_fn_parameters(target_decl.signature)
        sig_obj: dict[str, Any] = {
            "label": target_decl.signature,
            "parameters": [{"label": p} for p in params_list],
        }
        if target_decl.doc:
            sig_obj["documentation"] = {"kind": "markdown", "value": target_decl.doc}
        return {
            "signatures": [sig_obj],
            "activeSignature": 0,
            "activeParameter": min(active_param, max(0, len(params_list) - 1)) if params_list else 0,
        }

    @staticmethod
    def _is_valid_rename_ident(name: Any) -> bool:
        if not isinstance(name, str) or not name or name == "_":
            return False
        first = name[0]
        if not (("A" <= first <= "Z") or ("a" <= first <= "z") or first == "_"):
            return False
        for ch in name[1:]:
            if not (("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("0" <= ch <= "9") or ch == "_"):
                return False
        if name in CAPPU_KEYWORDS or name in CAPPU_BUILTIN_TYPES:
            return False
        return True

    @staticmethod
    def _innermost_delimiters(toks: list[tuple[str, int, int, int]]) -> list[str]:
        """For each token index, return the innermost enclosing '(' or '{' (or '')."""
        stack: list[str] = []
        out: list[str] = []
        for tok, _s, _e, _depth in toks:
            out.append(stack[-1] if stack else "")
            if tok in ("(", "{"):
                stack.append(tok)
            elif tok == ")":
                if stack and stack[-1] == "(":
                    stack.pop()
            elif tok == "}":
                if stack and stack[-1] == "{":
                    stack.pop()
        return out

    @staticmethod
    def _is_struct_field_token(
        toks: list[tuple[str, int, int, int]],
        idx: int,
        innermost: str,
    ) -> bool:
        if idx > 0 and toks[idx - 1][0] == ".":
            return True
        if idx + 1 < len(toks) and toks[idx + 1][0] == ":":
            # Only treat `name:` as a struct/class field when directly inside `{ ... }`
            # and not introduced by `let` / `let mut` (parameters live inside `(...)`).
            if innermost != "{":
                return False
            if idx >= 1 and toks[idx - 1][0] == "let":
                return False
            if idx >= 2 and toks[idx - 2][0] == "let" and toks[idx - 1][0] == "mut":
                return False
            return True
        return False

    @classmethod
    def _has_local_shadowing(cls, toks: list[tuple[str, int, int, int]], name: str) -> bool:
        n = len(toks)
        inners = cls._innermost_delimiters(toks)
        for idx, (tok, _s, _e, _depth) in enumerate(toks):
            if tok != name:
                continue
            # `let name` or `let mut name`
            if idx >= 1 and toks[idx - 1][0] == "let":
                return True
            if idx >= 2 and toks[idx - 2][0] == "let" and toks[idx - 1][0] == "mut":
                return True
            # Parameter `name: T` inside `(...)` at any brace depth (top-level fn, class/impl method, etc.)
            if inners[idx] == "(" and idx + 1 < n and toks[idx + 1][0] == ":":
                return True
            # Match arm / pattern binding preceding `=>` without crossing `;`, `{`, `}`.
            if not cls._is_struct_field_token(toks, idx, inners[idx]):
                j = idx + 1
                while j < n and toks[j][0] not in (";", "{", "}", "=>"):
                    j += 1
                if j < n and toks[j][0] == "=>":
                    return True
        return False

    @classmethod
    def _has_non_field_occurrence(cls, toks: list[tuple[str, int, int, int]], name: str) -> bool:
        inners = cls._innermost_delimiters(toks)
        for idx, (tok, _s, _e, _depth) in enumerate(toks):
            if tok == name and not cls._is_struct_field_token(toks, idx, inners[idx]):
                return True
        return False

    @staticmethod
    def _is_field_span(raw: bytes, start_b: int, end_b: int) -> bool:
        # Exclude `.field` projections and `field:` declarations/literals (not `::`).
        p = start_b
        while p > 0 and raw[p - 1] in (ord(" "), ord("\t")):
            p -= 1
        if p > 0 and raw[p - 1] == ord("."):
            return True
        q = end_b
        n = len(raw)
        while q < n and raw[q] in (ord(" "), ord("\t")):
            q += 1
        if q < n and raw[q] == ord(":") and not (q + 1 < n and raw[q + 1] == ord(":")):
            return True
        return False

    def _resolve_rename_target(
        self,
        uri: Any,
        position: dict[str, Any],
    ) -> tuple[str, Path | None, str, DeclarationInfo | None, tuple[int, int] | None, str]:
        """Return `(mode, target_path, target_text, decl, cursor_span, placeholder)`.

        `mode` is `'decl'` when renaming a top-level declaration (or reference to it),
        `'local_alias'` when renaming a local `import ...::{orig as alias}` alias in the
        current file, or `''` when the cursor is not on a renameable symbol.
        """
        cur_text, cur_path, _enc = self._read_document(uri)
        if not cur_text:
            return "", None, "", None, None, ""
        cur_raw = cur_text.encode("utf-8")
        target_path, target_text, decl, span, _label = self._resolve_symbol_at(uri, position)
        if target_path is None or decl is None or span is None:
            return "", None, "", None, None, ""
        s_b, e_b = span
        if s_b < 0 or e_b > len(cur_raw) or s_b >= e_b:
            return "", None, "", None, None, ""
        if self._is_field_span(cur_raw, s_b, e_b):
            return "", None, "", None, None, ""
        placeholder = cur_raw[s_b:e_b].decode("utf-8", errors="replace")
        if placeholder != decl.name:
            # Cursor is on a local alias from `import ...::{orig as alias}`.
            return "local_alias", cur_path, cur_text, decl, span, placeholder
        return "decl", target_path, target_text, decl, span, placeholder

    def _handle_prepare_rename(self, uri: Any, position: dict[str, Any]) -> dict[str, Any] | None:
        cur_text, _cur_path, encoding = self._read_document(uri)
        mode, _target_path, _target_text, _decl, span, placeholder = self._resolve_rename_target(uri, position)
        if not mode or span is None:
            return None
        cur_raw = cur_text.encode("utf-8")
        return {
            "range": {
                "start": utf8_bytes_offset_to_position(cur_raw, span[0], encoding),
                "end": utf8_bytes_offset_to_position(cur_raw, span[1], encoding),
            },
            "placeholder": placeholder,
        }

    def _handle_rename(
        self,
        uri: Any,
        position: dict[str, Any],
        new_name: Any,
    ) -> tuple[dict[str, Any] | None, str | None]:
        if not self._is_valid_rename_ident(new_name):
            return None, f"Invalid identifier for rename: {new_name!r}"
        with self._lock:
            encoding = self.position_encoding
        mode, target_path, target_text, decl, _span, old_name = self._resolve_rename_target(uri, position)
        if not mode or target_path is None or decl is None:
            return None, None
        if new_name == old_name:
            return {"changes": {}}, None

        def _is_unqualified_symbol_ref(toks: list[tuple[str, int, int, int]], idx: int) -> bool:
            if idx > 0 and toks[idx - 1][0] in ("::", "."):
                return False
            if idx + 1 < len(toks) and toks[idx + 1][0] == ":":
                return False
            return True

        edits_by_uri: dict[str, list[tuple[int, int, dict[str, Any]]]] = {}
        seen_spans: set[tuple[str, int, int]] = set()

        def _add_edit(edit_uri: str, raw: bytes, s_b: int, e_b: int) -> None:
            key = (edit_uri, s_b, e_b)
            if key in seen_spans:
                return
            seen_spans.add(key)
            start_pos = utf8_bytes_offset_to_position(raw, s_b, encoding)
            end_pos = utf8_bytes_offset_to_position(raw, e_b, encoding)
            edits_by_uri.setdefault(edit_uri, []).append((
                start_pos["line"],
                start_pos["character"],
                {"range": {"start": start_pos, "end": end_pos}, "newText": new_name},
            ))

        if mode == "local_alias":
            # Rename only the local import alias within the current document.
            cur_uri = path_to_uri(target_path.resolve())
            cur_raw = target_text.encode("utf-8")
            cur_tokens = _tokenize_cappu(cur_raw)
            if self._has_local_shadowing(cur_tokens, old_name):
                return None, f"Cannot safely rename '{old_name}': shadowed by local, parameter, or pattern binding in {target_path.name}"
            if self._has_non_field_occurrence(cur_tokens, new_name):
                return None, f"Cannot safely rename to '{new_name}': identifier already exists in {target_path.name}"
            _mod_imports, item_imports = extract_imports(target_text)
            for it in item_imports:
                if it.local_name == old_name and it.local_name != it.orig_name:
                    _add_edit(cur_uri, cur_raw, it.local_start, it.local_end)
            for idx, (tok, s_b, e_b, _depth) in enumerate(cur_tokens):
                if tok == old_name and _is_unqualified_symbol_ref(cur_tokens, idx):
                    _add_edit(cur_uri, cur_raw, s_b, e_b)
        else:
            # Rename top-level declaration in defining file (+ importing workspace files if `pub`).
            target_resolved = target_path.resolve()
            target_uri = path_to_uri(target_resolved)
            target_raw = target_text.encode("utf-8")
            target_tokens = _tokenize_cappu(target_raw)
            if self._has_local_shadowing(target_tokens, decl.name):
                return None, f"Cannot safely rename '{decl.name}': shadowed by local, parameter, or pattern binding in {target_resolved.name}"
            if self._has_non_field_occurrence(target_tokens, new_name):
                return None, f"Cannot safely rename to '{new_name}': identifier already exists in {target_resolved.name}"
            for idx, (tok, s_b, e_b, _depth) in enumerate(target_tokens):
                if tok == decl.name and _is_unqualified_symbol_ref(target_tokens, idx):
                    _add_edit(target_uri, target_raw, s_b, e_b)

            if decl.is_pub:
                _cur_text, cur_path, _enc = self._read_document(uri)
                candidates = self._collect_workspace_files(cur_path or target_resolved)
                for fpath in sorted(candidates.keys()):
                    if fpath == target_resolved:
                        continue
                    ftext = self._read_path_text(fpath)
                    if not ftext:
                        continue
                    mod_imports, item_imports = extract_imports(ftext)
                    fmods = self._project_modules_for(fpath)
                    matching_aliases: set[str] = set()
                    for imp in mod_imports:
                        mf = fmods.get((imp.origin, imp.module_path))
                        if mf is not None and mf.resolve() == target_resolved:
                            matching_aliases.add(imp.alias)
                    unaliased_import = False
                    has_item_import = False
                    fraw = ftext.encode("utf-8")
                    furi = path_to_uri(fpath)
                    for item in item_imports:
                        mf = fmods.get((item.origin, item.module_path))
                        if mf is not None and mf.resolve() == target_resolved and item.orig_name == decl.name:
                            has_item_import = True
                            if item.local_name == item.orig_name:
                                unaliased_import = True
                    if not matching_aliases and not has_item_import:
                        continue
                    ftokens = _tokenize_cappu(fraw)
                    if unaliased_import:
                        if self._has_local_shadowing(ftokens, decl.name):
                            return None, f"Cannot safely rename '{decl.name}': shadowed by local, parameter, or pattern binding in {fpath.name}"
                        if self._has_non_field_occurrence(ftokens, new_name):
                            return None, f"Cannot safely rename to '{new_name}': identifier already exists in {fpath.name}"
                    for item in item_imports:
                        mf = fmods.get((item.origin, item.module_path))
                        if mf is not None and mf.resolve() == target_resolved and item.orig_name == decl.name:
                            _add_edit(furi, fraw, item.orig_start, item.orig_end)
                    for idx, (tok, s_b, e_b, _depth) in enumerate(ftokens):
                        if tok == decl.name and idx >= 2 and ftokens[idx - 1][0] == "::" and ftokens[idx - 2][0] in matching_aliases:
                            _add_edit(furi, fraw, s_b, e_b)
                        elif unaliased_import and tok == decl.name and _is_unqualified_symbol_ref(ftokens, idx):
                            _add_edit(furi, fraw, s_b, e_b)

        changes: dict[str, list[dict[str, Any]]] = {}
        for edit_uri in sorted(edits_by_uri.keys()):
            items = edits_by_uri[edit_uri]
            items.sort(key=lambda item: (item[0], item[1]))
            changes[edit_uri] = [item[2] for item in items]
        return {"changes": changes}, None


def read_lsp_message(stream: Any) -> dict[str, Any] | None:
    content_length: int | None = None
    while True:
        line = stream.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        decoded = line.decode("ascii", errors="replace").strip()
        if ":" in decoded:
            key, value = decoded.split(":", 1)
            if key.strip().lower() == "content-length":
                content_length = int(value.strip())
    if content_length is None:
        return None
    body = stream.read(content_length)
    if len(body) < content_length:
        return None
    return json.loads(body.decode("utf-8"))


def write_lsp_message(stream: Any, payload: dict[str, Any], lock: threading.Lock | None = None) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
    if lock is not None:
        with lock:
            stream.write(header + encoded)
            stream.flush()
    else:
        stream.write(header + encoded)
        stream.flush()


def default_compiler_command() -> list[str]:
    env_bin = os.environ.get("CAPPU_BIN")
    if env_bin:
        return [env_bin]
    repo_root = Path(__file__).resolve().parents[2]
    exe = "cappu.exe" if os.name == "nt" else "cappu"
    for candidate in (
        repo_root / "build" / "stage0" / "release" / exe,
        repo_root / "build" / "stage0" / "debug" / exe,
    ):
        if candidate.is_file():
            return [str(candidate)]
    found = shutil.which("cappu")
    if found:
        return [found]
    return ["cappu"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Minimal stdio LSP server for Cappu.")
    parser.add_argument(
        "--cappu",
        help="path to the cappu compiler binary (defaults to $CAPPU_BIN, build/stage0/*, or PATH)",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="run compiler checks synchronously (useful for deterministic testing)",
    )
    args = parser.parse_args(argv)
    compiler_cmd = [args.cappu] if args.cappu else default_compiler_command()
    write_lock = threading.Lock()
    server = CappuLspServer(
        compiler_cmd,
        lambda msg: write_lsp_message(sys.stdout.buffer, msg, write_lock),
        async_checks=not args.sync,
    )
    while server.exit_code is None:
        try:
            message = read_lsp_message(sys.stdin.buffer)
        except (ValueError, json.JSONDecodeError) as exc:
            write_lsp_message(
                sys.stdout.buffer,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                },
                write_lock,
            )
            continue
        if message is None:
            break
        server.handle_message(message)
    server.wait_idle(timeout=2.0)
    return 0 if server.exit_code is None else server.exit_code


if __name__ == "__main__":
    raise SystemExit(main())

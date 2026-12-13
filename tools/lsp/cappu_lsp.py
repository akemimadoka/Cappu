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
import subprocess
import sys
import threading
from typing import Any, Callable
from urllib.parse import unquote, urlparse

SUPPORTED_ENCODINGS = ("utf-16", "utf-8", "utf-32")

# LSP SymbolKind constants (LSP 3.17 §3.16)
SYMBOL_KIND_CLASS = 5
SYMBOL_KIND_INTERFACE = 11
SYMBOL_KIND_FUNCTION = 12
SYMBOL_KIND_STRUCT = 23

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


def extract_document_symbols(text: str, encoding: str = "utf-16") -> list[dict[str, Any]]:
    """Extract top-level Cappu declarations (`fn`, `class`, `struct`, `union`, `type`, `concept`)."""
    raw = text.encode("utf-8")
    n = len(raw)
    i = 0
    brace_depth = 0
    tokens: list[tuple[str, int, int, int]] = []  # (kind, start_byte, end_byte, brace_depth)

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
        if raw[i:i + 2] in (b"::", b"=="):
            tokens.append((raw[i:i + 2].decode("ascii"), i, i + 2, brace_depth))
            i += 2
            continue
        if b in (ord("="), ord(":"), ord("<"), ord(">"), ord("("), ord(")"), ord(",")):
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

    decl_kinds = {
        "fn": SYMBOL_KIND_FUNCTION,
        "class": SYMBOL_KIND_CLASS,
        "struct": SYMBOL_KIND_STRUCT,
        "union": SYMBOL_KIND_STRUCT,
        "type": SYMBOL_KIND_STRUCT,
        "concept": SYMBOL_KIND_INTERFACE,
    }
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

    symbols: list[dict[str, Any]] = []
    idx = 0
    while idx < total:
        tok, start_b, _end_b, depth = tokens[idx]
        if depth == 0 and tok in decl_kinds and idx + 1 < total:
            if tok == "type" and not _is_type_decl_head(idx):
                idx += 1
                continue
            name_tok, name_start, name_end, name_depth = tokens[idx + 1]
            if name_depth == 0 and _is_ident(name_tok):
                decl_end = name_end
                scan = idx + 2
                saw_block = False
                saw_eq = False
                while scan < total:
                    s_tok, _s_start, s_end, s_depth = tokens[scan]
                    if s_tok == "=" and s_depth == 0 and not saw_block:
                        saw_eq = True
                    elif s_tok == "{" and s_depth == 0:
                        saw_block = True
                    elif s_tok == "}" and s_depth == 0 and saw_block:
                        decl_end = s_end
                        if tok == "type" and scan + 1 < total and tokens[scan + 1][0] == ";" and tokens[scan + 1][3] == 0:
                            scan += 1
                            decl_end = tokens[scan][2]
                        break
                    elif s_tok == ";" and s_depth == 0 and not saw_block:
                        decl_end = s_end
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
                symbols.append({
                    "name": name_tok,
                    "kind": decl_kinds[tok],
                    "range": {
                        "start": utf8_byte_offset_to_position(text, start_b, encoding),
                        "end": utf8_byte_offset_to_position(text, decl_end, encoding),
                    },
                    "selectionRange": {
                        "start": utf8_byte_offset_to_position(text, name_start, encoding),
                        "end": utf8_byte_offset_to_position(text, name_end, encoding),
                    },
                })
                idx = scan
                continue
        idx += 1
    return symbols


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
                    },
                    "serverInfo": {
                        "name": "cappu-lsp",
                        "version": "0.1.0",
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
            with self._lock:
                doc = self.documents.get(uri) if isinstance(uri, str) else None
                encoding = self.position_encoding
            text = doc.text if doc is not None else ""
            if not text and isinstance(uri, str):
                path = uri_to_path(uri)
                if path is not None and path.is_file():
                    try:
                        text = path.read_bytes().decode("utf-8", errors="replace")
                    except OSError:
                        text = ""
            symbols = extract_document_symbols(text, encoding)
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": symbols})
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

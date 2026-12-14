"""Run Cappu's core checks (default) or full acceptance (--full).

Every gate in the selected profile is required. Missing tools and timeouts
mean incomplete verification. Core checks never count as full acceptance.
Each run uses a new artifact directory; previously built files cannot pass it.
All acceptance gates are registered in GATES; adding a new gate requires adding
one entry there.

A full run may be scoped with --changed-since BASE. Gates that declare `paths`
then run only when a file changed since BASE matches them (or the acceptance
machinery in ALWAYS_AFFECTED changed); the others are reported as skipped with
kind "unaffected". Such a run is never complete acceptance: it sets
`affected_acceptance` instead, and CI re-derives every skip from the recorded
changed files.
"""
import argparse
import concurrent.futures
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable
import uuid

from formal.verify import coq_environment


ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "bootstrap" / "acceptance.json"
M1_MANIFEST = ROOT / "bootstrap" / "m1-cases.json"
VALID_LANES = ("a", "b", "c")
KNOWN_TOOLS = ("cargo", "rustc", "coqc", "coqchk", "cc")
# A change to the acceptance machinery itself re-runs every gate.
ALWAYS_AFFECTED = ("verify.py", "tools/", ".github/")
# Developer tooling under tools/ that does not participate in acceptance or
# compiler builds; changes limited to these paths (and docs) skip tool gates.
NON_ACCEPTANCE_TOOLING_PATHS = (
    "tools/editor/",
    "tools/lsp/",
    "tools/tests/test_lsp.py",
    "tools/tests/test_vscode_editor.py",
)
# Stage 0 sources and fixtures that the Rust-to-Coq bridges consume.
STAGE0_PATHS = ("bootstrap/", "Cargo.toml", "Cargo.lock", ".cargo/")
# Root documentation files that cannot affect any compiler build, test, or proof.
ROOT_DOC_FILES = ("README.md", "AGENTS.md", "LICENSE")


class Failure(Exception):
    def __init__(self, kind, message, *, incomplete=False):
        super().__init__(message)
        self.kind = kind
        self.incomplete = incomplete


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _prepare_command(command):
    """Return ``(exec_argv, display_argv)`` without silently altering bytes/non-UTF-8 args.

    On Windows, raw ``bytes`` or lone-surrogate arguments cannot be passed
    losslessly to ``CreateProcessW``; reject them explicitly instead of
    rewriting them via ``str(b'...')``.
    """
    exec_argv = []
    display_argv = []
    for arg in command:
        raw = os.fspath(arg) if isinstance(arg, os.PathLike) else arg
        if isinstance(raw, bytes):
            if os.name == "nt":
                raise ValueError("cannot pass raw bytes argument losslessly on Windows")
            exec_argv.append(raw)
            display_argv.append(repr(raw))
        else:
            text = raw if isinstance(raw, str) else str(raw)
            if os.name == "nt":
                try:
                    text.encode("utf-16", errors="strict")
                except UnicodeEncodeError as error:
                    raise ValueError("cannot pass lone-surrogate argument losslessly on Windows") from error
            exec_argv.append(text)
            display_argv.append(text.encode("utf-8", errors="replace").decode("utf-8"))
    return exec_argv, display_argv


def _is_tsv_safe_arg(arg):
    """Return True if *arg* can be losslessly encoded in a TSV run-batch case line."""
    if isinstance(arg, bytes):
        return False
    text = os.fspath(arg)
    if isinstance(text, bytes):
        return False
    text = str(text)
    if any(ch in text for ch in ("\t", "\n", "\r", "\x00")):
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def parse_batch_records(stdout_bytes, expected_count):
    """Strictly parse ``CAPPU-BATCH-CASE`` records from ``cappu run-batch`` stdout.

    Every byte of *stdout_bytes* must belong to a well-formed record whose
    index matches ``0 .. expected_count - 1``. Truncation, trailing garbage,
    out-of-order indices, or mismatched record counts raise
    ``Failure("batch_protocol_error", ..., incomplete=True)``.
    """
    records = []
    pos = 0
    total = len(stdout_bytes)
    while pos < total:
        nl = stdout_bytes.find(b"\n", pos)
        if nl == -1:
            raise Failure(
                "batch_protocol_error",
                f"unterminated CAPPU-BATCH-CASE header at byte {pos}",
                incomplete=True,
            )
        try:
            header = stdout_bytes[pos:nl].decode("ascii")
        except UnicodeDecodeError as error:
            raise Failure(
                "batch_protocol_error",
                f"non-ASCII CAPPU-BATCH-CASE header at byte {pos}",
                incomplete=True,
            ) from error
        fields = header.split(" ")
        if len(fields) != 5 or fields[0] != "CAPPU-BATCH-CASE" or not all(f.isdigit() for f in fields[1:]):
            raise Failure(
                "batch_protocol_error",
                f"malformed CAPPU-BATCH-CASE header: {header!r}",
                incomplete=True,
            )
        idx, exit_code, out_len, err_len = (int(f) for f in fields[1:])
        if idx != len(records):
            raise Failure(
                "batch_protocol_error",
                f"out-of-order CAPPU-BATCH-CASE index {idx}, expected {len(records)}",
                incomplete=True,
            )
        if exit_code > 255:
            raise Failure(
                "batch_protocol_error",
                f"invalid CAPPU-BATCH-CASE exit code {exit_code} for case {idx}",
                incomplete=True,
            )
        body_start = nl + 1
        out_end = body_start + out_len
        err_end = out_end + err_len
        if err_end > total:
            raise Failure(
                "batch_protocol_error",
                f"truncated CAPPU-BATCH-CASE {idx} payload (need {err_end} bytes, have {total})",
                incomplete=True,
            )
        records.append((exit_code, stdout_bytes[body_start:out_end], stdout_bytes[out_end:err_end]))
        pos = err_end
    if len(records) != expected_count:
        raise Failure(
            "batch_protocol_error",
            f"expected {expected_count} CAPPU-BATCH-CASE record(s), got {len(records)}",
            incomplete=True,
        )
    return records


class Recorder:
    def __init__(self, directory, timeout, jobs=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=False)
        self.timeout = timeout
        self.jobs = max(1, jobs if jobs is not None else default_jobs())
        self.commands = []
        self._lock = threading.Lock()
        self._prefix = ""
        # Shared by every child: at most `jobs` subprocesses run at once,
        # however gates, suites and builds nest their concurrency.
        self._slots = threading.BoundedSemaphore(self.jobs)

    def _child(self, name):
        child = object.__new__(Recorder)
        child.directory, child.timeout, child.jobs = self.directory, self.timeout, self.jobs
        child.commands, child._lock, child._prefix = [], threading.Lock(), f"{self._prefix}{name}-"
        child._slots = self._slots
        return child

    def parallel(self, tasks):
        """Run independent task functions concurrently, each on its own child recorder.

        Each task is ``(name, function)``; ``function(recorder)`` receives a
        child that shares the directory but numbers its logs ``<name>-command-NNN``.
        Afterwards the children's command records are appended in task order,
        so the report does not depend on scheduling. Every task runs to
        completion; the exception of the earliest failing task is raised.
        Returns the task results in order.
        """
        children = [self._child(name) for name, _ in tasks]
        results = [None] * len(tasks)
        errors = {}

        def work(index):
            try:
                results[index] = tasks[index][1](children[index])
            except BaseException as error:  # re-raised below in task order
                errors[index] = error

        if self.jobs == 1 or len(tasks) <= 1:
            for index in range(len(tasks)):
                work(index)
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(tasks)) as pool:
                list(pool.map(work, range(len(tasks))))
        with self._lock:
            for child in children:
                self.commands.extend(child.commands)
        if errors:
            raise errors[min(errors)]
        return results

    def run(self, command, *, expected=0, kind="gate_failure", cwd=ROOT, env=None,
            separate_stderr=False):
        exec_argv, display_argv = _prepare_command(command)
        record = self._allocate(display_argv, expected, cwd, separate_stderr)
        return self._execute(record, expected=expected, kind=kind, cwd=cwd, env=env,
                             exec_command=exec_argv)

    def run_many(self, specs):
        """Run independent commands concurrently.

        Each spec is ``(command, options)`` with the keyword options of ``run``.
        Records and log names are allocated up front in spec order, so the
        report is identical to a sequential run apart from timings. If any
        command fails, commands that have not started are recorded as
        ``not_run`` and the failure of the earliest spec is raised.
        """
        specs = [(command, dict(options)) for command, options in specs]
        prepared = [_prepare_command(command) for command, _ in specs]
        records = [self._allocate(display_argv, options.get("expected", 0), options.get("cwd", ROOT),
                                  options.get("separate_stderr", False))
                   for (_, display_argv), (_, options) in zip(prepared, specs)]
        outputs = [None] * len(specs)
        failures = {}
        stop = threading.Event()

        def work(index):
            if stop.is_set():
                records[index].update(status="not_run")
                return
            try:
                outputs[index] = self._execute(
                    records[index],
                    exec_command=prepared[index][0],
                    **self._execute_options(specs[index][1]),
                )
            except Failure as error:
                failures[index] = error
                stop.set()

        if self.jobs == 1 or len(specs) <= 1:
            for index in range(len(specs)):
                work(index)
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.jobs) as pool:
                list(pool.map(work, range(len(specs))))
        if failures:
            raise failures[min(failures)]
        return outputs

    @staticmethod
    def _execute_options(options):
        return {key: options[key] for key in ("expected", "kind", "cwd", "env") if key in options}

    def _allocate(self, command, expected, cwd, separate_stderr):
        allowed = (expected,) if type(expected) is int else expected
        if not isinstance(allowed, tuple) or not allowed or any(type(code) is not int for code in allowed):
            raise ValueError("expected must be an exit code or a nonempty tuple of exit codes")
        command = [arg if isinstance(arg, str) else str(arg) for arg in command]
        with self._lock:
            log = self.directory / f"{self._prefix}command-{len(self.commands):03d}.log"
            record = {"command": command, "cwd": str(cwd), "expected_exit": expected,
                      "log": log.name}
            self.commands.append(record)
        if separate_stderr:
            record["stderr_log"] = log.with_suffix(".stderr.log").name
        return record

    def _execute(self, record, *, expected=0, kind="gate_failure", cwd=ROOT, env=None,
                 exec_command=None):
        command = record["command"] if exec_command is None else exec_command
        log = self.directory / record["log"]
        stderr_log = self.directory / record["stderr_log"] if "stderr_log" in record else None
        self._slots.acquire()
        started = time.monotonic()
        try:
            result = subprocess.run(command, cwd=cwd, env=env, timeout=self.timeout,
                                    stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE if stderr_log is not None else subprocess.STDOUT)
        except FileNotFoundError as error:
            record.update(status="incomplete", kind="tool_missing", error=str(error))
            raise Failure("tool_missing", str(error), incomplete=True) from error
        except subprocess.TimeoutExpired as error:
            log.write_bytes(error.stdout or b"")
            if stderr_log is not None:
                stderr_log.write_bytes(error.stderr or b"")
            record.update(status="incomplete", kind="timeout")
            raise Failure("timeout", f"command exceeded {self.timeout}s: {record['command']}", incomplete=True) from error
        finally:
            record["seconds"] = round(time.monotonic() - started, 3)
            self._slots.release()
        log.write_bytes(result.stdout)
        if stderr_log is not None:
            stderr_log.write_bytes(result.stderr)
        record["exit"] = result.returncode
        output = result.stdout.decode("utf-8", errors="replace")
        allowed = (expected,) if type(expected) is int else expected
        if result.returncode not in allowed:
            combined = output + (result.stderr.decode("utf-8", errors="replace") if stderr_log is not None else "")
            markers = re.findall(r"verification\[([a-z_]+)\]", combined)
            category = markers[-1] if markers else kind
            record.update(status="failed", kind=category)
            raise Failure(category, f"expected exit {expected}, got {result.returncode}; see {log}")
        record["status"] = "passed"
        return output

    def run_batch(self, binary, program, cases, *, cwd=ROOT, env=None, allow_retry=False):
        """Run many ``cappu run`` cases against one *program* via ``cappu run-batch``.

        Each entry in *cases* is ``(args, options)`` where *args* are the CLI
        arguments following ``[binary, "run", program]`` and *options* accepts
        ``expected`` (default ``0``), ``kind`` (default ``"gate_failure"``),
        and ``separate_stderr`` (default ``False``).

        - Only cases with ``separate_stderr=True`` are batched, because
          ``cappu run-batch`` captures stdout and stderr separately whereas
          ``Recorder.run(..., separate_stderr=False)`` merges them in
          chronological order (``stderr=STDOUT``). Cases with
          ``separate_stderr=False`` fall back to individual ``cappu run``
          before execution so combined-stream order stays byte-identical.
        - Cases whose arguments cannot be losslessly represented in TSV (tabs,
          newlines, NULs, non-UTF-8/bytes, or a single empty-string arg) fall
          back individually to ``cappu run`` without altering arguments.
        - Per-case logs, exit codes, and failure categories are recorded
          separately; batch wall time is recorded only on the transport record
          (never averaged across cases).
        - Transport/protocol/timeout failures mark incomplete cases and fail
          without retrying by default; only ``allow_retry=True`` falls back to
          individual ``run`` calls while preserving the failed batch attempt.
        """
        normalized = [(list(args), dict(options)) for args, options in cases]
        if not normalized:
            return []
        for args, options in normalized:
            if "cwd" in options and options["cwd"] != cwd:
                raise ValueError("run_batch cases must share the same cwd")
            if "env" in options and options["env"] != env:
                raise ValueError("run_batch cases must share the same env")

        outputs = [None] * len(normalized)
        case_records = []
        case_exec_argvs = []
        segments = []  # list of ("batch" | "single", [indices]) in exact input order

        for idx, (args, options) in enumerate(normalized):
            expected = options.get("expected", 0)
            separate_stderr = options.get("separate_stderr", False)
            cmd = [binary, "run", program, *args]
            exec_argv, display_argv = _prepare_command(cmd)
            can_batch = separate_stderr and all(_is_tsv_safe_arg(a) for a in args)
            if can_batch and len(args) == 1 and str(os.fspath(args[0])) == "":
                can_batch = False
            rec = self._allocate(display_argv, expected, cwd, separate_stderr)
            case_records.append(rec)
            case_exec_argvs.append(exec_argv)
            if can_batch:
                if segments and segments[-1][0] == "batch":
                    segments[-1][1].append(idx)
                else:
                    segments.append(("batch", [idx]))
            else:
                segments.append(("single", [idx]))

        def _mark_remaining_not_run(seg_pos):
            for _, rem_indices in segments[seg_pos + 1:]:
                for r_idx in rem_indices:
                    case_records[r_idx].update(status="not_run")

        for seg_pos, (seg_kind, seg_indices) in enumerate(segments):
            if seg_kind == "single":
                idx = seg_indices[0]
                _, options = normalized[idx]
                try:
                    outputs[idx] = self._execute(
                        case_records[idx],
                        expected=options.get("expected", 0),
                        kind=options.get("kind", "gate_failure"),
                        cwd=cwd,
                        env=env,
                        exec_command=case_exec_argvs[idx],
                    )
                except Failure:
                    _mark_remaining_not_run(seg_pos)
                    raise
                continue

            with self._lock:
                batch_tag = f"{self._prefix}batch-{len(self.commands):03d}"
            cases_file = self.directory / f"{batch_tag}.cases.tsv"
            lines = [
                "\t".join(str(os.fspath(a)) for a in normalized[idx][0]) + "\n"
                for idx in seg_indices
            ]
            cases_file.write_text("".join(lines), encoding="utf-8", newline="")
            transport_cmd = [str(binary), "run-batch", str(program), str(cases_file)]
            transport_rec = self._allocate(transport_cmd, 0, cwd, True)
            transport_rec.update(
                batch_transport=True,
                batch_cases=len(seg_indices),
                cases_file=cases_file.name,
            )
            transport_log = self.directory / transport_rec["log"]
            transport_err_log = self.directory / transport_rec["stderr_log"]

            batch_failure = None
            retryable = False
            batch_timeout = self.timeout * len(seg_indices)
            self._slots.acquire()
            started = time.monotonic()
            try:
                result = subprocess.run(
                    transport_cmd,
                    cwd=cwd,
                    env=env,
                    timeout=batch_timeout,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
            except FileNotFoundError as error:
                transport_rec.update(status="incomplete", kind="tool_missing", error=str(error))
                batch_failure = Failure("tool_missing", str(error), incomplete=True)
            except subprocess.TimeoutExpired as error:
                transport_log.write_bytes(error.stdout or b"")
                transport_err_log.write_bytes(error.stderr or b"")
                transport_rec.update(status="incomplete", kind="timeout")
                batch_failure = Failure(
                    "timeout",
                    f"batch exceeded {batch_timeout}s ({len(seg_indices)} cases): {transport_cmd}",
                    incomplete=True,
                )
                retryable = True
            finally:
                transport_rec["seconds"] = round(time.monotonic() - started, 3)
                self._slots.release()

            parsed = None
            if batch_failure is None:
                transport_log.write_bytes(result.stdout)
                transport_err_log.write_bytes(result.stderr)
                transport_rec["exit"] = result.returncode
                if result.returncode != 0 or result.stderr:
                    transport_rec.update(status="incomplete", kind="batch_transport_error")
                    batch_failure = Failure(
                        "batch_transport_error",
                        f"run-batch transport failed (exit {result.returncode}, stderr {len(result.stderr)}B); see {transport_err_log}",
                        incomplete=True,
                    )
                    retryable = True
                else:
                    try:
                        parsed = parse_batch_records(result.stdout, len(seg_indices))
                    except Failure as error:
                        transport_rec.update(status="incomplete", kind=error.kind)
                        batch_failure = error
                        retryable = True

            if batch_failure is not None:
                for idx in seg_indices:
                    case_records[idx].update(
                        status="incomplete",
                        kind=batch_failure.kind,
                        batch_log=transport_rec["log"],
                    )
                if allow_retry and retryable:
                    for pos_in_seg, idx in enumerate(seg_indices):
                        args, options = normalized[idx]
                        try:
                            outputs[idx] = self.run(
                                [binary, "run", program, *args],
                                expected=options.get("expected", 0),
                                kind=options.get("kind", "gate_failure"),
                                cwd=cwd,
                                env=env,
                                separate_stderr=options.get("separate_stderr", False),
                            )
                        except Failure:
                            _mark_remaining_not_run(seg_pos)
                            raise
                else:
                    _mark_remaining_not_run(seg_pos)
                    raise batch_failure
            else:
                transport_rec["status"] = "passed"
                seg_failures = {}
                for b_pos, idx in enumerate(seg_indices):
                    exit_code, case_out, case_err = parsed[b_pos]
                    _, options = normalized[idx]
                    expected = options.get("expected", 0)
                    kind = options.get("kind", "gate_failure")
                    rec = case_records[idx]
                    rec.update(batch_log=transport_rec["log"], batch_index=b_pos, exit=exit_code)
                    log = self.directory / rec["log"]
                    log.write_bytes(case_out)
                    (self.directory / rec["stderr_log"]).write_bytes(case_err)
                    output = case_out.decode("utf-8", errors="replace")
                    allowed = (expected,) if type(expected) is int else expected
                    if exit_code not in allowed:
                        combined = (case_out + case_err).decode("utf-8", errors="replace")
                        markers = re.findall(r"verification\[([a-z_]+)\]", combined)
                        category = markers[-1] if markers else kind
                        rec.update(status="failed", kind=category)
                        seg_failures[idx] = Failure(
                            category,
                            f"expected exit {expected}, got {exit_code}; see {log}",
                        )
                    else:
                        rec["status"] = "passed"
                        outputs[idx] = output
                if seg_failures:
                    _mark_remaining_not_run(seg_pos)
                    raise seg_failures[min(seg_failures)]

        return outputs


def default_jobs(environ=None):
    """Worker count for independent native builds (``CAPPU_VERIFY_JOBS`` overrides)."""
    value = (os.environ if environ is None else environ).get("CAPPU_VERIFY_JOBS")
    if value:
        try:
            jobs = int(value)
        except ValueError:
            jobs = 0
        if jobs < 1:
            raise SystemExit(f"CAPPU_VERIFY_JOBS must be a positive integer, got {value!r}")
        return jobs
    return os.cpu_count() or 1


def native_acceptance(recorder, binary, cc):
    cases = []
    for path in (MANIFEST, M1_MANIFEST):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        cases.extend(manifest["cases"])
    records = []
    names = set()
    for case in cases:
        name = case["name"]
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in names:
            raise Failure("manifest_error", f"invalid or duplicate fixture name: {name}")
        names.add(name)
        source = (ROOT / case["source"]).resolve()
        if not source.is_relative_to(ROOT) or not source.is_file():
            raise Failure("manifest_error", f"invalid source path: {source}")
        decision = case["decision"]
        if decision not in {"accepted", "invalid", "unsupported"}:
            raise Failure("manifest_error", f"invalid fixture decision: {decision}")
        item = {"name": name, "source": case["source"], "source_sha256": digest(source),
                "decision": decision, "traces": []}
        records.append(item)
        output = recorder.run([binary, "check", source],
                              expected={"accepted": 0, "invalid": 1, "unsupported": 2}[decision],
                              kind="decision_mismatch")
        if case.get("diagnostic") and case["diagnostic"] not in output:
            raise Failure("decision_mismatch", f"{name}: expected {case['diagnostic']}")
        bindings = [arg for pair in sorted(case.get("bindings", {}).items())
                    for arg in ("--bind", "=".join(pair))]
        target = recorder.directory / f"{name}{'.exe' if os.name == 'nt' else ''}"
        if decision != "accepted":
            recorder.run([binary, "build", source, "-o", target, *bindings],
                         expected=1 if decision == "invalid" else 2, kind="decision_mismatch")
            if target.exists() or target.with_suffix(".c").exists():
                raise Failure("artifact_failure", f"{name}: rejected source produced artifacts")
            continue
        recorder.run([binary, "build", source, "-o", target, "--cc", cc, *bindings],
                     kind="native_build_failure")
        if not target.is_file() or not target.with_suffix(".c").is_file():
            raise Failure("artifact_failure", f"{name}: missing native artifacts")
        item.update(binary=target.name, binary_sha256=digest(target),
                    c_sha256=digest(target.with_suffix(".c")))
        for trace in case["traces"]:
            choices = trace["choices"]
            interpreted = json.loads(recorder.run(
                [binary, "run", source, *bindings, "--choices", choices], kind="execution_failure"))
            native = json.loads(recorder.run(
                [target, "--choices", choices], kind="execution_failure"))
            # Both implementations must satisfy the fixed manifest, independently.
            if interpreted != trace["outcome"] or native != trace["outcome"]:
                raise Failure("outcome_mismatch", f"{name}/{choices}: outcome differs from fixed expectation")
            item["traces"].append({"choices": choices, "outcome": native, "status": "passed"})
        if case.get("standalone"):
            isolated = recorder.directory / f"{name}-standalone"
            isolated.mkdir()
            copied = isolated / target.name
            shutil.copy2(target, copied)
            trace = case["traces"][-1]
            result = recorder.run([copied, "--choices", trace["choices"]], cwd=isolated,
                                  env={**os.environ, "PATH": ""}, kind="standalone_failure")
            if json.loads(result) != trace["outcome"]:
                raise Failure("outcome_mismatch", f"{name}: standalone outcome mismatch")
            item["standalone"] = "passed"
    return records


@dataclass
class GateContext:
    recorder: Recorder
    report: dict
    binary: Path
    cc: str
    root: Path = ROOT


@dataclass(frozen=True)
class Gate:
    name: str
    run: Callable[[GateContext], None]
    dependencies: tuple[str, ...] = ()
    lanes: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    description: str = ""
    core: bool = False
    # Empty: the gate always runs. Otherwise a scoped full run skips it unless
    # a changed path matches ("dir/" matches by prefix, anything else exactly).
    paths: tuple[str, ...] = ()


def path_matches(path, patterns):
    return any(path.startswith(pattern) if pattern.endswith("/") else path == pattern
               for pattern in patterns)


def is_tooling_path(path):
    """Whether `path` is non-acceptance developer tooling (editor/LSP and its tests)."""
    return path_matches(path, NON_ACCEPTANCE_TOOLING_PATHS)


def is_always_affected(path):
    """Whether `path` belongs to the acceptance machinery itself."""
    if is_tooling_path(path):
        return False
    return path_matches(path, ALWAYS_AFFECTED)


def is_doc_path(path):
    """Whether `path` is a tracked documentation file that affects no code, test, or proof."""
    if is_always_affected(path):
        return False
    if path in ROOT_DOC_FILES:
        return True
    if path.startswith("docs/") and path.endswith(".md"):
        return True
    parts = path.split("/")
    return len(parts) == 2 and parts[1] == "README.md"


def docs_only(changed):
    """Whether `changed` is a non-empty set of pure documentation files."""
    return bool(changed) and all(is_doc_path(path) for path in changed)


def docs_or_tooling_only(changed):
    """Whether `changed` only touches docs and/or non-acceptance developer tooling."""
    return bool(changed) and all(is_doc_path(path) or is_tooling_path(path) for path in changed)


def affected(gate, changed):
    """Whether `gate` must run when `changed` (None means unknown) files changed."""
    if changed is None:
        return True
    if docs_or_tooling_only(changed):
        return not gate.tools
    if not gate.paths:
        return True
    return any(is_always_affected(path) or path_matches(path, gate.paths) for path in changed)


def _command_gate(name, command, *, dependencies=(), lanes=(), tools=(),
                  kind="gate_failure", on_pass=None, description="", core=False, paths=()):
    def run(ctx):
        resolved = command(ctx) if callable(command) else command
        ctx.recorder.run(resolved, kind=kind)
        if on_pass is not None:
            on_pass(ctx)

    return Gate(name=name, run=run, dependencies=tuple(dependencies),
                lanes=tuple(lanes), tools=tuple(tools), description=description, core=core,
                paths=tuple(paths))


def _f0_gate(name, module_name, report_key, *, fixture_component=None,
             dependencies=("release",), lanes=("a",), tools=("cc",), description=""):
    def run(ctx):
        if fixture_component is not None:
            verify_lexer = importlib.import_module("compiler.verify_lexer")
            manifests = ctx.report.setdefault("f0_manifest_sha256", {})
            manifests[fixture_component] = digest(verify_lexer.manifest_path(fixture_component))
        module = importlib.import_module(module_name)
        ctx.report[report_key] = module.accept(ctx.recorder, ctx.binary, ctx.cc)

    return Gate(name=name, run=run, dependencies=tuple(dependencies),
                lanes=tuple(lanes), tools=tuple(tools), description=description)


def _record_compiler_sha256(ctx):
    ctx.report["compiler_sha256"] = digest(ctx.binary)


def _run_native_fixtures(ctx):
    ctx.report["native"] = native_acceptance(ctx.recorder, ctx.binary, ctx.cc)


def _run_aggregate_projection(ctx):
    module = importlib.import_module("formal.verify_aggregate")
    ctx.report["aggregate_calls"] = module.accept(ctx.recorder, ctx.binary)


def _run_analysis_scale(ctx):
    module = importlib.import_module("compiler.verify_scale")
    ctx.report["f0_scale_manifest_sha256"] = digest(module.FIXTURES)
    ctx.report["f0_scale"] = module.accept(ctx.recorder, ctx.binary, ctx.cc)


def _run_expression_origins(ctx):
    module = importlib.import_module("compiler.verify_origins")
    ctx.report["f0_origins_manifest_sha256"] = digest(module.FIXTURES)
    ctx.report["f0_origins"] = module.accept(ctx.recorder, ctx.binary, ctx.cc)


def _run_cappu_c11(ctx):
    module = importlib.import_module("compiler.verify_c11")
    manifest = module.reference.FIXTURES
    if json.loads(manifest.read_text(encoding="utf-8")).get("implementation_status") != "active":
        raise Failure("manifest_error", "Cappu C11 production fixtures must be active")
    ctx.report["f0_c11_manifest_sha256"] = digest(manifest)
    ctx.report["f0_c11"] = {}
    module.accept(ctx.recorder, ctx.binary, ctx.cc, ctx.report["f0_c11"])


def _run_control_flow(ctx):
    module = importlib.import_module("compiler.verify_control")
    ctx.report["f0_control_manifest_sha256"] = digest(module.FIXTURES)
    ctx.report["f0_control_diagnostics_sha256"] = digest(module.DIAGNOSTICS)
    ctx.report["f0_control"] = {}
    module.accept(ctx.recorder, ctx.binary, ctx.cc, ctx.report["f0_control"])


def _run_aggregate_c11(ctx):
    module = importlib.import_module("compiler.verify_aggregate_c11")
    manifests = (module.FIXTURES, module.verify_ir.FIXTURES, module.verify_moves.FIXTURES,
                 ctx.root / "compiler/fixtures/aggregate-layout/cases.json",
                 module.scalar.FIXTURES, module.reference.FIXTURES)
    ctx.report["f0_aggregate_c11_manifests"] = {
        path.relative_to(ctx.root).as_posix(): digest(path) for path in manifests
    }
    ctx.report["f0_aggregate_c11"] = {}
    module.accept(ctx.recorder, ctx.binary, ctx.cc, ctx.report["f0_aggregate_c11"])
def _run_module_graph(ctx):
    module = importlib.import_module("compiler.verify_module_graph")
    ctx.report["f0_module_graph_manifest_sha256"] = digest(module.FIXTURES)
    ctx.report["f0_module_graph"] = module.accept(ctx.recorder, ctx.binary, ctx.cc)


RESOURCE_CHECK_SUITES = (
    ("parser", "compiler.verify_resource_parser"),
    ("ownership-parser", "compiler.verify_ownership_parser"),
    ("signatures", "compiler.verify_resource_signatures"),
    ("binding", "compiler.verify_resource_binding"),
    ("model", "compiler.verify_resource_model"),
    ("variant-parser", "compiler.verify_variant_parser"),
    ("variant-types", "compiler.verify_variant_types"),
    ("variant-reference", "compiler.verify_variant_reference"),
    ("variant-model", "compiler.verify_variant_model"),
    ("typing", "compiler.verify_resource_typing"),
    ("storage", "compiler.verify_resource_storage"),
    ("contracts", "compiler.verify_resource_contracts"),
    ("moves", "compiler.verify_resource_moves"),
    ("flow", "compiler.verify_resource_flow"),
    ("destructors", "compiler.verify_resource_destructors"),
    ("cleanup-ir", "compiler.verify_cleanup_ir"),
    ("resource-c11", "compiler.verify_resource_c11"),
)

# Disjoint, exhaustive partition of RESOURCE_CHECK_SUITES into parallel CI gates.
# Timed against full CI run 49121766206 so no single runner bottlenecks on flow (~2836 cmd-s).
RESOURCE_CHECK_GROUPS = {
    "f0-resource-frontend": (
        "parser",
        "ownership-parser",
        "signatures",
        "binding",
        "model",
        "variant-parser",
        "variant-types",
        "variant-reference",
        "variant-model",
    ),
    "f0-resource-analysis": (
        "typing",
        "storage",
        "contracts",
        "moves",
        "destructors",
        "cleanup-ir",
        "resource-c11",
    ),
    "f0-resource-flow": (
        "flow",
    ),
}


def validate_resource_groups(groups=RESOURCE_CHECK_GROUPS, suites=RESOURCE_CHECK_SUITES):
    suite_names = [name for name, _ in suites]
    suite_set = set(suite_names)
    assigned = []
    for gate_name, members in groups.items():
        if not members:
            raise Failure("registry_error", f"resource check group {gate_name!r} has no suites")
        for member in members:
            if member not in suite_set:
                raise Failure("registry_error", f"resource check group {gate_name!r} references unknown suite {member!r}")
            if member in assigned:
                raise Failure("registry_error", f"resource suite {member!r} assigned to multiple groups")
            assigned.append(member)
    missing = [name for name in suite_names if name not in assigned]
    if missing:
        raise Failure("registry_error", f"resource suites missing from RESOURCE_CHECK_GROUPS: {missing}")


def _run_resource_suite_group(ctx, gate_name, suite_names):
    suite_map = dict(RESOURCE_CHECK_SUITES)
    selected = [(name, suite_map[name]) for name in suite_names]
    result = {
        "status": "incomplete",
        "scope": "single-file resource frontend with explicit host bindings",
        "source_frontend_verified": False,
        "user_resource_codegen_verified": False,
        "manifests": {},
        "suites": {},
    }
    ctx.report[gate_name.replace("-", "_")] = result
    tasks = []
    for name, module_name in selected:
        module = importlib.import_module(module_name)
        result["manifests"][name] = {"fixtures_sha256": digest(module.FIXTURES)}
        if hasattr(module, "OVERLAP"):
            result["manifests"][name]["overlap_sha256"] = digest(module.OVERLAP)
        observed = {}
        result["suites"][name] = observed
        tasks.append((name, lambda recorder, accept=module.accept, observed=observed:
                      accept(recorder, ctx.binary, ctx.cc, observed)))
    print(f"  {gate_name}: {len(tasks)} suite(s) in parallel", flush=True)
    # The suites are independent; each writes only its own directory and result.
    parallel = getattr(ctx.recorder, "parallel", None)
    if parallel is not None:
        parallel(tasks)
    else:
        for _, task in tasks:
            task(ctx.recorder)
    for name, observed in result["suites"].items():
        if observed.get("status") != "passed":
            raise Failure("incomplete_evidence", f"resource suite {name} did not finish", incomplete=True)
    result.update(status="passed", source_frontend_verified=True)


def _run_resource_frontend(ctx):
    _run_resource_suite_group(ctx, "f0-resource-frontend", RESOURCE_CHECK_GROUPS["f0-resource-frontend"])


def _run_resource_analysis(ctx):
    _run_resource_suite_group(ctx, "f0-resource-analysis", RESOURCE_CHECK_GROUPS["f0-resource-analysis"])


def _run_resource_flow(ctx):
    _run_resource_suite_group(ctx, "f0-resource-flow", RESOURCE_CHECK_GROUPS["f0-resource-flow"])


def _run_interface(ctx):
    module = importlib.import_module("compiler.verify_interface")
    ctx.report["f0_interface_manifest_sha256"] = digest(module.FIXTURES)
    ctx.report["f0_interface"] = module.accept(ctx.recorder, ctx.binary, ctx.cc)


def _run_stage0_interface(ctx):
    module = importlib.import_module("compiler.verify_interface_stage0")
    ctx.report["stage0_interface_manifest_sha256"] = digest(module.FIXTURES)
    ctx.report["stage0_interface"] = module.accept(ctx.recorder, ctx.binary)


def _run_tools_tests(ctx):
    tests_dir = ctx.root / "tools" / "tests"
    targets = sorted(
        path.relative_to(ctx.root).as_posix()
        for path in tests_dir.glob("test_*.py")
        if not path.name.startswith("test_verify") and not path.name.startswith("test_coq")
    )
    if not targets:
        return
    ctx.recorder.run([sys.executable, "-m", "unittest", *targets], kind="gate_failure")


def _run_multifile_build(ctx):
    module = importlib.import_module("compiler.verify_multifile_build")
    ctx.report["f0_multifile_build_manifest_sha256"] = digest(module.FIXTURES)
    ctx.report["f0_multifile_build"] = module.accept(ctx.recorder, ctx.binary, ctx.cc)


# Single registry of all acceptance gates. Adding a gate only adds one entry here.
GATES = (
    _command_gate(
        "verifier-core",
        [sys.executable, "-m", "unittest", "discover", "-s", "tools/tests", "-p", "test_verify*.py"],
        lanes=("c",), core=True,
        description="Tool-independent acceptance driver and report failure-path tests",
    ),
    _command_gate(
        "docs-check",
        [sys.executable, "tools/check_docs.py"],
        lanes=("c",), core=True,
        description="Local Markdown link, heading anchor, and forbidden build/ reference check",
    ),
    Gate(
        name="tools-tests",
        run=_run_tools_tests,
        lanes=("c",), core=True,
        description="Tool-free Python unit tests for editor, LSP, and tooling helpers",
    ),
    _command_gate(
        "verifier-tests",
        [sys.executable, "-m", "unittest", "discover", "-s", "tools/tests"],
        lanes=("c",),
        tools=("coqc", "coqchk"),
        paths=("formal/",),
        description="Acceptance driver failure-path and Coq assumption audit tests",
    ),
    _command_gate(
        "compiler-tests",
        [sys.executable, "-m", "unittest", "discover", "-s", "compiler/tests"],
        lanes=("a",), core=True,
        description="Tool-independent compiler acceptance controls",
    ),
    _command_gate(
        "rust-format",
        ["cargo", "fmt", "--all", "--", "--check"],
        lanes=("b",),
        tools=("cargo", "rustc"),
        description="Rust formatting check for stage 0",
        core=True,
    ),
    _command_gate(
        "rust-clippy",
        ["cargo", "clippy", "--workspace", "--all-targets", "--offline", "--", "-D", "warnings"],
        lanes=("b",),
        tools=("cargo", "rustc"),
        description="Strict Clippy lint check for stage 0",
        core=True,
    ),
    _command_gate(
        "rust-core-tests",
        ["cargo", "test", "--lib", "--test", "core", "--offline"],
        lanes=("b",), tools=("cargo", "rustc"), core=True,
        description="Stage 0 frontend, ownership and interpreter smoke tests (no C/Coq)",
    ),
    _command_gate(
        "rust-tests",
        ["cargo", "test", "--workspace", "--offline"],
        lanes=("b",),
        tools=("cargo", "rustc"),
        description="Stage 0 Rust unit and integration tests",
    ),
    _command_gate(
        "release",
        ["cargo", "build", "--release", "--offline"],
        lanes=("a", "b", "c"),
        tools=("cargo", "rustc"),
        on_pass=_record_compiler_sha256,
        description="Stage 0 release compiler build",
    ),
    Gate(
        name="native-fixtures",
        run=_run_native_fixtures,
        dependencies=("release",),
        lanes=("b",),
        tools=("cc",),
        description="M0 and M1 bootstrap interpreter vs standalone native acceptance",
    ),
    _f0_gate(
        "f0-lexer",
        "compiler.verify_lexer",
        "f0_lexer",
        fixture_component="lexer",
        description="F0 Cappu lexer component acceptance",
    ),
    _f0_gate(
        "f0-parser",
        "compiler.verify_parser",
        "f0_parser",
        fixture_component="parser",
        description="F0 Cappu parser component acceptance",
    ),
    _f0_gate(
        "f0-binding",
        "compiler.verify_binding",
        "f0_binding",
        fixture_component="binding",
        description="F0 Cappu name and signature binding acceptance",
    ),
    _f0_gate(
        "f0-typed",
        "compiler.verify_typed",
        "f0_typed",
        fixture_component="typed",
        description="F0 Cappu scalar typed IR acceptance",
    ),
    Gate(
        name="f0-analysis-scale", run=_run_analysis_scale,
        dependencies=("release",), lanes=("a",), tools=("cc",),
        description="Fixed-fuel F0 analysis scale regressions in VM and standalone native execution",
    ),
    _f0_gate(
        "f0-driver",
        "compiler.verify_driver",
        "f0_driver",
        fixture_component="parser",
        description="F0 Cappu standalone file driver acceptance",
    ),
    Gate(
        name="f0-origins", run=_run_expression_origins,
        dependencies=("release",), lanes=("a",), tools=("cc",),
        description="Expression-origin metadata and runtime trap reference in VM and native execution",
    ),
    Gate(
        name="f0-c11", run=_run_cappu_c11,
        dependencies=("release",), lanes=("a",), tools=("cc",),
        description="Actual Cappu C11 generation, C compilation and standalone execution against fixed scalar cases",
    ),
    Gate(
        name="f0-control", run=_run_control_flow,
        dependencies=("release",), lanes=("a",), tools=("cc",),
        description="Control-flow IR dataflow and replay, actual Cappu C11 generation and standalone execution",
    ),
    Gate(
        name="f0-aggregate-c11", run=_run_aggregate_c11,
        dependencies=("release",), lanes=("a",), tools=("cc",),
        description="Move-checked aggregate C11 generation and actual optimized standalone user execution",
    ),
    Gate(
        name="f0-module-graph",
        run=_run_module_graph,
        dependencies=("release",),
        lanes=("c",),
        tools=("cc",),
        description="F0 Cappu A5.1 manifest and module dependency graph differential acceptance",
    ),
    Gate(
        name="f0-resource-frontend", run=_run_resource_frontend,
        dependencies=("release",), lanes=("a",), tools=("cc",),
        description="Resource frontend parser, ownership-parser, signatures, binding, and model suites with VM/native queries",
    ),
    Gate(
        name="f0-resource-analysis", run=_run_resource_analysis,
        dependencies=("release",), lanes=("a",), tools=("cc",),
        description="Resource typing, storage, contracts, moves, destructors, cleanup-ir, and resource-c11 suites with VM/native queries",
    ),
    Gate(
        name="f0-resource-flow", run=_run_resource_flow,
        dependencies=("release",), lanes=("a",), tools=("cc",),
        description="Resource flow and capability-overlap suites with actual VM/native queries and private-owner controls",
    ),
    Gate(
        name="f0-interface",
        run=_run_interface,
        dependencies=("release",),
        lanes=("c",),
        tools=("cc",),
        description="F0 Cappu A5.2 J1 v1 interface artifact reader, emitter, and provenance verification",
    ),
    Gate(
        name="stage0-interface",
        run=_run_stage0_interface,
        dependencies=("release",),
        lanes=("b",),
        tools=("cargo", "rustc"),
        description="Stage 0 B6 J1 v1 interface reader and writer on the shared A5.2 golden suite",
    ),
    _f0_gate(
        "f0-diff",
        "tools.f0_diff",
        "f0_diff",
        lanes=("a", "c"),
        description="Stage 0 vs native F0 B02 differential verdict check",
    ),
    Gate(
        name="f0-multifile-build",
        run=_run_multifile_build,
        dependencies=("release",),
        lanes=("c",),
        tools=("cc",),
        description="F0 Cappu A5.3 multi-file build driver, C11 compilation, and J2 artifact preservation",
    ),
    _command_gate(
        "coq-projection",
        lambda ctx: [sys.executable, "formal/verify_bootstrap.py", "--cappu", ctx.binary],
        dependencies=("release",),
        lanes=("c",),
        tools=("coqc", "coqchk"),
        kind="proof_failure",
        paths=("formal/", *STAGE0_PATHS),
        description="Rust-to-Coq P1 projection and R06 direct-call proof bridge",
    ),
    Gate(
        name="coq-aggregate", run=_run_aggregate_projection,
        dependencies=("release",), lanes=("c",), tools=("coqc", "coqchk"),
        paths=("formal/", *STAGE0_PATHS),
        description="Raw aggregate signature structure and decision oracles, generated Coq and closed audit",
    ),
    _command_gate(
        "coq-core",
        [sys.executable, "formal/verify.py"],
        lanes=("c",),
        tools=("coqc", "coqchk"),
        kind="proof_failure",
        paths=("formal/",),
        description="Full ResourceCore Coq proofs and closed-context coqchk audit",
    ),
)


_DEFAULT_GATES = GATES

# Disjoint, exhaustive partition of GATES for parallel CI Full runners.
# Each shard owns the listed gates and automatically runs their prerequisites
# (e.g. `release` for F0 shards); validate_shards() ensures exact coverage.
FULL_SHARDS = {
    "core-rust-coq": (
        "verifier-core",
        "docs-check",
        "tools-tests",
        "verifier-tests",
        "compiler-tests",
        "rust-format",
        "rust-clippy",
        "rust-core-tests",
        "rust-tests",
        "release",
        "native-fixtures",
        "coq-projection",
        "coq-aggregate",
        "coq-core",
    ),
    "f0-frontend": (
        "f0-lexer",
        "f0-parser",
        "f0-binding",
        "f0-typed",
        "f0-analysis-scale",
        "f0-driver",
        "f0-origins",
        "f0-diff",
    ),
    "f0-codegen": (
        "f0-c11",
        "f0-control",
        "f0-aggregate-c11",
        "f0-resource-frontend",
        "f0-module-graph",
        "f0-interface",
        "stage0-interface",
        "f0-multifile-build",
    ),
    "f0-resources-analysis": (
        "f0-resource-analysis",
    ),
    "f0-resources-flow": (
        "f0-resource-flow",
    ),
}


def validate_shards(shards=FULL_SHARDS, gates=GATES):
    if not shards:
        raise Failure("registry_error", "FULL_SHARDS must not be empty")
    gate_names = {gate.name for gate in gates}
    assigned = set()
    for shard_name, owned in shards.items():
        if not re.fullmatch(r"[a-z][a-z0-9-]*", shard_name):
            raise Failure("registry_error", f"invalid shard name: {shard_name}")
        if not owned:
            raise Failure("registry_error", f"shard {shard_name} must own at least one gate")
        for name in owned:
            if name not in gate_names:
                raise Failure("registry_error", f"shard {shard_name} references unknown gate: {name}")
            if name in assigned:
                raise Failure("registry_error", f"gate {name} is assigned to multiple shards")
            assigned.add(name)
    missing = [gate.name for gate in gates if gate.name not in assigned]
    if missing:
        raise Failure("registry_error", f"gates missing from FULL_SHARDS: {missing}")
    return shards


def shard_gates(shard_name, *, shards=FULL_SHARDS, gates=GATES):
    validate_registry(gates)
    validate_shards(shards, gates)
    if shard_name not in shards:
        raise ValueError(f"unknown shard {shard_name!r}; expected one of {list(shards)}")
    return resolve_gates(names=shards[shard_name], gates=gates)


def validate_registry(gates=GATES):
    if not gates:
        raise Failure("registry_error", "gate registry must not be empty")
    seen = set()
    scoped = {}
    uses_tools = {}
    for gate in gates:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", gate.name) or gate.name in seen:
            raise Failure("registry_error", f"invalid or duplicate gate name: {gate.name}")
        unknown_deps = [dep for dep in gate.dependencies if dep not in seen]
        if unknown_deps:
            raise Failure("registry_error",
                          f"gate {gate.name} depends on unknown or later gates: {unknown_deps}")
        scoped_deps = [dep for dep in gate.dependencies if scoped[dep]]
        if scoped_deps:
            raise Failure("registry_error",
                          f"gate {gate.name} depends on path-scoped gates: {scoped_deps}")
        tool_deps = [dep for dep in gate.dependencies if uses_tools[dep]]
        if not gate.tools and tool_deps:
            raise Failure("registry_error",
                          f"tool-free gate {gate.name} depends on tool gates: {tool_deps}")
        bad_paths = [path for path in gate.paths
                     if not path or path.startswith("/") or "\\" in path or ".." in path.split("/")]
        if bad_paths:
            raise Failure("registry_error", f"gate {gate.name} has invalid paths: {bad_paths}")
        unknown_lanes = [lane for lane in gate.lanes if lane not in VALID_LANES]
        if unknown_lanes:
            raise Failure("registry_error", f"gate {gate.name} has unknown lanes: {unknown_lanes}")
        unknown_tools = [tool for tool in gate.tools if tool not in KNOWN_TOOLS]
        if unknown_tools:
            raise Failure("registry_error", f"gate {gate.name} has unknown tools: {unknown_tools}")
        seen.add(gate.name)
        scoped[gate.name] = bool(gate.paths)
        uses_tools[gate.name] = bool(gate.tools)
    if gates is _DEFAULT_GATES:
        validate_shards(FULL_SHARDS, gates)
        validate_resource_groups(RESOURCE_CHECK_GROUPS, RESOURCE_CHECK_SUITES)
    return gates


def resolve_gates(*, names=(), lanes=(), gates=GATES):
    validate_registry(gates)
    if not names and not lanes:
        return list(gates)
    by_name = {gate.name: gate for gate in gates}
    normalized_lanes = []
    for lane in lanes:
        key = lane.lower()
        if key not in VALID_LANES:
            raise ValueError(f"unknown lane {lane!r}; expected one of {list(VALID_LANES)}")
        normalized_lanes.append(key)
    unknown_names = [name for name in names if name not in by_name]
    if unknown_names:
        raise ValueError(f"unknown gates: {unknown_names}")
    selected = set(names)
    for gate in gates:
        if any(lane in gate.lanes for lane in normalized_lanes):
            selected.add(gate.name)
    if not selected:
        raise ValueError("no gates matched the requested selection")
    queue = list(selected)
    while queue:
        current = queue.pop()
        for dep in by_name[current].dependencies:
            if dep not in selected:
                selected.add(dep)
                queue.append(dep)
    return [gate for gate in gates if gate.name in selected]


def required_tools(selected_gates, cc):
    needed = {tool for gate in selected_gates for tool in gate.tools}
    ordered = [tool for tool in KNOWN_TOOLS if tool in needed]
    return [cc if tool == "cc" else tool for tool in ordered]


def profile_gates(profile):
    if profile == "full":
        return list(validate_registry())
    if profile == "core":
        names = [gate.name for gate in GATES if gate.core]
        if not names:
            raise Failure("registry_error", "core profile must not be empty")
        return resolve_gates(names=names)
    raise ValueError(f"unknown verification profile: {profile}")


def format_gates(gates=GATES):
    validate_registry(gates)
    lines = []
    for index, gate in enumerate(gates, start=1):
        lanes = ",".join(lane.upper() for lane in gate.lanes) or "-"
        deps = ",".join(gate.dependencies) or "-"
        profile = "core/full" if gate.core else "full"
        scope = f" [runs when changed: {', '.join(gate.paths)}]" if gate.paths else ""
        lines.append(f"{index:2d}. {gate.name:<16} profile={profile:<9} lanes={lanes:<7} deps={deps:<10} {gate.description}{scope}")
    return "\n".join(lines)


def overall(stages, *, allow_all_unaffected=False):
    if any(stage["status"] == "failed" for stage in stages):
        return "failed"
    ran = [stage for stage in stages if stage["status"] != "skipped"]
    if not ran:
        if allow_all_unaffected and stages and all(
            stage.get("status") == "skipped" and stage.get("kind") == "unaffected"
            for stage in stages
        ):
            return "passed"
        return "incomplete"
    return "passed" if all(stage["status"] == "passed" for stage in ran) else "incomplete"


def _git_paths(*args):
    result = subprocess.run(["git", *args], cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=60)
    if result.returncode != 0:
        raise OSError(result.stderr.decode("utf-8", errors="replace").strip()
                      or f"git {' '.join(args)} exited {result.returncode}")
    return {path for path in result.stdout.decode("utf-8").split("\0") if path}


def changed_since(base):
    """Files changed from the merge base with `base`, plus uncommitted and untracked files.

    Returns (paths, error). On any git failure the paths are None, which makes
    every gate run: an unknown change set never skips a gate. Rename detection
    is off, so a file moved out of a scoped directory still reports its old path.
    """
    try:
        changed = (_git_paths("diff", "--no-renames", "--name-only", "-z", f"{base}...HEAD")
                   | _git_paths("diff", "--no-renames", "--name-only", "-z", "HEAD")
                   | _git_paths("ls-files", "--others", "--exclude-standard", "-z"))
    except (OSError, subprocess.SubprocessError) as error:
        return None, str(error)
    return sorted(changed), None


def plan(gates, changed):
    """Split `gates` into (run, skipped) for the given change set."""
    run = [gate for gate in gates if affected(gate, changed)]
    return run, [gate for gate in gates if gate not in run]


def run_gates(directory, timeout=600, *, gates=GATES, complete_acceptance=True, selection=None,
              profile=None, scope=None, shard=None):
    recorder = Recorder(directory, timeout)
    cc = os.environ.get("CC", "gcc" if os.name == "nt" else "cc")
    report = {"schema": 1, "started_utc": datetime.now(timezone.utc).isoformat(),
              "status": "incomplete", "manifest_sha256": digest(MANIFEST),
              "m1_manifest_sha256": digest(M1_MANIFEST),
              "stages": [], "commands": recorder.commands, "jobs": recorder.jobs,
              "profile": profile or ("full" if complete_acceptance else "scoped"),
              "complete_acceptance": False}
    if scope is not None:
        report["scope"] = scope
    if shard is not None:
        report["shard"] = shard
    if not complete_acceptance and shard is None:
        report["mode"] = "quick"
        report["complete_acceptance"] = False
        if selection is not None:
            report["selection"] = selection
    try:
        selected = list(validate_registry(gates))
        changed = scope["changed"] if scope is not None else None
        to_run, skipped = plan(selected, changed)
        if scope is not None:
            scope["skipped"] = [gate.name for gate in skipped]
        tools = required_tools(to_run, cc)
        missing = [tool for tool in tools if shutil.which(tool) is None]
        if missing:
            raise Failure("tool_missing", f"missing tools: {missing}", incomplete=True)
        report["tools"] = {tool: shutil.which(tool) for tool in tools}
        if shutil.which("git"):
            report["revision"] = recorder.run(["git", "rev-parse", "HEAD"]).strip()
            report["worktree"] = recorder.run(["git", "status", "--porcelain"]).splitlines()
            paths = recorder.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]).split("\0")
            report["inputs"] = {name: digest(ROOT / name) for name in paths
                                if name and (ROOT / name).is_file()}
        versions = {}
        if "rustc" in report["tools"]:
            versions["rustc"] = recorder.run(["rustc", "--version"]).strip()
        if cc in report["tools"]:
            versions["cc"] = recorder.run([cc, "--version"]).splitlines()[0]
        if "coqc" in report["tools"]:
            versions["coqc"] = recorder.run(["coqc", "--version"], env=coq_environment(ROOT)).strip()
        report["versions"] = versions
        binary = ROOT / "build/stage0/release" / ("cappu.exe" if os.name == "nt" else "cappu")
        run_gate_graph(selected, skipped, recorder, report, binary, cc)
        report["status"] = overall(report["stages"], allow_all_unaffected=shard is not None and scope is not None)
        changed = [name for name, before in report.get("inputs", {}).items()
                   if not (ROOT / name).is_file() or digest(ROOT / name) != before]
        if changed:
            report.update(status="incomplete", kind="inputs_changed", changed=changed)
    except Failure as error:
        report.update(status="incomplete" if error.incomplete else "failed",
                      kind=error.kind, error=str(error))
    finally:
        every_gate = (complete_acceptance and shard is None and report["profile"] == "full"
                      and report["status"] == "passed"
                      and [stage["name"] for stage in report["stages"]] == [gate.name for gate in GATES])
        any_skipped = any(stage["status"] == "skipped" for stage in report["stages"])
        report["complete_acceptance"] = every_gate and not any_skipped
        if scope is not None and shard is None:
            report["affected_acceptance"] = every_gate
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        (recorder.directory / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def gate_group(gate):
    """Gates sharing a toolchain's outputs run one at a time.

    cargo gates share the stage 0 target directory, and Coq gates may compile
    the same proof files. Gates of different groups, and ungrouped gates, run
    concurrently.
    """
    if "cargo" in gate.tools:
        return "cargo"
    if "coqc" in gate.tools:
        return "coq"
    return None


def run_gate_graph(selected, skipped, recorder, report, binary, cc):
    """Run the selected gates as a dependency graph, concurrently where possible.

    A gate starts once its dependencies passed and no gate of its group is
    running; among ready gates, those that other gates depend on start first.
    Each gate records its commands on a child recorder; stages and commands
    are reported in registry order regardless of scheduling.
    """
    items = {}
    for gate in selected:
        item = {"name": gate.name, "status": "incomplete"}
        report["stages"].append(item)
        items[gate.name] = item
        if gate in skipped:
            item.update(status="skipped", kind="unaffected")
            print(f"{gate.name}: skipped (no matching change)", flush=True)
    pending = [gate for gate in selected if gate not in skipped]
    order = {gate.name: index for index, gate in enumerate(selected)}
    needed = {dep for gate in selected for dep in gate.dependencies}
    children = {gate.name: recorder._child(gate.name) for gate in pending}
    passed, finished, busy, running = set(), {gate.name for gate in skipped}, set(), {}

    def execute(gate):
        item = items[gate.name]
        context = GateContext(recorder=children[gate.name], report=report, binary=binary, cc=cc, root=ROOT)
        started = time.monotonic()
        try:
            gate.run(context)
            item["status"] = "passed"
        except Failure as error:
            item.update(status="incomplete" if error.incomplete else "failed",
                        kind=error.kind, error=str(error))
        except (OSError, ValueError, KeyError, TypeError) as error:
            kind = error.kind if isinstance(getattr(error, "kind", None), str) else "verification_error"
            item.update(status="failed", kind=kind, error=str(error))
        finally:
            item["seconds"] = round(time.monotonic() - started, 3)
            print(f"{gate.name}: {item['status']} ({item['seconds']:.0f}s)", flush=True)

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(pending))) as pool:
            while pending or running:
                for gate in list(pending):
                    blocked = [dep for dep in gate.dependencies if dep in finished and dep not in passed]
                    if blocked:
                        items[gate.name].update(kind="dependency_not_passed", error=str(gate.dependencies))
                        pending.remove(gate)
                        finished.add(gate.name)
                ready = sorted((gate for gate in pending if set(gate.dependencies) <= passed),
                               key=lambda gate: (gate.name not in needed, order[gate.name]))
                for gate in ready:
                    group = gate_group(gate)
                    if group is not None:
                        if group in busy:
                            continue
                        busy.add(group)
                    pending.remove(gate)
                    print(f"Checking {gate.name}", flush=True)
                    running[pool.submit(execute, gate)] = gate
                if not running:
                    break
                done, _ = concurrent.futures.wait(running, return_when=concurrent.futures.FIRST_COMPLETED)
                for future in done:
                    gate = running.pop(future)
                    busy.discard(gate_group(gate))
                    finished.add(gate.name)
                    future.result()
                    if items[gate.name]["status"] == "passed":
                        passed.add(gate.name)
    finally:
        with recorder._lock:
            for gate in selected:
                if gate.name in children:
                    recorder.commands.extend(children[gate.name].commands)


def make_scope(base):
    changed, error = changed_since(base)
    scope = {"base": base, "changed": changed}
    if error is not None:
        scope["error"] = error
    return scope


def merge_shard_reports(shard_reports, *, expected_revision=None, expected_base=None,
                        shards=FULL_SHARDS, gates=GATES):
    """Merge per-shard Full reports into one registry-ordered Full report.

    Raises Failure if any shard is missing, duplicated, failed, incomplete,
    dirty, mismatched in revision/scope, or fails to cover its assigned gates.
    """
    validate_registry(gates)
    validate_shards(shards, gates)
    if not isinstance(shard_reports, list) or not shard_reports:
        raise Failure("merge_error", "no shard reports provided")
    by_shard = {}
    for report in shard_reports:
        if not isinstance(report, dict):
            raise Failure("merge_error", "shard report must be a JSON object")
        shard_meta = report.get("shard")
        if not isinstance(shard_meta, dict) or not isinstance(shard_meta.get("name"), str):
            raise Failure("merge_error", "shard report missing shard.name metadata")
        name = shard_meta["name"]
        if name not in shards:
            raise Failure("merge_error", f"unexpected shard {name!r}")
        if name in by_shard:
            raise Failure("merge_error", f"duplicate shard report for {name!r}")
        by_shard[name] = report
    missing_shards = [name for name in shards if name not in by_shard]
    if missing_shards:
        raise Failure("merge_error", f"missing shard reports: {missing_shards}", incomplete=True)

    revision = expected_revision
    base = expected_base
    changed = None
    scoped = None
    owner_of = {gate_name: shard_name for shard_name, owned in shards.items() for gate_name in owned}
    stage_by_gate = {}
    shard_summaries = {}

    for shard_name in shards:
        report = by_shard[shard_name]
        if report.get("schema") != 1 or report.get("profile") != "full":
            raise Failure("merge_error", f"shard {shard_name} has invalid schema/profile")
        if report.get("worktree") != []:
            raise Failure("merge_error", f"shard {shard_name} ran on a dirty worktree")
        if report.get("complete_acceptance") is not False:
            raise Failure("merge_error", f"shard {shard_name} must not claim complete_acceptance")
        rev = report.get("revision")
        if not isinstance(rev, str) or not rev:
            raise Failure("merge_error", f"shard {shard_name} missing revision")
        if revision is None:
            revision = rev
        elif rev != revision:
            raise Failure("merge_error", f"shard {shard_name} revision {rev} != {revision}")

        shard_meta = report["shard"]
        if shard_meta.get("owned_gates") != list(shards[shard_name]):
            raise Failure("merge_error", f"shard {shard_name} owned_gates mismatch")

        expected_stage_names = [g.name for g in shard_gates(shard_name, shards=shards, gates=gates)]
        stages = report.get("stages")
        if not isinstance(stages, list) or [s.get("name") for s in stages if isinstance(s, dict)] != expected_stage_names:
            raise Failure("merge_error", f"shard {shard_name} stage list mismatch")
        if report.get("status") != "passed":
            raise Failure("merge_error", f"shard {shard_name} status is {report.get('status')!r}")
        for stage in stages:
            st = stage.get("status")
            if not (st == "passed" or (st == "skipped" and stage.get("kind") == "unaffected")):
                raise Failure("merge_error", f"shard {shard_name} gate {stage.get('name')} did not pass: {st!r}")

        r_scope = report.get("scope")
        if scoped is None:
            scoped = r_scope is not None
            if scoped:
                if (not isinstance(r_scope, dict) or "error" in r_scope
                        or not isinstance(r_scope.get("base"), str)
                        or not isinstance(r_scope.get("changed"), list)
                        or not all(isinstance(p, str) for p in r_scope["changed"])):
                    raise Failure("merge_error", f"shard {shard_name} has invalid scope")
                if base is not None and r_scope["base"] != base:
                    raise Failure("merge_error", f"shard {shard_name} base {r_scope['base']} != {base}")
                base = r_scope["base"]
                changed = list(r_scope["changed"])
            elif base is not None:
                raise Failure("merge_error", f"shard {shard_name} missing expected scope base {base}")
        else:
            if scoped:
                if (not isinstance(r_scope, dict) or "error" in r_scope
                        or r_scope.get("base") != base or r_scope.get("changed") != changed):
                    raise Failure("merge_error", f"shard {shard_name} scope does not match other shards")
            elif r_scope is not None:
                raise Failure("merge_error", f"shard {shard_name} unexpectedly scoped while others are unscoped")

        for stage in stages:
            gname = stage["name"]
            if owner_of[gname] == shard_name:
                stage_by_gate[gname] = {**stage, "shard": shard_name}
        shard_summaries[shard_name] = {
            "status": report["status"],
            "revision": rev,
            "owned_gates": list(shards[shard_name]),
        }

    merged_stages = [stage_by_gate[gate.name] for gate in gates]
    skipped_names = [s["name"] for s in merged_stages if s["status"] == "skipped"]
    merged = {
        "schema": 1,
        "started_utc": min(r.get("started_utc", "") for r in shard_reports),
        "finished_utc": max(r.get("finished_utc", "") for r in shard_reports),
        "status": overall(merged_stages),
        "profile": "full",
        "revision": revision,
        "worktree": [],
        "stages": merged_stages,
        "shards": shard_summaries,
        "complete_acceptance": False,
    }
    if scoped:
        merged["scope"] = {"base": base, "changed": changed, "skipped": skipped_names}
    every_gate = (merged["status"] == "passed"
                  and [s["name"] for s in merged_stages] == [g.name for g in gates])
    merged["complete_acceptance"] = every_gate and not skipped_names
    if scoped:
        merged["affected_acceptance"] = every_gate
    return merged


def verify(directory, timeout=600, *, profile="core", base=None, shard=None):
    scope = make_scope(base) if base is not None else None
    if shard is not None:
        if profile != "full":
            raise ValueError("--shard requires --full")
        selected = shard_gates(shard)
        return run_gates(directory, timeout=timeout, gates=selected, complete_acceptance=False,
                         profile="full", scope=scope,
                         shard={"name": shard, "owned_gates": list(FULL_SHARDS[shard])})
    return run_gates(directory, timeout=timeout, gates=profile_gates(profile),
                     complete_acceptance=profile == "full", profile=profile, scope=scope)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new, nonexistent evidence directory")
    parser.add_argument("--timeout", type=float, default=600, help="per-command timeout in seconds")
    parser.add_argument("--list", action="store_true", help="list registered acceptance gates and exit")
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--profile", choices=("core", "full"), default="core")
    profiles.add_argument("--full", dest="profile", action="store_const", const="full",
                          help="run every acceptance gate (required before merging a PR)")
    parser.add_argument("--shard", choices=tuple(FULL_SHARDS),
                        help="with --full, run only one named CI shard and its prerequisites")
    parser.add_argument("--changed-since", metavar="BASE",
                        help="with --full, skip path-scoped gates that no change since BASE affects")
    parser.add_argument("--plan", action="store_true",
                        help="print the gates and tools the selected run needs as JSON, and exit")
    args = parser.parse_args(argv)
    if args.list:
        print(format_gates())
        return 0
    if args.changed_since is not None and args.profile != "full":
        parser.error("--changed-since requires --full")
    if args.shard is not None and args.profile != "full":
        parser.error("--shard requires --full")
    if args.plan:
        gates = shard_gates(args.shard) if args.shard is not None else profile_gates(args.profile)
        scope = make_scope(args.changed_since) if args.changed_since is not None else None
        to_run, skipped = plan(gates, scope["changed"] if scope else None)
        print(json.dumps({"profile": args.profile, "shard": args.shard, "scope": scope,
                          "run": [gate.name for gate in to_run],
                          "skipped": [gate.name for gate in skipped],
                          "tools": required_tools(to_run, "cc")}, indent=2))
        return 0
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    directory = args.output or ROOT / "build/verification" / uuid.uuid4().hex
    try:
        report = verify(directory.resolve(), args.timeout, profile=args.profile,
                        base=args.changed_since, shard=args.shard)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    label = f"{args.profile}/{args.shard}" if args.shard else args.profile
    print(f"Verification ({label}) {report['status']}: {directory.resolve() / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    # Gates import this module for Recorder/Failure. Preserve their identity
    # when the CLI is running as __main__, including fail-closed exceptions.
    sys.modules.setdefault("verify", sys.modules[__name__])
    raise SystemExit(main())

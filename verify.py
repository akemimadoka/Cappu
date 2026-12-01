"""Run Cappu's complete acceptance gates and retain machine-readable evidence.

No gate is optional. Missing tools and timeouts mean incomplete verification.
Each run uses a new artifact directory; previously built files cannot pass it.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

from compiler import verify_binding, verify_driver, verify_lexer, verify_parser, verify_typed


ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "bootstrap" / "acceptance.json"
M1_MANIFEST = ROOT / "bootstrap" / "m1-cases.json"


class Failure(Exception):
    def __init__(self, kind, message, *, incomplete=False):
        super().__init__(message)
        self.kind = kind
        self.incomplete = incomplete


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Recorder:
    def __init__(self, directory, timeout):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=False)
        self.timeout = timeout
        self.commands = []

    def run(self, command, *, expected=0, kind="gate_failure", cwd=ROOT, env=None):
        command = [str(arg) for arg in command]
        log = self.directory / f"command-{len(self.commands):03d}.log"
        record = {"command": command, "cwd": str(cwd), "expected_exit": expected,
                  "log": log.name}
        self.commands.append(record)
        started = time.monotonic()
        try:
            result = subprocess.run(command, cwd=cwd, env=env, timeout=self.timeout,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except FileNotFoundError as error:
            record.update(status="incomplete", kind="tool_missing", error=str(error))
            raise Failure("tool_missing", str(error), incomplete=True) from error
        except subprocess.TimeoutExpired as error:
            log.write_bytes(error.stdout or b"")
            record.update(status="incomplete", kind="timeout")
            raise Failure("timeout", f"command exceeded {self.timeout}s: {command}", incomplete=True) from error
        finally:
            record["seconds"] = round(time.monotonic() - started, 3)
        log.write_bytes(result.stdout)
        record["exit"] = result.returncode
        output = result.stdout.decode("utf-8", errors="replace")
        if result.returncode != expected:
            markers = re.findall(r"verification\[([a-z_]+)\]", output)
            category = markers[-1] if markers else kind
            record.update(status="failed", kind=category)
            raise Failure(category, f"expected exit {expected}, got {result.returncode}; see {log}")
        record["status"] = "passed"
        return output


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


def overall(stages):
    if any(stage["status"] == "failed" for stage in stages):
        return "failed"
    return "passed" if stages and all(stage["status"] == "passed" for stage in stages) else "incomplete"


def verify(directory, timeout=600):
    recorder = Recorder(directory, timeout)
    cc = os.environ.get("CC", "gcc" if os.name == "nt" else "cc")
    report = {"schema": 1, "started_utc": datetime.now(timezone.utc).isoformat(),
              "status": "incomplete", "manifest_sha256": digest(MANIFEST),
              "m1_manifest_sha256": digest(M1_MANIFEST),
              "stages": [], "commands": recorder.commands}
    try:
        tools = ["cargo", "rustc", "coqc", "coqchk", cc]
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
        report["versions"] = {
            "rustc": recorder.run(["rustc", "--version"]).strip(),
            "cc": recorder.run([cc, "--version"]).splitlines()[0],
            "coqc": recorder.run(["coqc", "--version"]).strip(),
        }
        binary = ROOT / "build/stage0/release" / ("cappu.exe" if os.name == "nt" else "cappu")
        stages = [
            ("verifier-tests", [sys.executable, "-m", "unittest", "discover", "-s", "tools/tests"], ()),
            ("rust-format", ["cargo", "fmt", "--all", "--", "--check"], ()),
            ("rust-clippy", ["cargo", "clippy", "--workspace", "--all-targets", "--offline", "--", "-D", "warnings"], ()),
            ("rust-tests", ["cargo", "test", "--workspace", "--offline"], ()),
            ("release", ["cargo", "build", "--release", "--offline"], ()),
            ("native-fixtures", None, ("release",)),
            ("f0-lexer", None, ("release",)),
            ("f0-parser", None, ("release",)),
            ("f0-binding", None, ("release",)),
            ("f0-typed", None, ("release",)),
            ("f0-driver", None, ("release",)),
            ("coq-projection", [sys.executable, "formal/verify_bootstrap.py", "--cappu", binary], ("release",)),
            ("coq-core", [sys.executable, "formal/verify.py"], ()),
        ]
        passed = set()
        for name, command, dependencies in stages:
            item = {"name": name, "status": "incomplete"}
            report["stages"].append(item)
            if not set(dependencies) <= passed:
                item.update(kind="dependency_not_passed", error=str(dependencies))
                continue
            print(f"Checking {name}", flush=True)
            try:
                if name == "f0-lexer":
                    report["f0_manifest_sha256"] = digest(verify_lexer.FIXTURES)
                    report["f0_lexer"] = verify_lexer.accept(recorder, binary, cc)
                elif name == "f0-parser":
                    report["f0_parser"] = verify_parser.accept(recorder, binary, cc)
                elif name == "f0-binding":
                    report["f0_binding"] = verify_binding.accept(recorder, binary, cc)
                elif name == "f0-typed":
                    report["f0_typed"] = verify_typed.accept(recorder, binary, cc)
                elif name == "f0-driver":
                    report["f0_driver"] = verify_driver.accept(recorder, binary, cc)
                elif command is None:
                    report["native"] = native_acceptance(recorder, binary, cc)
                else:
                    recorder.run(command, kind="proof_failure" if name.startswith("coq-") else "gate_failure")
                if name == "release":
                    report["compiler_sha256"] = digest(binary)
                item["status"] = "passed"
                passed.add(name)
            except Failure as error:
                item.update(status="incomplete" if error.incomplete else "failed",
                            kind=error.kind, error=str(error))
            except verify_lexer.LexerFailure as error:
                item.update(status="failed", kind=error.kind, error=str(error))
            except (OSError, ValueError, KeyError, TypeError) as error:
                item.update(status="failed", kind="verification_error", error=str(error))
            print(f"{name}: {item['status']}", flush=True)
        report["status"] = overall(report["stages"])
        changed = [name for name, before in report.get("inputs", {}).items()
                   if not (ROOT / name).is_file() or digest(ROOT / name) != before]
        if changed:
            report.update(status="incomplete", kind="inputs_changed", changed=changed)
    except Failure as error:
        report.update(status="incomplete" if error.incomplete else "failed",
                      kind=error.kind, error=str(error))
    finally:
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        (recorder.directory / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new, nonexistent evidence directory")
    parser.add_argument("--timeout", type=float, default=600, help="per-command timeout in seconds")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    directory = args.output or ROOT / "build/verification" / uuid.uuid4().hex
    try:
        report = verify(directory.resolve(), args.timeout)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    print(f"Verification {report['status']}: {directory.resolve() / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())

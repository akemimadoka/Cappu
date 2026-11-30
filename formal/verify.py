"""Build the ownership calculus in a fresh directory and replay its proofs."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


COQ_PROJECT = Path(__file__).resolve().parent / "coq"


class AssumptionFailure(RuntimeError):
    """A checked module has assumptions, unsafe flags, or unknown audit output."""


def require_closed_context(output):
    marker = "CONTEXT SUMMARY"
    if output.count(marker) != 1:
        raise AssumptionFailure("coqchk did not report exactly one context summary")
    context = output.split(marker, 1)[1]
    sections = re.findall(r"^\* ([^:\r\n]+):[ \t]*(.*?)(?=^\* |\Z)", context,
                          flags=re.MULTILINE | re.DOTALL)
    expected = {
        "Axioms",
        "Constants/Inductives relying on type-in-type",
        "Constants/Inductives relying on unsafe (co)fixpoints",
        "Inductives whose positivity is assumed",
    }
    found = set()
    theories = []
    for name, body in sections:
        body = body.strip()
        if name == "Theory":
            theories.append(body)
            continue
        if name not in expected or name in found:
            raise AssumptionFailure(f"unrecognized or duplicate context category: {name}")
        found.add(name)
        if body != "<none>":
            raise AssumptionFailure(f"{name}: {body}")
    if found != expected or sorted(theories) != [
        "Rewrite rules are not allowed", "Set is predicative",
    ]:
        raise AssumptionFailure("unrecognized or incomplete coqchk context summary")


def audit_modules(mapping, modules, *, cwd, env):
    result = subprocess.run(["coqchk", "-silent", "-o", *mapping, *modules],
                            cwd=cwd, env=env, check=True, text=True,
                            encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(result.stdout, end="", flush=True)
    require_closed_context(result.stdout)


def coq_environment(build):
    env = os.environ.copy()
    # A relocated Windows Coq Platform (e.g. Scoop) may still refer to
    # the original packaging machine. Use its installed sibling libraries.
    if os.name == "nt" and env.get("COQBIN"):
        lib = Path(env["COQBIN"]).resolve().parent / "lib"
        for key, folder in (("COQLIB", lib / "coq"),
                            ("COQCORELIB", lib / "coq-core"),
                            ("OCAMLPATH", lib)):
            if key not in env and folder.is_dir():
                try:
                    env[key] = os.path.relpath(folder, build)
                except ValueError:  # Different drive.
                    env[key] = str(folder)
    return env


def verify():
    project = (COQ_PROJECT / "_CoqProject").read_text(encoding="utf-8").splitlines()
    mapping = project[0].split()
    sources = project[1:]
    with tempfile.TemporaryDirectory(prefix="resource-core-") as name:
        build = Path(name)
        env = coq_environment(build)
        for source in sources:
            target = build / source
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(COQ_PROJECT / source, target)
        for source in sources:
            print(f"Checking {source}", flush=True)
            subprocess.run(["coqc", "-q", *mapping, source], cwd=build, env=env, check=True)
        modules = [f"{mapping[2]}.{Path(source).stem}" for source in sources]
        audit_modules(mapping, modules, cwd=build, env=env)
    print("All modules and examples passed coqc and coqchk with no assumptions or unsafe flags.")


if __name__ == "__main__":
    try:
        verify()
    except AssumptionFailure as error:
        raise SystemExit(f"verification[proof_failure]: {error}") from error

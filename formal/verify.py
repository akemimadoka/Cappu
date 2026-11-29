"""Build the ownership calculus in a fresh directory and replay its proofs."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


COQ_PROJECT = Path(__file__).resolve().parent / "coq"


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
        subprocess.run(["coqchk", "-silent", *mapping, *modules], cwd=build, env=env, check=True)
    print("All modules and examples passed coqc and coqchk.")


if __name__ == "__main__":
    verify()

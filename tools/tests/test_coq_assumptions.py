"""Actual Coq counterexamples: kernel checking alone must not pass assumptions."""
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

from formal.verify import AssumptionFailure, audit_modules, coq_environment, require_closed_context


class CoqAssumptionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="cappu-axiom-tests-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.build = Path(cls.temp.name)
        (cls.build / "theories").mkdir()
        cls.mapping = ["-Q", "theories", "AuditProbe"]
        cls.env = coq_environment(cls.build)
        sources = {
            "Closed": "Lemma okay : True. Proof. exact I. Qed.\n",
            "AxiomProbe": "Axiom hidden_axiom : False.\nLemma okay : True. Proof. exact I. Qed.\n",
            "AdmittedProbe": "Lemma missing_proof : False. Admitted.\n",
            "Imported": "From AuditProbe Require Import AxiomProbe.\nLemma okay : True. Proof. exact I. Qed.\n",
            "UnsafeFix": "Unset Guard Checking.\nFixpoint loop (n : nat) : False := loop n.\n",
        }
        for name, source in sources.items():
            path = Path("theories") / f"{name}.v"
            (cls.build / path).write_text(source, encoding="utf-8")
            subprocess.run(["coqc", "-q", *cls.mapping, str(path)], cwd=cls.build,
                           env=cls.env, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def audit(self, name):
        with contextlib.redirect_stdout(io.StringIO()):
            audit_modules(self.mapping, [f"AuditProbe.{name}"], cwd=self.build, env=self.env)

    def test_closed_module_passes(self):
        self.audit("Closed")

    def test_unused_axiom_cannot_hide_behind_a_closed_lemma(self):
        with self.assertRaisesRegex(AssumptionFailure, "hidden_axiom"):
            self.audit("AxiomProbe")

    def test_admitted_unused_proof_is_rejected(self):
        with self.assertRaisesRegex(AssumptionFailure, "missing_proof"):
            self.audit("AdmittedProbe")

    def test_assumptions_in_imported_dependencies_are_rejected(self):
        with self.assertRaisesRegex(AssumptionFailure, "hidden_axiom"):
            self.audit("Imported")

    def test_unchecked_fixpoint_is_rejected(self):
        with self.assertRaisesRegex(AssumptionFailure, "unsafe.*fixpoints"):
            self.audit("UnsafeFix")

    def test_missing_audit_output_cannot_pass(self):
        with self.assertRaises(AssumptionFailure):
            require_closed_context("Modules were successfully checked")


if __name__ == "__main__":
    unittest.main()

From Coq Require Import List.
From ResourceCore Require Import Safety.
Import ListNotations.

Definition ret_unit := Then PushUnit Return.
Definition acquire p := Then Issue (Branch p ret_unit).
Definition cancel := Then Discharge ret_unit.

(** A finite trace driver. Exhausting choices leaves the actual state visible. *)
Fixpoint replay (choices : list bool) (st : state) : state :=
  match choices, st with
  | b :: more, Running c vs l => replay more (advance b c vs l)
  | _, _ => st
  end.

Lemma replay_reachable choices st : reaches st (replay choices st).
Proof.
  assert (extend : forall n start x, reaches start x -> reaches start (replay n x)).
  { induction n; intros start x R; [exact R|]. destruct x; cbn; auto.
    apply IHn. eapply More; [exact R|constructor]. }
  apply extend. constructor.
Qed.

(** P1 in the design. The unused binding is still a local at Return. *)
Definition p1_bad := Then Issue ret_unit.
Definition p1_good := acquire cancel.

Example p1_abandoned_local : check UnitT [] p1_bad = false.
Proof. reflexivity. Qed.
Example p1_cleanup : check UnitT [] p1_good = true.
Proof. reflexivity. Qed.
Example p1_successful_acquisition :
  replay (repeat true 5) (initial p1_good) = Returned VUnit (Ledger 1 [0]).
Proof. reflexivity. Qed.
Example p1_empty_acquisition :
  replay (repeat false 4) (initial p1_good) = Returned VUnit (Ledger 0 []).
Proof. reflexivity. Qed.

(** Returning the package transfers the obligation to the caller. *)
Example return_package : check (Optional Live) [] (Then Issue Return) = true.
Proof. reflexivity. Qed.
Example return_owned_id :
  replay [true; true] (initial (Then Issue Return)) =
    Returned (VSome (VLive 0)) (Ledger 1 []).
Proof. reflexivity. Qed.

Definition attempt_and_clean := acquire (TryDischarge ret_unit cancel).
Example protocol_branches : check UnitT [] attempt_and_clean = true.
Proof. reflexivity. Qed.
Example successful_attempt :
  replay (repeat true 5) (initial attempt_and_clean) = Returned VUnit (Ledger 1 [0]).
Proof. reflexivity. Qed.
Example retained_then_cancelled :
  replay [true; true; false; true; true; true] (initial attempt_and_clean) =
    Returned VUnit (Ledger 1 [0]).
Proof. reflexivity. Qed.

Definition twice := acquire (TryDischarge cancel cancel).
Example no_second_discharge : check UnitT [] twice = false.
Proof. reflexivity. Qed.
Example unchecked_second_discharge_faults :
  replay (repeat true 4) (initial twice) = Fault.
Proof. reflexivity. Qed.
Example unchecked_leak_is_reachable :
  reaches (initial p1_bad) (Returned VUnit (Ledger 1 [])).
Proof. exact (replay_reachable (repeat true 3) (initial p1_bad)). Qed.
Example unchecked_leak_is_observable : ~ balanced [VUnit] (Ledger 1 []).
Proof. intros H. specialize (H 0). discriminate. Qed.

(** Nested constructors and known-unreachable arms. *)
Definition copy_nested := Then Issue (Then Wrap (Then CopyTop Return)).
Example nested_copy_fails_at_instruction :
  transfer CopyTop [Present (Optional Live)] = None.
Proof. reflexivity. Qed.
Example reject_nested_copy : check (Present (Optional Live)) [] copy_nested = false.
Proof. reflexivity. Qed.
Example reject_nested_drop :
  check UnitT [] (Then Issue (Then Wrap (Then DropTop ret_unit))) = false.
Proof. reflexivity. Qed.
Example duplicate_visible_before_return :
  replay (repeat true 3) (initial copy_nested) =
    Running Return [VSome (VSome (VLive 0)); VSome (VSome (VLive 0))] (Ledger 1 []).
Proof. reflexivity. Qed.
Example duplicate_breaks_accounting :
  ~ balanced [VSome (VSome (VLive 0)); VSome (VSome (VLive 0))] (Ledger 1 []).
Proof. intros H. specialize (H 0). discriminate. Qed.

(** Even if both unauthorized copies are consumed, the event log records
    two uses of the same identity. No final live owner is needed to detect it. *)
Definition spend_aliases := acquire
  (Then CopyTop (Then Discharge (Then DropTop (Then Discharge ret_unit)))).
Example aliased_double_close :
  replay (repeat true 8) (initial spend_aliases) = Returned VUnit (Ledger 1 [0; 0]).
Proof. reflexivity. Qed.
Example duplicate_retirement_breaks_accounting : ~ balanced [VUnit] (Ledger 1 [0; 0]).
Proof. intros H. specialize (H 0). discriminate. Qed.
Example known_empty : check UnitT [] (Then PushNone (Branch cancel ret_unit)) = true.
Proof. reflexivity. Qed.
Example known_present : check (Optional UnitT) []
  (Then PushUnit (Then Wrap (Branch (Then Wrap Return) cancel))) = true.
Proof. reflexivity. Qed.
Example copy_plain_option :
  check (Optional UnitT) [] (Then PushNone (Then CopyTop Return)) = true.
Proof. reflexivity. Qed.

(** Move the older ticket to the top. Return the newer one, if issued. *)
Definition two_issues :=
  Then Issue (Branch
    (Then Issue (Then (Move 1) (Then Discharge (Then DropTop Return))))
    (Then PushNone Return)).
Example two_independent_tickets : check (Optional Live) [] two_issues = true.
Proof. reflexivity. Qed.
Example move_keeps_identity :
  replay (repeat true 7) (initial two_issues) =
    Returned (VSome (VLive 1)) (Ledger 2 [0]).
Proof. reflexivity. Qed.

Example trap_with_outstanding : check UnitT [] (acquire Trap) = true.
Proof. reflexivity. Qed.
Example trap_ends_process : replay (repeat true 3) (initial (acquire Trap)) = Trapped.
Proof. reflexivity. Qed.

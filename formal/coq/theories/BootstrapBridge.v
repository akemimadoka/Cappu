From Coq Require Import List Bool.
From ResourceCore Require Export Typing.
Import ListNotations.

(** A bundle of projected target functions. This does not define or verify
    the Cappu parser, ordinary type elaboration, or source-to-core lowering. *)
Record projected_function := ProjectedFunction {
  projected_result : ty;
  projected_inputs : context;
  projected_body : code
}.

Definition projected_typed (f : projected_function) : Prop :=
  typed (projected_result f) (projected_inputs f) (projected_body f).

Definition check_projected (f : projected_function) : bool :=
  check (projected_result f) (projected_inputs f) (projected_body f).

Definition check_bundle (fs : list projected_function) : bool :=
  forallb check_projected fs.

Lemma check_projected_spec f :
  check_projected f = true <-> projected_typed f.
Proof.
  unfold check_projected, projected_typed. apply check_spec.
Qed.

Theorem check_bundle_spec fs :
  check_bundle fs = true <-> Forall projected_typed fs.
Proof.
  induction fs as [|f fs IH].
  - split; intros; [constructor | reflexivity].
  - change ((check_projected f && check_bundle fs) = true <->
      Forall projected_typed (f :: fs)).
    rewrite andb_true_iff, check_projected_spec, IH.
    split.
    + intros [Hf Hfs]. constructor; assumption.
    + intros H. inversion H; subst. auto.
Qed.

Print Assumptions check_projected_spec.
Print Assumptions check_bundle_spec.

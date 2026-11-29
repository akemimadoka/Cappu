From Coq Require Import List Arith.PeanoNat Bool Lia.
From ResourceCore Require Export Typing Machine.
Import ListNotations.

Inductive has_type : value -> ty -> Prop :=
| HasUnit : has_type VUnit UnitT
| HasLive i : has_type (VLive i) Live
| HasSpent i : has_type (VSpent i) Spent
| HasAbsent : has_type VNone Absent
| HasPresent v a : has_type v a -> has_type (VSome v) (Present a)
| HasOptionalNone a : has_type VNone (Optional a)
| HasOptionalSome v a : has_type v a -> has_type (VSome v) (Optional a).

Definition matches := Forall2 has_type.

Lemma fits_sound v a r : has_type v a -> fits a r = true -> has_type v r.
Proof.
  intros H. revert r. induction H; destruct r; simpl; intros F;
    try discriminate; constructor; auto.
Qed.

Lemma drop_owns_nothing v a : has_type v a -> droppable a = true ->
  forall i, owns v i = 0.
Proof. induction 1; simpl; intros; try discriminate; auto. Qed.

Lemma copy_can_drop a : copyable a = true -> droppable a = true.
Proof. induction a; simpl; auto. Qed.

Lemma drop_stack vs g : matches vs g -> forallb droppable g = true ->
  forall i, held vs i = 0.
Proof.
  induction 1; simpl; intros D i; auto.
  apply andb_true_iff in D as [A B].
  rewrite (drop_owns_nothing _ _ H A i), (IHForall2 B i). reflexivity.
Qed.

Lemma take_slot_sound n vs g a d : matches vs g -> take_slot n g = Some (a, d) ->
  exists v rest, take_slot n vs = Some (v, rest) /\ has_type v a /\ matches rest d
            /\ forall i, held (v :: rest) i = held vs i.
Proof.
  revert vs g a d. induction n; intros vs g a d W E; destruct W; cbn in E;
    try discriminate.
  - inversion E; subst. exists x, l. repeat split; auto.
  - destruct (take_slot n l') as [[t ts]|] eqn:T; try discriminate.
    inversion E; subst. destruct (IHn _ _ _ _ W T) as (v & rest & V & A & D & mass).
    exists v, (x :: rest). cbn. rewrite V. repeat split; auto.
    + constructor; assumption.
    + intro i. specialize (mass i). cbn in mass. lia.
Qed.

Lemma balanced_issue vs l : balanced vs l ->
  balanced (VSome (VLive (next_id l)) :: vs) (Ledger (S (next_id l)) (retired l)).
Proof.
  intros B i. specialize (B i). cbn [held owns next_id retired]. unfold hit.
  destruct (Nat.eqb_spec (next_id l) i);
    destruct (Nat.ltb_spec i (next_id l)); destruct (Nat.ltb_spec i (S (next_id l))); lia.
Qed.

Lemma balanced_retire id vs l : balanced (VLive id :: vs) l ->
  balanced (VSpent id :: vs) (retire id l).
Proof.
  intros B i. specialize (B i). cbn in B |- *. lia.
Qed.

Lemma balanced_copy v vs l : (forall i, owns v i = 0) -> balanced (v :: vs) l ->
  balanced (v :: v :: vs) l.
Proof. intros Z B i. specialize (B i). cbn in *. now rewrite Z in *. Qed.

Lemma balanced_drop v vs l : (forall i, owns v i = 0) -> balanced (v :: vs) l ->
  balanced vs l.
Proof. intros Z B i. specialize (B i). cbn in B. now rewrite Z in B. Qed.

Lemma execute_safe b o k g d vs l :
  transfer o g = Some d -> matches vs g -> balanced vs l ->
  exists ws m, execute b o k vs l = Running k ws m /\ matches ws d /\ balanced ws m.
Proof.
  intros E W B. destruct o; cbn in E.
  - inversion E; subst. eexists _, _. split; [reflexivity|].
    split; [repeat constructor; assumption | exact B].
  - inversion E; subst. eexists _, _. split; [reflexivity|].
    split; [repeat constructor; assumption | exact B].
  - destruct W; try discriminate. inversion E; subst. eexists _, _. split; [reflexivity|].
    split; [repeat constructor; assumption | exact B].
  - inversion E; subst. destruct b; eexists _, _; split; [reflexivity| |reflexivity|];
      split; try (repeat constructor; assumption); auto using balanced_issue.
  - destruct (take_slot slot g) as [[a rest]|] eqn:T; try discriminate.
    inversion E; subst. destruct (take_slot_sound _ _ _ _ _ W T) as (v & ws & V & A & D & mass).
    cbn. rewrite V. eexists _, _. split; [reflexivity|]. split; [now constructor|].
    intro i. rewrite mass. apply B.
  - destruct W; try discriminate. destruct (copyable y) eqn:C; try discriminate.
    inversion E; subst. eexists _, _. split; [reflexivity|]. split; [repeat constructor; assumption|].
    apply balanced_copy; auto. eapply drop_owns_nothing; eauto using copy_can_drop.
  - destruct W; try discriminate. destruct (droppable y) eqn:D; try discriminate.
    inversion E; subst. eexists _, _. split; [reflexivity|]. split; auto.
    eapply balanced_drop; eauto using drop_owns_nothing.
  - destruct W; try discriminate. destruct y; try discriminate. inversion E; subst.
    inversion H; subst. eexists _, _. split; [reflexivity|].
    split; [repeat constructor; assumption | now apply balanced_retire].
Qed.

Definition safe (r : ty) (st : state) : Prop :=
  match st with
  | Running c vs l => exists g, typed r g c /\ matches vs g /\ balanced vs l
  | Returned v l => has_type v r /\ balanced [v] l
  | Trapped => True
  | Fault => False
  end.

Theorem preservation r s s' : safe r s -> step s s' -> safe r s'.
Proof.
  intros W S. destruct S. destruct W as (g & T & W & B).
  destruct T.
  - inversion W; subst. cbn. split; [eapply fits_sound; eassumption|].
    intro i. specialize (B i). cbn in B |- *.
    erewrite drop_stack in B by eassumption. exact B.
  - destruct (execute_safe b o k g d vs l H W B) as (ws & m & E & D & M).
    cbn [advance]. rewrite E. exists d. auto.
  - inversion W; subst. match goal with H : has_type _ Absent |- _ => inversion H; subst end.
    cbn. eexists. eauto.
  - inversion W; subst. match goal with H : has_type _ (Present _) |- _ => inversion H; subst end.
    cbn. eexists. split; [eassumption|]. split; [constructor; assumption|exact B].
  - inversion W; subst. match goal with H : has_type _ (Optional _) |- _ => inversion H; subst end.
    + cbn. eexists. eauto.
    + cbn. eexists. split; [eassumption|]. split; [constructor; assumption|exact B].
  - inversion W; subst. match goal with H : has_type _ Live |- _ => inversion H; subst end.
    destruct b; cbn; eexists; split; [eassumption| |eassumption|]; split;
      try (repeat constructor; assumption); auto using balanced_retire.
  - exact I.
Qed.

Theorem checked_reachable r c s :
  check r [] c = true -> reaches (initial c) s -> safe r s.
Proof.
  intros C R. induction R; [|eapply preservation; eassumption].
  exists []. split; [now apply check_spec|]. split; [constructor|].
  intro i. now destruct i.
Qed.

Corollary no_fault r c : check r [] c = true -> ~ reaches (initial c) Fault.
Proof. intros C R. exact (checked_reachable _ _ _ C R). Qed.

Corollary live_accounting r c k vs l : check r [] c = true ->
  reaches (initial c) (Running k vs l) -> balanced vs l.
Proof. intros C R. destruct (checked_reachable _ _ _ C R) as (? & _ & _ & B). exact B. Qed.

Corollary return_accounting r c v l : check r [] c = true ->
  reaches (initial c) (Returned v l) -> has_type v r /\ balanced [v] l.
Proof. apply checked_reachable. Qed.

Corollary issued_exactly_once vs l i : balanced vs l -> i < next_id l ->
  (held vs i = 1 /\ uses (retired l) i = 0) \/
  (held vs i = 0 /\ uses (retired l) i = 1).
Proof.
  intros B L. specialize (B i). apply Nat.ltb_lt in L. rewrite L in B. lia.
Qed.

(** Either choice advances a checked running state to an ordinary or trap
    successor. A stuck instruction can never masquerade as a successful exit. *)
Corollary progress r c vs l : safe r (Running c vs l) -> forall b,
  step (Running c vs l) (advance b c vs l) /\ advance b c vs l <> Fault.
Proof.
  intros W b. split; [constructor|].
  pose proof (preservation _ _ _ W (Step b c vs l)) as H.
  intros E. rewrite E in H. exact H.
Qed.

Print Assumptions checked_reachable.
Print Assumptions issued_exactly_once.

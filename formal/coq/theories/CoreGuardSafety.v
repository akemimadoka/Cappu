From Coq Require Import List Arith.PeanoNat Bool Lia.
From ResourceCore Require Export CoreSafety.
Import ListNotations.

(** L21 / R10 Observable-Point Storage Semantics for [guard_flow] (C3):
    Establishes the semantic meaning of [storage_checked] / [guard_flow] in
    Core-Cap, bridging the proof gap documented in docs/formal/coq-model.md:

    1. Defines the runtime observable-point storage invariant [guards_val_ok]
       and container-reconstruction typing for [KEndElemMut before after].
    2. Proves [guards_fit_implies_val_ok] and [observable_vec_reconstruct_typed]:
       whenever [guards_fit g gs = true] and [ctx_matches ga rho h vs g], every
       guarded borrowed-storage slot satisfies its fixed storage type and any
       suspended [Vec] container reconstructs as a valid [TVec elem false].
    3. Proves local lattice, atomic-op and selected entry/branch lemmas:
       branch joins, call-step resolution [SMatchRes], dynamic vector
       [SPopBranch]/[SWhilePop] using runtime non-emptiness, and [SWithElemMut]
       entry. Each theorem retains its stated typing/guard premises; in
       particular, atomic-op soundness assumes post-state [ctx_matches].
       This module does not establish a complete [typed_k] multi-step
       preservation theorem for all Core-Cap constructs.
    4. Proves necessity and boundary separation for L21:
       - [OpWritePayload] (stripping ChecksumValid) and [OpAbortPkt] (spending
         a live ticket) inside [SWithElemMut] immediately violate
         [guards_val_ok] at the post-op observable point, proving [guard_flow]'s
         rejection is semantically necessary for observable storage-type safety.
       - Conversely, replacing a guarded [TPkt r (PSLive false)] slot with a
         distinct live ticket of the exact same type still satisfies the
         type-only observable invariant [guards_val_ok], separating
         fixed-storage-type safety from source-identity preservation (R10/B5).

    All theorems are proved without axioms or Admitted and audited by coqchk. *)

(** * 1. Lattice Lemmas for [join_ty], [fits_ty], [guards_fit], and [guards_eqb] *)

Lemma join_ty_refl t : join_ty t t = Some t.
Proof.
  induction t; cbn;
    try (rewrite Nat.eqb_refl; try rewrite Bool.andb_diag; reflexivity);
    try (rewrite IHt; reflexivity);
    try reflexivity.
  - rewrite Nat.eqb_refl, (proj2 (cty_eqb_spec t t) eq_refl); reflexivity.
  - rewrite Nat.eqb_refl, (proj2 (cty_eqb_spec t t) eq_refl); reflexivity.
  - rewrite Nat.eqb_refl, Bool.eqb_reflx; reflexivity.
  - rewrite Nat.eqb_refl, (proj2 (cty_eqb_spec t t) eq_refl); reflexivity.
  - destruct st; cbn;
      rewrite Nat.eqb_refl;
      try rewrite Bool.andb_diag;
      try rewrite Bool.eqb_reflx;
      try rewrite Nat.eqb_refl;
      try rewrite Bool.eqb_reflx;
      reflexivity.
  - rewrite (proj2 (cty_eqb_spec t t) eq_refl), Bool.andb_diag; reflexivity.
Qed.

Lemma fits_ty_refl t : fits_ty t t = true.
Proof.
  unfold fits_ty. rewrite join_ty_refl.
  apply cty_eqb_spec; reflexivity.
Qed.

Lemma guards_eqb_spec a b : guards_eqb a b = true <-> a = b.
Proof.
  revert b. induction a as [| x xs IH]; intros [| y ys]; cbn; split; intro H;
    try (destruct x; discriminate); try discriminate; try reflexivity.
  - destruct x as [tx |], y as [ty |]; cbn in H; try discriminate.
    + apply andb_true_iff in H as [Ht Hr].
      apply cty_eqb_spec in Ht; apply IH in Hr; congruence.
    + apply IH in H; congruence.
  - inversion H; subst.
    destruct y as [ty |]; cbn.
    + apply andb_true_iff; split; [apply cty_eqb_spec; reflexivity | apply IH; reflexivity].
    + apply IH; reflexivity.
Qed.

Lemma join_ty_lub_fits a b j req :
  fits_ty a req = true ->
  fits_ty b req = true ->
  join_ty a b = Some j ->
  fits_ty j req = true.
Proof.
  unfold fits_ty.
  revert b j req.
  induction a; intros b j req Ha Hb Hab.
  - destruct b; cbn in Hab; try discriminate; inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate; inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate.
    destruct ((fid =? fid0) && cty_eqb a b) eqn:Heq; [| discriminate].
    inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate.
    destruct ((fid =? fid0) && cty_eqb a b) eqn:Heq; [| discriminate].
    inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate.
    destruct ((reg =? reg0) && Bool.eqb locked locked0) eqn:Heq; [| discriminate].
    inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate.
    destruct (reg =? reg0) eqn:Heq; [| discriminate].
    inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate.
    destruct ((reg =? reg0) && cty_eqb a b) eqn:Heq; [| discriminate].
    inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate.
    destruct (ring =? ring0) eqn:Heq; [| discriminate].
    inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate; inversion Hab; subst; exact Ha.
  - destruct st as [c1 | | s1 c1]; destruct b; cbn in Hab; try discriminate.
    + destruct st as [c2 | | s2 c2]; cbn in Hab; rewrite ?Bool.andb_false_r in Hab; try discriminate.
      destruct (ring =? ring0) eqn:Hr; [| discriminate].
      apply Nat.eqb_eq in Hr; subst.
      inversion Hab; subst; clear Hab.
      destruct req; cbn in Ha, Hb; try discriminate.
      destruct st as [rc | | rs rc]; cbn in Ha, Hb; rewrite ?Bool.andb_false_r in Ha, Hb; try discriminate.
      destruct (ring0 =? ring) eqn:Hr2; [| discriminate].
      apply Nat.eqb_eq in Hr2; subst.
      apply cty_eqb_spec in Ha; apply cty_eqb_spec in Hb.
      inversion Ha; inversion Hb; subst.
      cbn. rewrite Nat.eqb_refl.
      apply cty_eqb_spec. f_equal; f_equal.
      destruct c1, c2, rc; cbn in *; congruence.
    + destruct st; cbn in Hab; rewrite ?Bool.andb_false_r in Hab; try discriminate.
      destruct ((ring =? ring0) && true) eqn:Hr; [| discriminate].
      inversion Hab; subst; exact Ha.
    + destruct st; cbn in Hab; rewrite ?Bool.andb_false_r in Hab; try discriminate.
      destruct ((ring =? ring0) && ((s1 =? step_id) && Bool.eqb c1 csum)) eqn:Heq;
        [| discriminate].
      inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate.
    destruct (step_id =? step_id0) eqn:Heq; [| discriminate].
    inversion Hab; subst; exact Ha.
  - destruct b; cbn in Hab; try discriminate; inversion Hab; subst; clear Hab.
    + exact Ha.
    + destruct req; cbn in Ha, Hb |- *; try discriminate; exact Hb.
    + exact Hb.
  - destruct b; cbn in Hab; try discriminate.
    + inversion Hab; subst; clear Hab.
      destruct req; cbn in Ha, Hb; try discriminate.
      destruct (join_ty a req) as [ja |] eqn:Hja; [| discriminate].
      apply cty_eqb_spec in Ha; inversion Ha; subst; clear Ha.
      cbn. rewrite Hja. apply cty_eqb_spec; reflexivity.
    + destruct (join_ty a b) as [jab |] eqn:Hjab; [| discriminate].
      inversion Hab; subst; clear Hab.
      destruct req; cbn in Ha, Hb; try discriminate;
        destruct (join_ty a req) as [ja |] eqn:Hja; try discriminate;
        destruct (join_ty b req) as [jb |] eqn:Hjb; try discriminate;
        apply cty_eqb_spec in Ha; inversion Ha; subst; clear Ha;
        apply cty_eqb_spec in Hb; inversion Hb; subst; clear Hb;
        assert (Hj : match join_ty jab req with Some z => cty_eqb z req | None => false end = true)
          by (apply (IHa b jab req);
              [rewrite Hja | rewrite Hjb | exact Hjab]; apply cty_eqb_spec; reflexivity);
        destruct (join_ty jab req) as [z |] eqn:Hz; try discriminate;
        apply cty_eqb_spec in Hj; subst; cbn; rewrite Hz; apply cty_eqb_spec; reflexivity.
    + destruct (join_ty a b) as [jab |] eqn:Hjab; [| discriminate].
      inversion Hab; subst; clear Hab.
      destruct req; cbn in Ha, Hb; try discriminate;
        destruct (join_ty a req) as [ja |] eqn:Hja; try discriminate;
        destruct (join_ty b req) as [jb |] eqn:Hjb; try discriminate;
        apply cty_eqb_spec in Ha; inversion Ha; subst; clear Ha;
        apply cty_eqb_spec in Hb; inversion Hb; subst; clear Hb;
        assert (Hj : match join_ty jab req with Some z => cty_eqb z req | None => false end = true)
          by (apply (IHa b jab req);
              [rewrite Hja | rewrite Hjb | exact Hjab]; apply cty_eqb_spec; reflexivity);
        destruct (join_ty jab req) as [z |] eqn:Hz; try discriminate;
        apply cty_eqb_spec in Hj; subst; cbn; rewrite Hz; apply cty_eqb_spec; reflexivity.
  - destruct b; cbn in Hab; try discriminate.
    + inversion Hab; subst; exact Ha.
    + destruct (join_ty a b) as [jab |] eqn:Hjab; [| discriminate].
      inversion Hab; subst; clear Hab.
      destruct req; cbn in Ha, Hb; try discriminate;
        destruct (join_ty a req) as [ja |] eqn:Hja; try discriminate;
        destruct (join_ty b req) as [jb |] eqn:Hjb; try discriminate;
        apply cty_eqb_spec in Ha; inversion Ha; subst; clear Ha;
        apply cty_eqb_spec in Hb; inversion Hb; subst; clear Hb;
        assert (Hj : match join_ty jab req with Some z => cty_eqb z req | None => false end = true)
          by (apply (IHa b jab req);
              [rewrite Hja | rewrite Hjb | exact Hjab]; apply cty_eqb_spec; reflexivity);
        destruct (join_ty jab req) as [z |] eqn:Hz; try discriminate;
        apply cty_eqb_spec in Hj; subst; cbn; rewrite Hz; apply cty_eqb_spec; reflexivity.
    + destruct (join_ty a b) as [jab |] eqn:Hjab; [| discriminate].
      inversion Hab; subst; clear Hab.
      destruct req; cbn in Ha, Hb; try discriminate;
        destruct (join_ty a req) as [ja |] eqn:Hja; try discriminate;
        destruct (join_ty b req) as [jb |] eqn:Hjb; try discriminate;
        apply cty_eqb_spec in Ha; inversion Ha; subst; clear Ha;
        apply cty_eqb_spec in Hb; inversion Hb; subst; clear Hb;
        assert (Hj : match join_ty jab req with Some z => cty_eqb z req | None => false end = true)
          by (apply (IHa b jab req);
              [rewrite Hja | rewrite Hjb | exact Hjab]; apply cty_eqb_spec; reflexivity);
        destruct (join_ty jab req) as [z |] eqn:Hz; try discriminate;
        apply cty_eqb_spec in Hj; subst; cbn; rewrite Hz; apply cty_eqb_spec; reflexivity.
  - destruct b; cbn in Hab; try discriminate.
    destruct (cty_eqb a b) eqn:Heq; [| discriminate].
    apply cty_eqb_spec in Heq; subst.
    inversion Hab; subst; clear Hab.
    destruct req; cbn in Ha, Hb; try discriminate.
    destruct (cty_eqb b req) eqn:Heq2; [| discriminate].
    apply cty_eqb_spec in Heq2; subst.
    apply cty_eqb_spec in Ha; apply cty_eqb_spec in Hb.
    inversion Ha; inversion Hb; subst.
    cbn. rewrite (proj2 (cty_eqb_spec req req) eq_refl).
    apply cty_eqb_spec. f_equal.
    destruct known_empty, known_empty0, known_empty1; cbn in *; congruence.
Qed.

Lemma guards_fit_join_ctx g1 g2 g gs :
  guards_fit g1 gs = true ->
  guards_fit g2 gs = true ->
  join_ctx g1 g2 = Some g ->
  guards_fit g gs = true.
Proof.
  revert g2 g gs.
  induction g1 as [| a r1 IH]; intros g2 g gs H1 H2 HJ;
    destruct g2 as [| b r2]; cbn in HJ; try discriminate;
    destruct gs as [| og gsr]; cbn [guards_fit] in H1, H2; try discriminate.
  - inversion HJ; subst; reflexivity.
  - destruct (join_ty a b) as [c |] eqn:Jc; [| discriminate].
    destruct (join_ctx r1 r2) as [rest |] eqn:Jr; [| discriminate].
    inversion HJ; subst; clear HJ.
    destruct og as [req |]; cbn [guards_fit] in H1, H2 |- *.
    + apply andb_true_iff in H1 as [Ha Hr1].
      apply andb_true_iff in H2 as [Hb Hr2].
      apply andb_true_iff; split.
      * exact (join_ty_lub_fits a b c req Ha Hb Jc).
      * exact (IH r2 rest gsr Hr1 Hr2 Jr).
    + exact (IH r2 rest gsr H1 H2 Jr).
Qed.

Lemma fits_ty_vec_empty elem ke req :
  fits_ty (TVec elem ke) req = true ->
  fits_ty (TVec elem true) req = true.
Proof.
  unfold fits_ty.
  destruct req; cbn; try discriminate.
  destruct (cty_eqb elem req) eqn:Heq; [| discriminate].
  intro H. apply cty_eqb_spec in H; inversion H; subst.
  apply cty_eqb_spec. reflexivity.
Qed.

(** * 2. Non-Pending Invariant for Guarded Storage Slots *)

Definition guard_entry_no_pending (og : option cty) : bool :=
  match og with
  | None => true
  | Some t => negb (any_pending t)
  end.

Definition guards_no_pending (gs : storage_guards) : bool :=
  forallb guard_entry_no_pending gs.

Lemma borrowable_no_pending t :
  borrowable t = true -> any_pending t = false.
Proof.
  induction t; cbn; intro H; try discriminate; auto.
Qed.

Lemma fits_ty_no_pending t req :
  fits_ty t req = true ->
  any_pending req = false ->
  any_pending t = false.
Proof.
  unfold fits_ty.
  revert req. induction t; intros req Hf Hnp; cbn in *; auto.
  - destruct req; cbn in Hf; try discriminate.
    destruct ((fid =? fid0) && cty_eqb t req) eqn:Heq; [| discriminate].
    apply andb_true_iff in Heq as [_ Ht]. apply cty_eqb_spec in Ht; subst; exact Hnp.
  - destruct req; cbn in Hf; try discriminate.
    destruct ((fid =? fid0) && cty_eqb t req) eqn:Heq; [| discriminate].
    apply andb_true_iff in Heq as [_ Ht]. apply cty_eqb_spec in Ht; subst; exact Hnp.
  - destruct st; [reflexivity | reflexivity |].
    destruct req; cbn in Hf, Hnp; try discriminate.
    destruct st; cbn in Hf, Hnp; rewrite ?Bool.andb_false_r in Hf; discriminate.
  - destruct req; cbn in Hf; try discriminate;
      destruct (join_ty t req) as [j |] eqn:Hj; try discriminate;
      apply cty_eqb_spec in Hf; inversion Hf; subst;
      (apply (IHt req); [rewrite Hj; apply cty_eqb_spec; reflexivity | exact Hnp]).
  - destruct req; cbn in Hf; try discriminate;
      destruct (join_ty t req) as [j |] eqn:Hj; try discriminate;
      apply cty_eqb_spec in Hf; inversion Hf; subst;
      (apply (IHt req); [rewrite Hj; apply cty_eqb_spec; reflexivity | exact Hnp]).
  - destruct req; cbn in Hf; try discriminate.
    destruct (cty_eqb t req) eqn:Heq; [| discriminate].
    apply cty_eqb_spec in Heq; subst; exact Hnp.
Qed.

Lemma resolve_ty_no_pending step sent t :
  any_pending t = false ->
  resolve_ty step sent t = t.
Proof.
  induction t; cbn; intro H; try reflexivity.
  - destruct st; [reflexivity | reflexivity | discriminate].
  - rewrite IHt; [reflexivity | exact H].
  - rewrite IHt; [reflexivity | exact H].
  - rewrite IHt; [reflexivity | exact H].
Qed.

Lemma guards_fit_resolve step sent rest guards :
  guards_no_pending guards = true ->
  guards_fit rest guards = true ->
  guards_fit (map (resolve_ty step sent) rest) guards = true.
Proof.
  revert guards.
  induction rest as [| t ts IH]; intros guards Hnp Hf;
    destruct guards as [| og gs]; cbn in Hf, Hnp; try discriminate.
  - reflexivity.
  - apply andb_true_iff in Hnp as [Hog Hgs].
    destruct og as [req |]; cbn in *.
    + apply andb_true_iff in Hf as [Hft Hfr].
      apply negb_true_iff in Hog.
      assert (Hnt : any_pending t = false) by (eapply fits_ty_no_pending; eauto).
      rewrite (resolve_ty_no_pending step sent t Hnt).
      apply andb_true_iff; split; [exact Hft | apply IH; auto].
    + apply IH; auto.
Qed.

Lemma take_nth_no_pending n gs a rest :
  guards_no_pending gs = true ->
  take_nth n gs = Some (a, rest) ->
  guards_no_pending (a :: rest) = true.
Proof.
  revert gs a rest.
  induction n as [| n' IH]; intros gs a rest Hnp Ht;
    destruct gs as [| x xs]; cbn in Ht, Hnp; try discriminate.
  - inversion Ht; subst; exact Hnp.
  - apply andb_true_iff in Hnp as [Hx Hxs].
    destruct (take_nth n' xs) as [[v vs] |] eqn:E; [| discriminate].
    inversion Ht; subst.
    specialize (IH xs a vs Hxs E).
    cbn in IH |- *. apply andb_true_iff in IH as [Hv Hvs].
    apply andb_true_iff; split; [exact Hv | apply andb_true_iff; auto].
Qed.

Lemma guard_op_preserves_no_pending o gs gs' :
  guards_no_pending gs = true ->
  guard_op o gs = Some gs' ->
  guards_no_pending gs' = true.
Proof.
  intros Hnp Hop.
  destruct o; cbn [guard_op] in Hop;
    try (inversion Hop; subst; exact Hnp);
    try (inversion Hop; subst; cbn; exact Hnp).
  - destruct gs as [| [|] xs]; try discriminate.
    inversion Hop; subst; exact Hnp.
  - destruct (take_nth slot gs) as [[v rest] |] eqn:E; [| discriminate].
    inversion Hop; subst. eapply take_nth_no_pending; eauto.
  - destruct gs as [| x xs]; try discriminate.
    inversion Hop; subst; cbn; exact Hnp.
  - destruct gs as [| [|] xs]; try discriminate.
    inversion Hop; subst; cbn in Hnp; exact Hnp.
  - destruct gs as [| [|] [| y rest]]; try discriminate.
    inversion Hop; subst; exact Hnp.
  - destruct gs as [| [|] xs]; try discriminate.
    inversion Hop; subst; exact Hnp.
  - destruct gs as [| [|] [| y [| z rest]]]; try discriminate.
    inversion Hop; subst; cbn in Hnp; exact Hnp.
  - destruct gs as [| [|] [| y rest]]; try discriminate.
    inversion Hop; subst; cbn in Hnp; exact Hnp.
  - destruct gs as [| [|] xs]; try discriminate.
    inversion Hop; subst; cbn in Hnp; exact Hnp.
Qed.

(** * 3. Runtime Observable-Point Storage Invariant and Container Reconstruction *)

(** Every guarded slot [Some req] in [gs] holds a runtime value satisfying
    [val_has_type ga rho h v req]. *)
Fixpoint guards_val_ok (ga : g_store) (rho : valuation) (h : mheap)
                       (vs : list mval) (gs : storage_guards) : Prop :=
  match vs, gs with
  | [], [] => True
  | _ :: vrest, None :: grest => guards_val_ok ga rho h vrest grest
  | v :: vrest, Some req :: grest =>
      val_has_type ga rho h v req /\ guards_val_ok ga rho h vrest grest
  | _, _ => False
  end.

Theorem guards_fit_implies_val_ok ga rho h vs g gs :
  ctx_matches ga rho h vs g ->
  guards_fit g gs = true ->
  guards_val_ok ga rho h vs gs.
Proof.
  intros HM. revert gs.
  induction HM as [| v t vs' g' Hv Hrest IH]; intros gs HF;
    destruct gs as [| og gsr]; cbn in HF; try discriminate.
  - exact I.
  - destruct og as [req |]; cbn in *.
    + apply andb_true_iff in HF as [Hfit Hfr].
      split; [eapply fits_ty_sound; eauto | apply IH; exact Hfr].
    + apply IH; exact HF.
Qed.

Theorem guards_val_ok_nth ga rho h vs gs idx req :
  guards_val_ok ga rho h vs gs ->
  nth_error gs idx = Some (Some req) ->
  exists v, nth_error vs idx = Some v /\ val_has_type ga rho h v req.
Proof.
  revert vs gs.
  induction idx as [| n IH]; intros vs gs Hval Hnth;
    destruct vs as [| v vr], gs as [| og gr]; cbn in Hval, Hnth;
    try contradiction; try discriminate.
  - inversion Hnth; subst. destruct Hval as [Hv _]. exists v; auto.
  - destruct og as [r0 |].
    + destruct Hval as [_ Hrest]. exact (IH vr gr Hrest Hnth).
    + exact (IH vr gr Hval Hnth).
Qed.

(** Observable-point container reconstruction for [KEndElemMut before after]:
    at any intermediate point where the borrowed element sits at guarded slot
    [idx] with required storage type [elem], reconstructing the vector
    [VVec (before ++ v_elem :: after)] always yields a valid [TVec elem false]. *)
Theorem observable_vec_reconstruct_typed ga rho h vs gs idx elem before after :
  guards_val_ok ga rho h vs gs ->
  nth_error gs idx = Some (Some elem) ->
  Forall (fun w => val_has_type ga rho h w elem) before ->
  Forall (fun w => val_has_type ga rho h w elem) after ->
  exists v_elem,
    nth_error vs idx = Some v_elem /\
    val_has_type ga rho h (VVec (before ++ v_elem :: after)) (TVec elem false).
Proof.
  intros Hval Hnth Hbef Haft.
  destruct (guards_val_ok_nth ga rho h vs gs idx elem Hval Hnth) as [v [Hv Hty]].
  exists v; split; [exact Hv |].
  cbn. exists (before ++ v :: after).
  repeat split; [intro; discriminate |].
  apply Forall_app; split; [exact Hbef | constructor; auto].
Qed.

(** * 4. Local Observable-Point Lemmas Under Their Typing Premises *)

Theorem guard_flow_op_observable_sound ar ret e g gs o gs' ga' rho' h' vs' g' :
  guards_no_pending gs = true ->
  guard_flow ar ret e g gs (SOp o) = Some (Some gs') ->
  (exists e', transfer_op e o g = Some (e', g')) ->
  ctx_matches ga' rho' h' vs' g' ->
  guards_val_ok ga' rho' h' vs' gs' /\
  guards_no_pending gs' = true /\
  guard_count gs' = guard_count gs.
Proof.
  intros Hnp Hgf [e' Htr] Hctx.
  apply guard_flow_op_storage in Hgf as [e0 [g0 [Htr0 [Hop Hfit]]]].
  rewrite Htr in Htr0; inversion Htr0; subst.
  repeat split.
  - eapply guards_fit_implies_val_ok; eauto.
  - eapply guard_op_preserves_no_pending; eauto.
  - eapply guard_op_preserves_count; eauto.
Qed.

(** Entering [SWithElemMut] establishes [guards_fit] and [guards_val_ok] on the
    borrowed element slot [Some elem] immediately, AND preserves [guards_no_pending]. *)
Theorem elem_mut_entry_observable_sound ga rho h elem ke rest orig gsr before e_val after vrest :
  any_pending elem = false ->
  guards_fit (TVec elem ke :: rest) (orig :: gsr) = true ->
  guards_no_pending (orig :: gsr) = true ->
  ctx_matches ga rho h (VVec (before ++ e_val :: after) :: vrest) (TVec elem ke :: rest) ->
  guards_fit (elem :: rest) (Some elem :: gsr) = true /\
  guards_no_pending (Some elem :: gsr) = true /\
  guards_val_ok ga rho h (e_val :: vrest) (Some elem :: gsr) /\
  Forall (fun w => val_has_type ga rho h w elem) before /\
  Forall (fun w => val_has_type ga rho h w elem) after.
Proof.
  intros Hnp_e Hfit Hnp Hctx.
  inversion Hctx as [| ? ? ? ? Hvec Hrest]; subst.
  cbn in Hvec. destruct Hvec as [elems [Heq [_ Hall]]].
  inversion Heq; subst.
  apply Forall_app in Hall as [Hbef Htail].
  inversion Htail as [| ? ? He_ty Haft]; subst.
  assert (Hfr : guards_fit rest gsr = true).
  { destruct orig; cbn in Hfit; [apply andb_true_iff in Hfit as [_ Hfr]; exact Hfr | exact Hfit]. }
  assert (Hngr : guards_no_pending gsr = true).
  { cbn in Hnp; apply andb_true_iff in Hnp as [_ Hngr]; exact Hngr. }
  assert (Hf_in : guards_fit (elem :: rest) (Some elem :: gsr) = true).
  { cbn; apply andb_true_iff; split; [apply fits_ty_refl | exact Hfr]. }
  assert (Hnp_in : guards_no_pending (Some elem :: gsr) = true).
  { cbn; rewrite Hnp_e; exact Hngr. }
  split; [exact Hf_in |].
  split; [exact Hnp_in |].
  split; [eapply guards_fit_implies_val_ok; [constructor; eassumption | exact Hf_in] |].
  split; [exact Hbef | exact Haft].
Qed.

(** Runtime-branch soundness for [SPopBranch] and [SWhilePop]:
    - Non-empty runtime vector [VVec (x :: xs)] forces [ke = false], so the
      [yes] / loop-body branch preserves [guards_fit] and [guards_val_ok]
      unconditionally (even for nested vectors).
    - Empty runtime vector [VVec []] takes the [no] / exit branch with
      [TVec elem true], which also preserves [guards_fit] and [guards_val_ok]. *)
Theorem vec_pop_runtime_branches_observable_sound ga rho h elem ke rest v gsr elems vrest :
  guards_fit (TVec elem ke :: rest) (v :: gsr) = true ->
  ctx_matches ga rho h (VVec elems :: vrest) (TVec elem ke :: rest) ->
  match elems with
  | x :: xs =>
      guards_fit (elem :: TVec elem false :: rest) (None :: v :: gsr) = true /\
      guards_val_ok ga rho h (x :: VVec xs :: vrest) (None :: v :: gsr)
  | [] =>
      guards_fit (TVec elem true :: rest) (v :: gsr) = true /\
      guards_val_ok ga rho h (VVec [] :: vrest) (v :: gsr)
  end.
Proof.
  intros Hfit Hctx.
  inversion Hctx as [| ? ? ? ? Hvec Hrest]; subst.
  cbn in Hvec. destruct Hvec as [es [Heq [Hke Hall]]].
  inversion Heq; subst.
  destruct es as [| x xs].
  - assert (Hf_no : guards_fit (TVec elem true :: rest) (v :: gsr) = true).
    { destruct v as [req |]; cbn in Hfit |- *; [| exact Hfit].
      apply andb_true_iff in Hfit as [Hv Hfr].
      apply andb_true_iff; split; [eapply fits_ty_vec_empty; eauto | exact Hfr]. }
    split; [exact Hf_no |].
    eapply guards_fit_implies_val_ok; [| exact Hf_no].
    constructor; [cbn; exists []; repeat split; constructor | exact Hrest].
  - destruct ke; [exfalso; specialize (Hke eq_refl); discriminate |].
    inversion Hall as [| ? ? Hx Hxs]; subst.
    assert (Hf_yes : guards_fit (elem :: TVec elem false :: rest) (None :: v :: gsr) = true)
      by (cbn; exact Hfit).
    split; [exact Hf_yes |].
    eapply guards_fit_implies_val_ok; [| exact Hf_yes].
    constructor; [exact Hx |].
    constructor; [cbn; exists xs; repeat split; [intro; discriminate | exact Hxs] | exact Hrest].
Qed.

(** Call-step resolution [SMatchRes] preserves [guards_fit] and [guards_val_ok]
    on both resolved branches whenever [guards_no_pending] holds. *)
Theorem match_res_observable_sound ga rho h step sent rest gsr vrest :
  guards_no_pending gsr = true ->
  guards_fit rest gsr = true ->
  ctx_matches ga rho h vrest (map (resolve_ty step sent) rest) ->
  guards_fit (map (resolve_ty step sent) rest) gsr = true /\
  guards_val_ok ga rho h vrest gsr.
Proof.
  intros Hnp Hfit Hctx.
  assert (Hfr : guards_fit (map (resolve_ty step sent) rest) gsr = true)
    by (apply guards_fit_resolve; auto).
  split; [exact Hfr | eapply guards_fit_implies_val_ok; eauto].
Qed.

(** * 5. L21 Necessity and Source-Identity Boundary Separation Theorems *)

(** Necessity 1: Inside [SWithElemMut] on a [Vec<Pkt +Live +ChecksumValid>],
    executing [OpWritePayload] strips [csum = true] to [csum = false] and
    immediately violates [guards_val_ok] at the post-op observable point —
    even if later instructions attempt to re-seal before exiting [SWithElemMut]. *)
Theorem l21_write_payload_violates_observable_storage
        ga rho h tid rid r vrest gsr :
  ~ guards_val_ok ga rho h
      (VPkt tid rid true false :: vrest)
      (Some (TPkt r (PSLive true)) :: gsr).
Proof.
  cbn. intros [Hty _].
  destruct Hty as (tid' & rid' & live' & csum' & Heq & _ & _ & Hcsum & _).
  inversion Heq; subst.
  specialize (Hcsum eq_refl); discriminate.
Qed.

(** Necessity 2: Inside [SWithElemMut] on a [Vec<Pkt +Live>], executing
    [OpAbortPkt] turns [live = true] to [live = false] and immediately violates
    [guards_val_ok] at the post-op observable point. *)
Theorem l21_abort_pkt_violates_observable_storage
        ga rho h tid rid r csum vrest gsr :
  ~ guards_val_ok ga rho h
      (VPkt tid rid false false :: vrest)
      (Some (TPkt r (PSLive csum)) :: gsr).
Proof.
  cbn. intros [Hty _].
  destruct Hty as (tid' & rid' & live' & csum' & Heq & _ & Hlive & _).
  inversion Heq; subst; discriminate.
Qed.

(** Separation Theorem (R10 / B5 relaxation criterion):
    Replacing a guarded [TPkt r (PSLive false)] slot with a distinct live ticket
    [VPkt tid2 rid true false] ([tid1 <> tid2]) of the exact same ring/type
    STILL satisfies the type-only observable storage invariant [guards_val_ok]
    and container reconstruction [observable_vec_reconstruct_typed], whereas
    [guard_op] rejects dropping or pushing a guarded slot because [guard_flow]
    additionally enforces source-identity preservation. *)
Theorem l21_same_type_swap_separates_type_obs_from_identity
        ga rho h tid2 rid r outc vrest gsr before after :
  v_ring rho r = rid ->
  nth_error (rings h) rid = Some (RingEntry true outc) ->
  guards_val_ok ga rho h vrest gsr ->
  Forall (fun w => val_has_type ga rho h w (TPkt r (PSLive false))) before ->
  Forall (fun w => val_has_type ga rho h w (TPkt r (PSLive false))) after ->
  guards_val_ok ga rho h
    (VPkt tid2 rid true false :: vrest)
    (Some (TPkt r (PSLive false)) :: gsr) /\
  val_has_type ga rho h
    (VVec (before ++ VPkt tid2 rid true false :: after))
    (TVec (TPkt r (PSLive false)) false) /\
  guard_op OpDrop (Some (TPkt r (PSLive false)) :: gsr) = None /\
  guard_op OpVecPush (Some (TPkt r (PSLive false)) :: None :: gsr) = None.
Proof.
  intros Hring Hlive Hrest Hbef Haft.
  assert (Hpkt : val_has_type ga rho h (VPkt tid2 rid true false) (TPkt r (PSLive false))).
  { cbn. exists tid2, rid, true, false.
    repeat split; [exact Hring | intro; discriminate | exists outc; exact Hlive]. }
  assert (Hgv : guards_val_ok ga rho h
                  (VPkt tid2 rid true false :: vrest)
                  (Some (TPkt r (PSLive false)) :: gsr))
    by (cbn; split; [exact Hpkt | exact Hrest]).
  split; [exact Hgv |].
  split; [| split; reflexivity].
  destruct (observable_vec_reconstruct_typed ga rho h
              (VPkt tid2 rid true false :: vrest)
              (Some (TPkt r (PSLive false)) :: gsr)
              0 (TPkt r (PSLive false)) before after
              Hgv eq_refl Hbef Haft) as [v [Hv Hvec]].
  cbn in Hv; inversion Hv; subst; exact Hvec.
Qed.

Print Assumptions guards_fit_implies_val_ok.
Print Assumptions observable_vec_reconstruct_typed.
Print Assumptions guard_flow_op_observable_sound.
Print Assumptions elem_mut_entry_observable_sound.
Print Assumptions vec_pop_runtime_branches_observable_sound.
Print Assumptions match_res_observable_sound.
Print Assumptions l21_write_payload_violates_observable_storage.
Print Assumptions l21_abort_pkt_violates_observable_storage.
Print Assumptions l21_same_type_swap_separates_type_obs_from_identity.

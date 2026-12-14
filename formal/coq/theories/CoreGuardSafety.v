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
       entry.
    4. Proves necessity and boundary separation for L21:
       - [OpWritePayload] (stripping ChecksumValid) and [OpAbortPkt] (spending
         a live ticket) inside [SWithElemMut] immediately violate
         [guards_val_ok] at the post-op observable point, proving [guard_flow]'s
         rejection is semantically necessary for observable storage-type safety.
       - Conversely, replacing a guarded [TPkt r (PSLive false)] slot with a
         distinct live ticket of the exact same type still satisfies the
         type-only observable invariant [guards_val_ok], separating
         fixed-storage-type safety from source-identity preservation (R10/B5).
    5. Embeds [guard_flow] / [guards_val_ok] into a complete guard-enriched
       continuation typing [guarded_k] and runtime invariant [guarded_mstate],
       proving [core_guard_preservation], [core_guarded_reachable], and
       [core_reachable_observable_storage_sound] across all Core-Cap statements
       and primitive operations.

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

(** * 6. Complete Multi-Step [guarded_k] Embedding and Reachability Soundness (C3) *)

Definition guards_wf (e : st_env) (gs : storage_guards) : bool :=
  forallb (fun og => match og with None => true | Some req => wf_ty e req end) gs.

Definition weak_fits_ty (actual expected : cty) : bool :=
  match actual, expected with
  | TVec e1 _, TVec e2 _ => cty_eqb e1 e2
  | _, _ => fits_ty actual expected
  end.

Fixpoint weak_guards_fit (g : list cty) (gs : storage_guards) : bool :=
  match g, gs with
  | [], [] => true
  | _ :: gr, None :: gsr => weak_guards_fit gr gsr
  | t :: gr, Some req :: gsr => weak_fits_ty t req && weak_guards_fit gr gsr
  | _, _ => false
  end.

Definition gcount (Q : option cty -> bool) (gs : storage_guards) : nat :=
  length (filter Q gs).

Lemma gcount_zero_forallb (P : option cty -> bool) gs :
  gcount (fun og => negb (P og)) gs = 0 <-> forallb P gs = true.
Proof.
  induction gs as [| x xs IH]; cbn; [split; auto |].
  unfold gcount in *. cbn.
  destruct (P x) eqn:HP; cbn.
  - exact IH.
  - split; [intro H; discriminate | intro H; discriminate].
Qed.

Lemma take_nth_gcount Q n gs a rest :
  take_nth n gs = Some (a, rest) ->
  gcount Q (a :: rest) = gcount Q gs.
Proof.
  revert gs a rest. induction n; intros gs a rest T;
    destruct gs as [| x xs]; cbn in T; try discriminate.
  - inversion T; subst. reflexivity.
  - destruct (take_nth n xs) as [[v vs] |] eqn:E; try discriminate.
    inversion T; subst. specialize (IHn _ _ _ E).
    unfold gcount in *; cbn in *.
    destruct (Q a), (Q x); cbn in *; lia.
Qed.

Lemma guard_op_preserves_gcount Q o gs gs' :
  Q None = false ->
  guard_op o gs = Some gs' ->
  gcount Q gs' = gcount Q gs.
Proof.
  intros HQ Hop.
  destruct o; cbn [guard_op] in Hop;
    try (inversion Hop; subst; unfold gcount; cbn; rewrite ?HQ; reflexivity).
  - destruct gs as [| [|] xs]; try discriminate.
    inversion Hop; subst; unfold gcount; cbn; rewrite ?HQ; reflexivity.
  - destruct (take_nth slot gs) as [[v rest] |] eqn:E; try discriminate.
    inversion Hop; subst; exact (take_nth_gcount Q slot gs v rest E).
  - destruct gs as [| x xs]; try discriminate.
    inversion Hop; subst; unfold gcount; cbn; rewrite ?HQ; reflexivity.
  - destruct gs as [| [|] xs]; try discriminate.
    inversion Hop; subst; unfold gcount; cbn; rewrite ?HQ; reflexivity.
  - destruct gs as [| [|] [| y rest]]; try discriminate.
    inversion Hop; subst; unfold gcount; cbn; rewrite ?HQ; reflexivity.
  - destruct gs as [| [|] xs]; try discriminate.
    inversion Hop; subst; unfold gcount; cbn; rewrite ?HQ; reflexivity.
  - destruct gs as [| [|] [| y [| z rest]]]; try discriminate.
    inversion Hop; subst; unfold gcount; cbn; rewrite ?HQ; reflexivity.
  - destruct gs as [| [|] [| y rest]]; try discriminate.
    inversion Hop; subst; unfold gcount; cbn; rewrite ?HQ; reflexivity.
  - destruct gs as [| [|] xs]; try discriminate.
    inversion Hop; subst; unfold gcount; cbn; rewrite ?HQ; reflexivity.
Qed.

Lemma join_guards_cases og1 og2 og :
  join_guards og1 og2 = Some og ->
  (og1 = Some None /\ og2 = Some og) \/
  (og2 = Some None /\ og1 = Some og) \/
  (exists gs, og1 = Some (Some gs) /\ og2 = Some (Some gs) /\ og = Some gs).
Proof.
  destruct og1 as [[g1 |] |]; destruct og2 as [[g2 |] |]; cbn; intro H;
    try discriminate.
  - destruct (guards_eqb g1 g2) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; subst.
    inversion H; subst. right; right; exists g2; auto.
  - inversion H; subst; right; left; auto.
  - inversion H; subst; left; auto.
  - inversion H; subst; left; auto.
Qed.

Lemma guard_flow_preserves_gcount Q s :
  Q None = false ->
  forall ar ret e g gs gs',
    guard_flow ar ret e g gs s = Some (Some gs') ->
    gcount Q gs' = gcount Q gs.
Proof.
  intros HQ.
  induction s; intros ar ret e g gs gs' GF; cbn [guard_flow] in GF;
    try discriminate.
  - destruct (guards_fit g gs); [| discriminate]; inversion GF; reflexivity.
  - destruct (transfer_op e o g) as [[e' g'] |]; [| discriminate].
    destruct (guard_op o gs) as [next |] eqn:Hop; [| discriminate].
    destruct (guards_fit g' next); [| discriminate].
    inversion GF; subst. exact (guard_op_preserves_gcount Q o gs _ HQ Hop).
  - destruct (check_stmt ar ret e g s1) as [[e1 [g1 |]] |]; try discriminate.
    destruct (guard_flow ar ret e g gs s1) as [[gs1 |] |] eqn:GF1; try discriminate.
    transitivity (gcount Q gs1).
    + exact (IHs2 ar ret e1 g1 gs1 gs' GF).
    + exact (IHs1 ar ret e g gs gs1 GF1).
  - destruct g as [| t rest]; try discriminate.
    destruct t; try discriminate; destruct gs as [| [|] gsr]; try discriminate.
    + specialize (IHs2 ar ret e rest gsr gs' GF).
      unfold gcount in *; cbn in *; rewrite HQ; exact IHs2.
    + exact (IHs1 ar ret e (t :: rest) (None :: gsr) gs' GF).
    + apply join_guards_cases in GF as [[_ GF2] | [[_ GF1] | [gs0 [GF1 [_ Heq]]]]].
      * specialize (IHs2 ar ret e rest gsr gs' GF2).
        unfold gcount in *; cbn in *; rewrite HQ; exact IHs2.
      * exact (IHs1 ar ret e (t :: rest) (None :: gsr) gs' GF1).
      * inversion Heq; subst gs0. exact (IHs1 ar ret e (t :: rest) (None :: gsr) gs' GF1).
  - destruct g as [| t rest]; try discriminate.
    destruct t; try discriminate; destruct gs as [| [|] gsr]; try discriminate.
    apply join_guards_cases in GF as [[_ GF2] | [[_ GF1] | [gs0 [GF1 [_ Heq]]]]].
    + specialize (IHs2 ar ret e (map (resolve_ty step_id false) rest) gsr gs' GF2).
      unfold gcount in *; cbn in *; rewrite HQ; exact IHs2.
    + specialize (IHs1 ar ret e (map (resolve_ty step_id true) rest) gsr gs' GF1).
      unfold gcount in *; cbn in *; rewrite HQ; exact IHs1.
    + inversion Heq; subst gs0.
      specialize (IHs1 ar ret e (map (resolve_ty step_id true) rest) gsr gs' GF1).
      unfold gcount in *; cbn in *; rewrite HQ; exact IHs1.
  - destruct g as [| t rest]; try discriminate.
    destruct t; try discriminate; destruct gs as [| v gsr]; try discriminate.
    apply join_guards_cases in GF as [[_ GF2] | [[_ GF1] | [gs0 [GF1 [_ Heq]]]]].
    + exact (IHs2 ar ret e (TVec t true :: rest) (v :: gsr) gs' GF2).
    + specialize (IHs1 ar ret e (t :: TVec t false :: rest) (None :: v :: gsr) gs' GF1).
      unfold gcount in *; cbn in *; rewrite HQ in IHs1; exact IHs1.
    + inversion Heq; subst gs0.
      specialize (IHs1 ar ret e (t :: TVec t false :: rest) (None :: v :: gsr) gs' GF1).
      unfold gcount in *; cbn in *; rewrite HQ in IHs1; exact IHs1.
  - destruct g as [| t rest]; try discriminate.
    destruct t; try discriminate; destruct gs as [| v gsr]; try discriminate.
    destruct (guard_flow false ret e (t :: TVec t false :: rest) (None :: v :: gsr) s)
      as [[gs1 |] |]; try discriminate.
    + destruct (guards_eqb gs1 (v :: gsr)); [| discriminate]; inversion GF; reflexivity.
    + inversion GF; reflexivity.
  - destruct g as [| t1 g1]; [discriminate|].
    destruct t1; try discriminate.
    destruct g1 as [| t2 rest]; [discriminate|].
    destruct t2; try discriminate.
    destruct gs as [| [|] [| rg gsr]]; try discriminate.
    apply join_guards_cases in GF as [[_ GF2] | [[_ GF1] | [gs0 [GF1 [_ Heq]]]]].
    + exact (IHs2 ar ret e (TPkt ring (PSLive true) :: TRing ring :: rest) (None :: rg :: gsr) gs' GF2).
    + exact (IHs1 ar ret e (TPkt ring PSSpent :: TRing ring :: rest) (None :: rg :: gsr) gs' GF1).
    + inversion Heq; subst gs0.
      exact (IHs1 ar ret e (TPkt ring PSSpent :: TRing ring :: rest) (None :: rg :: gsr) gs' GF1).
  - destruct g as [| t rest]; try discriminate.
    destruct t; try discriminate; destruct locked; try discriminate.
    destruct gs as [| a gsr]; try discriminate.
    destruct (guard_flow false ret e (TRegionCap reg :: TArena reg true :: rest)
                (None :: option_map (fun _ => TArena reg true) a :: gsr) s)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    destruct gs_b as [| [|] [| lk gsr']]; try discriminate.
    destruct (guards_eqb [lk] [option_map (fun _ => TArena reg true) a]) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; inversion Heq; subst lk.
    inversion GF; subst gs'.
    specialize (IHs false ret e (TRegionCap reg :: TArena reg true :: rest)
                  (None :: option_map (fun _ => TArena reg true) a :: gsr)
                  (None :: option_map (fun _ => TArena reg true) a :: gsr') GFb).
    unfold gcount in *; cbn in *; rewrite HQ in IHs.
    destruct (Q (option_map (fun _ => TArena reg true) a)); cbn in IHs;
      destruct (Q a); cbn; lia.
  - destruct g as [| a rest]; try discriminate.
    destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret (inc_frame e)
                (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest)
                (None :: Some (TBorrowed (st_frame e) a) :: gsr) s)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    destruct gs_b as [| br gsr']; try discriminate.
    destruct (guards_eqb [br] [Some (TBorrowed (st_frame e) a)]) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; inversion Heq; subst br.
    inversion GF; subst gs'.
    specialize (IHs false ret (inc_frame e)
                  (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest)
                  (None :: Some (TBorrowed (st_frame e) a) :: gsr)
                  (Some (TBorrowed (st_frame e) a) :: gsr') GFb).
    unfold gcount in *; cbn in *; rewrite HQ in IHs.
    destruct (Q (Some (TBorrowed (st_frame e) a))); cbn in IHs;
      destruct (Q orig); cbn; lia.
  - destruct g as [| t rest]; try discriminate.
    destruct t; try discriminate; destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret e (t :: rest) (Some t :: gsr) s)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    destruct gs_b as [| el gsr']; try discriminate.
    destruct (guards_eqb [el] [Some t]) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; inversion Heq; subst el.
    inversion GF; subst gs'.
    specialize (IHs false ret e (t :: rest) (Some t :: gsr) (Some t :: gsr') GFb).
    unfold gcount in *; cbn in *.
    destruct (Q (Some t)); cbn in IHs; destruct (Q orig); cbn; lia.
  - destruct g as [| t rest]; try discriminate.
    destruct t; try discriminate; destruct gs as [| [|] gsr]; try discriminate.
    apply join_guards_cases in GF as [[_ GF2] | [[_ GF1] | [gs0 [GF1 [_ Heq]]]]].
    + exact (IHs2 ar ret e (TRing ring :: rest) (None :: gsr) gs' GF2).
    + exact (IHs1 ar ret e (TRingSpent :: rest) (None :: gsr) gs' GF1).
    + inversion Heq; subst gs0.
      exact (IHs1 ar ret e (TRingSpent :: rest) (None :: gsr) gs' GF1).
Qed.

Lemma guard_flow_preserves_forallb (P : option cty -> bool) ar ret e g gs s gs' :
  P None = true ->
  forallb P gs = true ->
  guard_flow ar ret e g gs s = Some (Some gs') ->
  forallb P gs' = true.
Proof.
  intros HP Hall GF.
  apply gcount_zero_forallb.
  assert (HQ : (fun og => negb (P og)) None = false) by (cbn; rewrite HP; reflexivity).
  rewrite (guard_flow_preserves_gcount (fun og => negb (P og)) s HQ ar ret e g gs gs' GF).
  apply gcount_zero_forallb; exact Hall.
Qed.

Lemma guard_flow_preserves_no_pending ar ret e g gs s gs' :
  guards_no_pending gs = true ->
  guard_flow ar ret e g gs s = Some (Some gs') ->
  guards_no_pending gs' = true.
Proof.
  intros Hnp GF.
  eapply guard_flow_preserves_forallb; [reflexivity | exact Hnp | exact GF].
Qed.

Lemma guards_wf_mono e1 e2 gs :
  env_le e1 e2 ->
  guards_wf e1 gs = true ->
  guards_wf e2 gs = true.
Proof.
  intros LE. induction gs as [| [req |] gsr IH]; cbn; auto.
  intro H; apply andb_true_iff in H as [Hr Hrest].
  apply andb_true_iff; split; [eapply wf_ty_mono; eassumption | exact (IH Hrest)].
Qed.

Lemma guards_wf_frame_lt e gs :
  guards_wf e gs = true ->
  forallb (fun og => match og with None => true | Some req => frame_lt (st_frame e) req end) gs = true.
Proof.
  induction gs as [| [req |] gsr IH]; cbn; auto.
  intro H; apply andb_true_iff in H as [Hr Hrest].
  apply andb_true_iff; split; [exact (wf_ty_frame_lt _ _ Hr) | exact (IH Hrest)].
Qed.

Lemma guards_wf_restore_frame fid e_body gs :
  guards_wf e_body gs = true ->
  forallb (fun og => match og with None => true | Some req => frame_lt fid req end) gs = true ->
  guards_wf (with_frame fid e_body) gs = true.
Proof.
  induction gs as [| [req |] gsr IH]; cbn; auto.
  intros Hw Hf.
  apply andb_true_iff in Hw as [Hw1 Hwr].
  apply andb_true_iff in Hf as [Hf1 Hfr].
  apply andb_true_iff; split; [| exact (IH Hwr Hfr)].
  clear -Hw1 Hf1.
  induction req; cbn in *; auto;
    try (apply andb_true_iff in Hw1 as [Ha Hb]; apply andb_true_iff in Hf1 as [Fa Fb];
         apply andb_true_iff; split; auto).
  - apply andb_true_iff in Hw1 as [Ha Hb].
    apply andb_true_iff; split; [exact Ha | exact (IHreq Hb Hf1)].
Qed.

Lemma fits_ty_implies_weak a req :
  fits_ty a req = true -> weak_fits_ty a req = true.
Proof.
  destruct a, req; cbn; auto.
  unfold fits_ty; cbn.
  destruct (cty_eqb a req) eqn:Heq; [| discriminate].
  intros _; reflexivity.
Qed.

Lemma guards_fit_implies_weak g gs :
  guards_fit g gs = true -> weak_guards_fit g gs = true.
Proof.
  revert gs. induction g as [| t gr IH]; intros [| [req |] gsr] H; cbn in *; try discriminate; auto.
  apply andb_true_iff in H as [Ht Hr].
  apply andb_true_iff; split; [apply fits_ty_implies_weak; exact Ht | exact (IH _ Hr)].
Qed.

Lemma weak_fits_ty_refl t : weak_fits_ty t t = true.
Proof. apply fits_ty_implies_weak, fits_ty_refl. Qed.

Lemma join_ty_lub_weak_fits a b j req :
  weak_fits_ty a req = true ->
  weak_fits_ty b req = true ->
  join_ty a b = Some j ->
  weak_fits_ty j req = true.
Proof.
  intros Ha Hb HJ.
  destruct a as [| | | | | | | | | | | | | | e1 k1];
    destruct b as [| | | | | | | | | | | | | | e2 k2];
    try (apply fits_ty_implies_weak; eapply join_ty_lub_fits;
         [exact Ha | exact Hb | exact HJ]);
    try (cbn [join_ty cty_eqb] in HJ; discriminate);
    try (destruct st; cbn [join_ty cty_eqb] in HJ; discriminate);
    try (destruct st0; cbn [join_ty cty_eqb] in HJ; discriminate).
  cbn [join_ty] in HJ.
  destruct (cty_eqb e1 e2) eqn:Heq; [| discriminate].
  apply cty_eqb_spec in Heq; subst e2. inversion HJ; subst j.
  destruct req; cbn in Ha |- *; exact Ha.
Qed.

Lemma weak_guards_fit_join_ctx g1 g2 g gs :
  weak_guards_fit g1 gs = true ->
  weak_guards_fit g2 gs = true ->
  join_ctx g1 g2 = Some g ->
  weak_guards_fit g gs = true.
Proof.
  revert g2 g gs.
  induction g1 as [| a r1 IH]; intros [| b r2] g [| og gsr] H1 H2 HJ;
    cbn in *; try discriminate; try (inversion HJ; subst; reflexivity).
  destruct (join_ty a b) as [c |] eqn:Jc; [| discriminate].
  destruct (join_ctx r1 r2) as [rest |] eqn:Jr; [| discriminate].
  inversion HJ; subst.
  destruct og as [req |]; cbn in *.
  - apply andb_true_iff in H1 as [Ha Hr1].
    apply andb_true_iff in H2 as [Hb Hr2].
    apply andb_true_iff; split; [exact (join_ty_lub_weak_fits a b c req Ha Hb Jc) | exact (IH r2 rest gsr Hr1 Hr2 Jr)].
  - exact (IH r2 rest gsr H1 H2 Jr).
Qed.

Lemma weak_fits_ty_no_pending t req :
  weak_fits_ty t req = true ->
  any_pending req = false ->
  any_pending t = false.
Proof.
  destruct t, req; cbn [weak_fits_ty]; try (apply fits_ty_no_pending; fail).
  intros Heq Hnp. apply cty_eqb_spec in Heq; subst; exact Hnp.
Qed.

Lemma weak_guards_fit_resolve step sent rest guards :
  guards_no_pending guards = true ->
  weak_guards_fit rest guards = true ->
  weak_guards_fit (map (resolve_ty step sent) rest) guards = true.
Proof.
  revert guards.
  induction rest as [| t ts IH]; intros [| og gs] Hnp Hf; cbn in *; try discriminate; auto.
  apply andb_true_iff in Hnp as [Hog Hgs].
  destruct og as [req |]; cbn in *.
  - apply andb_true_iff in Hf as [Hft Hfr].
    apply negb_true_iff in Hog.
    assert (Hnt : any_pending t = false) by (eapply weak_fits_ty_no_pending; eauto).
    rewrite (resolve_ty_no_pending step sent t Hnt).
    apply andb_true_iff; split; [exact Hft | apply IH; auto].
  - apply IH; auto.
Qed.

Lemma guard_flow_none_agree ar ret e g gs s e_out :
  typed_stmt ar ret e g s e_out None ->
  forall og, guard_flow ar ret e g gs s = Some og -> og = None.
Proof.
  intros TS. remember None as o eqn:Ho. revert gs Ho.
  induction TS; intros gs Ho og GF; try discriminate; cbn [guard_flow] in GF;
    try (inversion GF; reflexivity); subst.
  - pose proof (proj2 (check_stmt_spec _ _ _ _ _ _ _) TS1) as Hcs1.
    rewrite Hcs1 in GF.
    destruct (guard_flow allow_ret ret e g gs s1) as [[gs1 |] |] eqn:GF1; try discriminate.
    exact (IHTS2 gs1 eq_refl og GF).
  - destruct gs as [| [] gsr]; try discriminate; exact (IHTS gsr eq_refl og GF).
  - destruct gs as [| [] gsr]; try discriminate; exact (IHTS (None :: gsr) eq_refl og GF).
  - destruct gs as [| [] gsr]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H;
      try (destruct (join_ctx g1 g2); discriminate); try discriminate.
    apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [GF1 [GF2 _]]]]].
    + exact (IHTS2 gsr eq_refl og GF2).
    + exact (IHTS1 (None :: gsr) eq_refl og GF1).
    + specialize (IHTS1 (None :: gsr) eq_refl (Some gs0) GF1); discriminate.
  - destruct gs as [| [] gsr]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H;
      try (destruct (join_ctx g1 g2); discriminate); try discriminate.
    apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [GF1 [GF2 _]]]]].
    + exact (IHTS2 gsr eq_refl og GF2).
    + exact (IHTS1 gsr eq_refl og GF1).
    + specialize (IHTS1 gsr eq_refl (Some gs0) GF1); discriminate.
  - destruct gs as [| v gsr]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H;
      try (destruct (join_ctx g1 g2); discriminate); try discriminate.
    apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [GF1 [GF2 _]]]]].
    + exact (IHTS2 (v :: gsr) eq_refl og GF2).
    + exact (IHTS1 (None :: v :: gsr) eq_refl og GF1).
    + specialize (IHTS2 (v :: gsr) eq_refl (Some gs0) GF2); discriminate.
  - destruct gs as [| [] [| rg gsr]]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H;
      try (destruct (join_ctx g1 g2); discriminate); try discriminate.
    apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [GF1 [GF2 _]]]]].
    + exact (IHTS2 (None :: rg :: gsr) eq_refl og GF2).
    + exact (IHTS1 (None :: rg :: gsr) eq_refl og GF1).
    + specialize (IHTS1 (None :: rg :: gsr) eq_refl (Some gs0) GF1); discriminate.
  - destruct gs as [| a gsr]; try discriminate.
    destruct (guard_flow false ret e (TRegionCap reg :: TArena reg true :: rest)
                (None :: option_map (fun _ => TArena reg true) a :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    + specialize (IHTS _ eq_refl _ GFb); discriminate.
    + inversion GF; reflexivity.
  - destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret (inc_frame e) (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest)
                (None :: Some (TBorrowed (st_frame e) a) :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    + specialize (IHTS _ eq_refl _ GFb); discriminate.
    + inversion GF; reflexivity.
  - destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: rest) (Some elem :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    + specialize (IHTS _ eq_refl _ GFb); discriminate.
    + inversion GF; reflexivity.
  - destruct gs as [| [] gsr]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H;
      try (destruct (join_ctx g1 g2); discriminate); try discriminate.
    apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [GF1 [GF2 _]]]]].
    + exact (IHTS2 (None :: gsr) eq_refl og GF2).
    + exact (IHTS1 (None :: gsr) eq_refl og GF1).
    + specialize (IHTS1 (None :: gsr) eq_refl (Some gs0) GF1); discriminate.
Qed.

Lemma guard_flow_some_agree ar ret e g gs s e_out g_out :
  typed_stmt ar ret e g s e_out (Some g_out) ->
  forall og, guard_flow ar ret e g gs s = Some og ->
  exists gs_out, og = Some gs_out.
Proof.
  intros TS. remember (Some g_out) as o eqn:Ho. revert g_out gs Ho.
  induction TS; intros g_out gs Ho og GF; try discriminate; cbn [guard_flow] in GF;
    try (inversion Ho; subst).
  - destruct (guards_fit g_out gs); [| discriminate]; inversion GF; eauto.
  - rewrite H in GF. destruct (guard_op o gs); [| discriminate].
    destruct (guards_fit g_out s); [| discriminate]; inversion GF; eauto.
  - pose proof (proj2 (check_stmt_spec _ _ _ _ _ _ _) TS1) as Hcs1.
    rewrite Hcs1 in GF.
    destruct (guard_flow allow_ret ret e g gs s1) as [[gs1 |] |] eqn:GF1; try discriminate.
    exact (IHTS2 g_out gs1 eq_refl og GF).
  - destruct gs as [| [] gsr]; try discriminate; exact (IHTS g_out gsr eq_refl og GF).
  - destruct gs as [| [] gsr]; try discriminate; exact (IHTS g_out (None :: gsr) eq_refl og GF).
  - destruct gs as [| [] gsr]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 (None :: gsr) eq_refl None GF1) as [? ?]; discriminate.
      * destruct (IHTS2 g2 gsr eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 (None :: gsr) eq_refl None GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 (None :: gsr) eq_refl og GF1).
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * exact (IHTS2 g2 gsr eq_refl og GF2).
      * destruct (IHTS2 g2 gsr eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
  - destruct gs as [| [] gsr]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 gsr eq_refl None GF1) as [? ?]; discriminate.
      * destruct (IHTS2 g2 gsr eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 gsr eq_refl None GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 gsr eq_refl og GF1).
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * exact (IHTS2 g2 gsr eq_refl og GF2).
      * destruct (IHTS2 g2 gsr eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
  - destruct gs as [| v gsr]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 (None :: v :: gsr) eq_refl None GF1) as [? ?]; discriminate.
      * destruct (IHTS2 g2 (v :: gsr) eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 (None :: v :: gsr) eq_refl None GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 (None :: v :: gsr) eq_refl og GF1).
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * exact (IHTS2 g2 (v :: gsr) eq_refl og GF2).
      * destruct (IHTS2 g2 (v :: gsr) eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
  - destruct gs as [| v gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: TVec elem false :: rest) (None :: v :: gsr) body)
      as [[gs1 |] |] eqn:GFb; try discriminate.
    + destruct (guards_eqb gs1 (v :: gsr)); [| discriminate]; inversion GF; eauto.
    + inversion GF; eauto.
  - destruct gs as [| [] [| rg gsr]]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 (None :: rg :: gsr) eq_refl None GF1) as [? ?]; discriminate.
      * destruct (IHTS2 g2 (None :: rg :: gsr) eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 (None :: rg :: gsr) eq_refl None GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 (None :: rg :: gsr) eq_refl og GF1).
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * exact (IHTS2 g2 (None :: rg :: gsr) eq_refl og GF2).
      * destruct (IHTS2 g2 (None :: rg :: gsr) eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
  - destruct gs as [| a gsr]; try discriminate.
    destruct (guard_flow false ret e (TRegionCap reg :: TArena reg true :: rest)
                (None :: option_map (fun _ => TArena reg true) a :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    + destruct gs_b as [| [] [| lk gsr']]; try discriminate.
      destruct (guards_eqb [lk] [option_map (fun _ => TArena reg true) a]); [| discriminate].
      inversion GF; eauto.
    + destruct (IHTS _ _ eq_refl None GFb) as [? ?]; discriminate.
  - destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret (inc_frame e) (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest)
                (None :: Some (TBorrowed (st_frame e) a) :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    + destruct gs_b as [| br gsr']; try discriminate.
      destruct (guards_eqb [br] [Some (TBorrowed (st_frame e) a)]); [| discriminate].
      inversion GF; eauto.
    + destruct (IHTS _ _ eq_refl None GFb) as [? ?]; discriminate.
  - destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: rest) (Some elem :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    + destruct gs_b as [| el gsr']; try discriminate.
      destruct (guards_eqb [el] [Some elem]); [| discriminate].
      inversion GF; eauto.
    + destruct (IHTS _ _ eq_refl None GFb) as [? ?]; discriminate.
  - destruct gs as [| v gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: TVec elem false :: rest) (None :: v :: gsr) body)
      as [[gs1 |] |] eqn:GFb; try discriminate.
    + destruct (guards_eqb gs1 (v :: gsr)); [| discriminate]; inversion GF; eauto.
    + inversion GF; eauto.
  - destruct gs as [| [] gsr]; try discriminate.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 (None :: gsr) eq_refl None GF1) as [? ?]; discriminate.
      * destruct (IHTS2 g2 (None :: gsr) eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * destruct (IHTS1 g1 (None :: gsr) eq_refl None GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 (None :: gsr) eq_refl og GF1).
      * exists gs0; exact Heq.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 GF2] | [[GF2 GF1] | [gs0 [_ [_ Heq]]]]].
      * exact (IHTS2 g2 (None :: gsr) eq_refl og GF2).
      * destruct (IHTS2 g2 (None :: gsr) eq_refl None GF2) as [? ?]; discriminate.
      * exists gs0; exact Heq.
Qed.

Lemma guard_flow_out_weak_fits ar ret e g gs s e_out g_out gs_out :
  typed_stmt ar ret e g s e_out (Some g_out) ->
  guard_flow ar ret e g gs s = Some (Some gs_out) ->
  weak_guards_fit g gs = true ->
  guards_no_pending gs = true ->
  weak_guards_fit g_out gs_out = true.
Proof.
  intros TS. remember (Some g_out) as o eqn:Ho. revert g_out gs gs_out Ho.
  induction TS; intros g_out gs gs_out Ho GF WFIT NP; try discriminate;
    cbn [guard_flow] in GF; try (inversion Ho; subst).
  - destruct (guards_fit g_out gs) eqn:HF; [| discriminate].
    inversion GF; subst; exact WFIT.
  - rewrite H in GF. destruct (guard_op o gs) as [gs' |] eqn:Hop; [| discriminate].
    destruct (guards_fit g_out gs') eqn:HF; [| discriminate].
    inversion GF; subst. apply guards_fit_implies_weak; exact HF.
  - pose proof (proj2 (check_stmt_spec _ _ _ _ _ _ _) TS1) as Hcs1.
    rewrite Hcs1 in GF.
    destruct (guard_flow allow_ret ret e g gs s1) as [[gs1 |] |] eqn:GF1; try discriminate.
    apply (IHTS2 g_out gs1 gs_out eq_refl GF).
    + exact (IHTS1 g1 gs gs1 eq_refl GF1 WFIT NP).
    + eapply guard_flow_preserves_no_pending; eassumption.
  - destruct gs as [| [] gsr]; try discriminate.
    cbn [weak_guards_fit guards_no_pending] in WFIT, NP.
    exact (IHTS g_out gsr gs_out eq_refl GF WFIT NP).
  - destruct gs as [| [] gsr]; try discriminate.
    cbn [weak_guards_fit guards_no_pending] in WFIT, NP.
    exact (IHTS g_out (None :: gsr) gs_out eq_refl GF WFIT NP).
  - destruct gs as [| [] gsr]; try discriminate.
    cbn [weak_guards_fit guards_no_pending] in WFIT, NP.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + destruct (join_ctx g1 g2) as [gj |] eqn:Hjc; [| discriminate].
      inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[GF2 _] | [gs0 [GF1 [GF2 Heq]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * inversion Heq; subst gs0.
        eapply weak_guards_fit_join_ctx; [| | exact Hjc].
        -- exact (IHTS1 g1 (None :: gsr) gs_out eq_refl GF1 WFIT NP).
        -- exact (IHTS2 g2 gsr gs_out eq_refl GF2 WFIT NP).
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[_ GF1] | [gs0 [_ [GF2 _]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 (None :: gsr) gs_out eq_refl GF1 WFIT NP).
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS2 _ GF2); discriminate.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[_ GF2] | [[GF2 _] | [gs0 [GF1 _]]]].
      * exact (IHTS2 g2 gsr gs_out eq_refl GF2 WFIT NP).
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS1 _ GF1); discriminate.
  - destruct gs as [| [] gsr]; try discriminate.
    cbn [weak_guards_fit guards_no_pending] in WFIT, NP.
    assert (W1 : weak_guards_fit (map (resolve_ty step true) rest) gsr = true)
      by (apply weak_guards_fit_resolve; auto).
    assert (W2 : weak_guards_fit (map (resolve_ty step false) rest) gsr = true)
      by (apply weak_guards_fit_resolve; auto).
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + destruct (join_ctx g1 g2) as [gj |] eqn:Hjc; [| discriminate].
      inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[GF2 _] | [gs0 [GF1 [GF2 Heq]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * inversion Heq; subst gs0.
        eapply weak_guards_fit_join_ctx; [| | exact Hjc].
        -- exact (IHTS1 g1 gsr gs_out eq_refl GF1 W1 NP).
        -- exact (IHTS2 g2 gsr gs_out eq_refl GF2 W2 NP).
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[_ GF1] | [gs0 [_ [GF2 _]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 gsr gs_out eq_refl GF1 W1 NP).
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS2 _ GF2); discriminate.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[_ GF2] | [[GF2 _] | [gs0 [GF1 _]]]].
      * exact (IHTS2 g2 gsr gs_out eq_refl GF2 W2 NP).
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS1 _ GF1); discriminate.
  - destruct gs as [| v gsr]; try discriminate.
    assert (W1 : weak_guards_fit (elem :: TVec elem false :: rest) (None :: v :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      (destruct v as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]). }
    assert (W2 : weak_guards_fit (TVec elem true :: rest) (v :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      (destruct v as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]). }
    assert (NP1 : guards_no_pending (None :: v :: gsr) = true) by (cbn; exact NP).
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + destruct (join_ctx g1 g2) as [gj |] eqn:Hjc; [| discriminate].
      inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[GF2 _] | [gs0 [GF1 [GF2 Heq]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * inversion Heq; subst gs0.
        eapply weak_guards_fit_join_ctx; [| | exact Hjc].
        -- exact (IHTS1 g1 (None :: v :: gsr) gs_out eq_refl GF1 W1 NP1).
        -- exact (IHTS2 g2 (v :: gsr) gs_out eq_refl GF2 W2 NP).
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[_ GF1] | [gs0 [_ [GF2 _]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 (None :: v :: gsr) gs_out eq_refl GF1 W1 NP1).
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS2 _ GF2); discriminate.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[_ GF2] | [[GF2 _] | [gs0 [GF1 _]]]].
      * exact (IHTS2 g2 (v :: gsr) gs_out eq_refl GF2 W2 NP).
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS1 _ GF1); discriminate.
  - destruct gs as [| v gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: TVec elem false :: rest) (None :: v :: gsr) body)
      as [[gs1 |] |]; try discriminate;
      [destruct (guards_eqb gs1 (v :: gsr)); [| discriminate] |];
      inversion GF; subst;
      cbn [weak_guards_fit] in WFIT |- *;
      (destruct v as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]).
  - destruct gs as [| [] [| rg gsr]]; try discriminate.
    cbn [weak_guards_fit guards_no_pending] in WFIT, NP.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + destruct (join_ctx g1 g2) as [gj |] eqn:Hjc; [| discriminate].
      inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[GF2 _] | [gs0 [GF1 [GF2 Heq]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * inversion Heq; subst gs0.
        eapply weak_guards_fit_join_ctx; [| | exact Hjc].
        -- exact (IHTS1 g1 (None :: rg :: gsr) gs_out eq_refl GF1 WFIT NP).
        -- exact (IHTS2 g2 (None :: rg :: gsr) gs_out eq_refl GF2 WFIT NP).
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[_ GF1] | [gs0 [_ [GF2 _]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 (None :: rg :: gsr) gs_out eq_refl GF1 WFIT NP).
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS2 _ GF2); discriminate.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[_ GF2] | [[GF2 _] | [gs0 [GF1 _]]]].
      * exact (IHTS2 g2 (None :: rg :: gsr) gs_out eq_refl GF2 WFIT NP).
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS1 _ GF1); discriminate.
  - destruct gs as [| a gsr]; try discriminate.
    destruct (guard_flow false ret e (TRegionCap reg :: TArena reg true :: rest)
                (None :: option_map (fun _ => TArena reg true) a :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    destruct gs_b as [| [] [| lk gsr']]; try discriminate.
    destruct (guards_eqb [lk] [option_map (fun _ => TArena reg true) a]) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; inversion Heq; subst lk.
    inversion GF; subst gs_out.
    assert (W_in : weak_guards_fit (TRegionCap reg :: TArena reg true :: rest)
                     (None :: option_map (fun _ => TArena reg true) a :: gsr) = true).
    { destruct a as [req |]; cbn in WFIT |- *; auto.
      apply andb_true_iff in WFIT as [_ Hr].
      apply andb_true_iff; split; [apply fits_ty_refl | exact Hr]. }
    assert (NP_in : guards_no_pending (None :: option_map (fun _ => TArena reg true) a :: gsr) = true).
    { cbn [guards_no_pending guard_entry_no_pending] in NP |- *.
      apply andb_true_iff in NP as [_ NPr].
      destruct a; cbn; exact NPr. }
    specialize (IHTS _ _ _ eq_refl GFb W_in NP_in).
    destruct a as [req |]; cbn in WFIT, IHTS |- *.
    + apply andb_true_iff in WFIT as [Ha _].
      apply andb_true_iff in IHTS as [_ Hr'].
      apply andb_true_iff; split; [exact Ha | exact Hr'].
    + exact IHTS.
  - destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret (inc_frame e)
                (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest)
                (None :: Some (TBorrowed (st_frame e) a) :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    destruct gs_b as [| br gsr']; try discriminate.
    destruct (guards_eqb [br] [Some (TBorrowed (st_frame e) a)]) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; inversion Heq; subst br.
    inversion GF; subst gs_out.
    assert (W_in : weak_guards_fit (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest)
                     (None :: Some (TBorrowed (st_frame e) a) :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      apply andb_true_iff; split; [try apply fits_ty_refl; apply weak_fits_ty_refl |].
      destruct orig; [apply andb_true_iff in WFIT as [_ Hr]; exact Hr | exact WFIT]. }
    assert (NP_in : guards_no_pending (None :: Some (TBorrowed (st_frame e) a) :: gsr) = true).
    { cbn in NP |- *.
      apply andb_true_iff in NP as [_ NPr].
      rewrite (borrowable_no_pending _ H); exact NPr. }
    specialize (IHTS _ _ _ eq_refl GFb W_in NP_in).
    cbn [weak_guards_fit] in IHTS. apply andb_true_iff in IHTS as [_ Hr'].
    destruct orig as [req |]; cbn in WFIT |- *; [| exact Hr'].
    apply andb_true_iff in WFIT as [Ha _].
    apply andb_true_iff; split; [exact Ha | exact Hr'].
  - destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: rest) (Some elem :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate.
    destruct gs_b as [| el gsr']; try discriminate.
    destruct (guards_eqb [el] [Some elem]) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; inversion Heq; subst el.
    inversion GF; subst gs_out.
    assert (W_in : weak_guards_fit (elem :: rest) (Some elem :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      apply andb_true_iff; split; [try apply fits_ty_refl; apply weak_fits_ty_refl |].
      destruct orig; [apply andb_true_iff in WFIT as [_ Hr]; exact Hr | exact WFIT]. }
    assert (NP_in : guards_no_pending (Some elem :: gsr) = true).
    { cbn in NP |- *.
      apply andb_true_iff in NP as [_ NPr].
      rewrite H; exact NPr. }
    specialize (IHTS _ _ _ eq_refl GFb W_in NP_in).
    cbn [weak_guards_fit] in IHTS. apply andb_true_iff in IHTS as [_ Hr'].
    destruct orig as [req |]; cbn in WFIT |- *; [| exact Hr'].
    apply andb_true_iff in WFIT as [Ha _].
    apply andb_true_iff; split; [exact Ha | exact Hr'].
  - destruct gs as [| v gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: TVec elem false :: rest) (None :: v :: gsr) body)
      as [[gs1 |] |]; try discriminate;
      [destruct (guards_eqb gs1 (v :: gsr)); [| discriminate] |];
      inversion GF; subst;
      cbn [weak_guards_fit] in WFIT |- *;
      (destruct v as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]).
  - destruct gs as [| [] gsr]; try discriminate.
    cbn [weak_guards_fit guards_no_pending] in WFIT, NP.
    destruct o1 as [g1 |], o2 as [g2 |]; cbn in H; try discriminate.
    + destruct (join_ctx g1 g2) as [gj |] eqn:Hjc; [| discriminate].
      inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[GF2 _] | [gs0 [GF1 [GF2 Heq]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * inversion Heq; subst gs0.
        eapply weak_guards_fit_join_ctx; [| | exact Hjc].
        -- exact (IHTS1 g1 (None :: gsr) gs_out eq_refl GF1 WFIT NP).
        -- exact (IHTS2 g2 (None :: gsr) gs_out eq_refl GF2 WFIT NP).
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[GF1 _] | [[_ GF1] | [gs0 [_ [GF2 _]]]]].
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS1 _ GF1) as [? ?]; discriminate.
      * exact (IHTS1 g1 (None :: gsr) gs_out eq_refl GF1 WFIT NP).
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS2 _ GF2); discriminate.
    + inversion H; subst g_out.
      apply join_guards_cases in GF as [[_ GF2] | [[GF2 _] | [gs0 [GF1 _]]]].
      * exact (IHTS2 g2 (None :: gsr) gs_out eq_refl GF2 WFIT NP).
      * destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS2 _ GF2) as [? ?]; discriminate.
      * pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS1 _ GF1); discriminate.
Qed.

Lemma guards_val_ok_ext ga1 ga2 r1 r2 h e vs gs :
  guards_wf e gs = true ->
  val_agree e r1 r2 ->
  (forall g ts, nth_error ga1 g = Some ts -> nth_error ga2 g = Some ts) ->
  guards_val_ok ga1 r1 h vs gs ->
  guards_val_ok ga2 r2 h vs gs.
Proof.
  revert gs. induction vs as [| v vr IH]; intros [| og gsr] Hwf AG Hga Hgv; cbn in *; auto.
  destruct og as [req |]; cbn in *.
  - apply andb_true_iff in Hwf as [Hw Hwr].
    destruct Hgv as [Hv Hr].
    split; [eapply val_has_type_ext; eassumption | eapply IH; eassumption].
  - eapply IH; eassumption.
Qed.

Lemma guards_val_ok_grow ga1 ga2 rho h1 h2 vs gs :
  heap_grows ga1 ga2 h1 h2 ->
  guards_val_ok ga1 rho h1 vs gs ->
  guards_val_ok ga2 rho h2 vs gs.
Proof.
  revert gs. induction vs as [| v vr IH]; intros [| og gsr] HG Hgv; cbn in *; auto.
  destruct og as [req |]; cbn in *.
  - destruct Hgv as [Hv Hr].
    split; [eapply val_has_type_grow; eassumption | eapply IH; eassumption].
  - eapply IH; eassumption.
Qed.

Lemma guards_val_ok_kill_arena ga rho h gid_dead extra_ar extra_ga vs gs :
  stack_arena vs gid_dead = 0 ->
  stack_cap vs gid_dead = 0 ->
  guards_val_ok ga rho h vs gs ->
  guards_val_ok (ga ++ extra_ga) rho
    (Heap (next_pkt h) (retired_pkts h)
          (update_nth gid_dead None (arenas h) ++ extra_ar)
          (gid_dead :: retired_arenas h)
          (rings h) (retired_rings h) (frames h) (outcomes h))
    vs gs.
Proof.
  revert gs. induction vs as [| v vr IH]; intros [| og gsr] ZA ZC Hgv; cbn in *; auto.
  assert (ZAv : val_arena v gid_dead = 0 /\ stack_arena vr gid_dead = 0) by lia.
  assert (ZCv : val_cap v gid_dead = 0 /\ stack_cap vr gid_dead = 0) by lia.
  destruct ZAv as [ZAv ZAr], ZCv as [ZCv ZCr].
  destruct og as [req |]; cbn in *.
  - destruct Hgv as [Hv Hr].
    split; [eapply val_has_type_kill_arena; eassumption | eapply IH; eassumption].
  - eapply IH; eassumption.
Qed.

Lemma guards_val_ok_kill_ring ga rho h rid_dead vs gs :
  stack_ring_own vs rid_dead = 0 ->
  stack_ring_out vs rid_dead = 0 ->
  guards_val_ok ga rho h vs gs ->
  guards_val_ok ga rho
    (Heap (next_pkt h) (retired_pkts h)
          (arenas h) (retired_arenas h)
          (update_nth rid_dead (RingEntry false 0) (rings h))
          (rid_dead :: retired_rings h) (frames h) (outcomes h))
    vs gs.
Proof.
  revert gs. induction vs as [| v vr IH]; intros [| og gsr] ZN ZO Hgv; cbn in *; auto.
  assert (ZNv : val_ring_own v rid_dead = 0 /\ stack_ring_own vr rid_dead = 0) by lia.
  assert (ZOv : val_ring_out v rid_dead = 0 /\ stack_ring_out vr rid_dead = 0) by lia.
  destruct ZNv as [ZNv ZNr], ZOv as [ZOv ZOr].
  destruct og as [req |]; cbn in *.
  - destruct Hgv as [Hv Hr].
    split; [eapply val_has_type_kill_ring; eassumption | eapply IH; eassumption].
  - eapply IH; eassumption.
Qed.

Lemma guards_val_ok_kill_frame ga rho h fid_s fid_d vs gs :
  (forall f, f < fid_s -> v_frame rho f <> fid_d) ->
  forallb (fun og => match og with None => true | Some req => frame_lt fid_s req end) gs = true ->
  guards_val_ok ga rho h vs gs ->
  guards_val_ok ga rho
    (Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
          (rings h) (retired_rings h) (update_nth fid_d None (frames h)) (outcomes h))
    vs gs.
Proof.
  revert gs. induction vs as [| v vr IH]; intros [| og gsr] Hneq Hfl Hgv; cbn in *; auto.
  destruct og as [req |]; cbn in *.
  - apply andb_true_iff in Hfl as [Hf Hfr].
    destruct Hgv as [Hv Hr].
    split; [eapply val_has_type_kill_frame; eassumption | eapply IH; eassumption].
  - eapply IH; eassumption.
Qed.

Lemma val_has_type_vec_tail ga rho h x xs req :
  val_has_type ga rho h (VVec (x :: xs)) req ->
  val_has_type ga rho h (VVec xs) req.
Proof.
  intros H. destruct req; cbn in H |- *;
    repeat match type of H with
           | exists _, _ => destruct H as [? H]
           | _ /\ _ => destruct H as [? H]
           | _ \/ _ => destruct H as [H | H]
           end; try discriminate; try contradiction.
  match goal with | E : VVec _ = VVec _ |- _ => inversion E; subst end.
  destruct known_empty; [exfalso; match goal with | Hke : true = true -> _ |- _ => pose proof (Hke eq_refl); discriminate end |].
  match goal with | F : Forall _ (_ :: _) |- _ => inversion F; subst end.
  exists xs; repeat split; [intro; discriminate | assumption].
Qed.

(** Statement-level guard typing predicate: [SSkip] directly forwards [gs]
    (carrying semantic [guards_val_ok] and [weak_guards_fit] even after dead
    branch joins), while all non-[SSkip] statements require [guard_flow]. *)
Definition guard_stmt_ok (ar : bool) (ret : cty) (e : st_env)
                         (g : list cty) (gs : storage_guards)
                         (s : stmt) (og : option storage_guards) : Prop :=
  (s = SSkip /\ og = Some gs) \/ guard_flow ar ret e g gs s = Some og.

(** Guard-enriched continuation typing [guarded_k], embedding [guard_flow]
    into Core-Cap's [typed_k] multi-step continuation induction. *)
Inductive guarded_k (ret : cty) (ga : g_store) (rho : valuation) (h : mheap)
  : st_env -> bool -> st_env -> option (list cty) -> option storage_guards -> list kframe -> Prop :=
| GK_Nil e_now e_in g' gs' :
    valid_return e_in ret g' = true ->
    guarded_k ret ga rho h e_now true e_in (Some g') (Some gs') []
| GK_NilNone e_now e_in :
    guarded_k ret ga rho h e_now true e_in None None []
| GK_None e_now ar e1 e2 o og k :
    guarded_k ret ga rho h e_now ar e2 o og k ->
    guarded_k ret ga rho h e_now ar e1 None None k
| GK_Sub e_now ar e1 e2 g1 g2 gs k :
    env_le e1 e2 ->
    st_frame e1 = st_frame e2 ->
    (forall ga' rho' h' vs,
       ctx_matches ga' rho' h' vs g1 -> ctx_matches ga' rho' h' vs g2) ->
    (weak_guards_fit g1 gs = true -> weak_guards_fit g2 gs = true) ->
    guarded_k ret ga rho h e_now ar e2 (Some g2) (Some gs) k ->
    guarded_k ret ga rho h e_now ar e1 (Some g1) (Some gs) k
| GK_Seq e_now ar e1 g1 gs1 s2 e2 o2 og2 k :
    forallb (wf_ty e1) g1 = true ->
    typed_stmt ar ret e1 g1 s2 e2 o2 ->
    guard_flow ar ret e1 g1 gs1 s2 = Some og2 ->
    guarded_k ret ga rho h e_now ar e2 o2 og2 k ->
    guarded_k ret ga rho h e_now ar e1 (Some g1) (Some gs1) (KSeq s2 :: k)
| GK_Unique e_now ar_outer e_out reg gid rest' a gsr k :
    reg < st_reg e_now ->
    v_reg rho reg = gid ->
    forallb (wf_ty e_out) (TArena reg false :: rest') = true ->
    (forall req, a = Some req -> wf_ty e_out req = true /\ any_pending req = false /\ fits_ty (TArena reg false) req = true) ->
    guarded_k ret ga rho h e_now ar_outer e_out
      (Some (TArena reg false :: rest')) (Some (a :: gsr)) k ->
    guarded_k ret ga rho h e_now false e_out
      (Some (TRegionCap reg :: TArena reg true :: rest'))
      (Some (None :: option_map (fun _ => TArena reg true) a :: gsr))
      (KEndUnique gid :: k)
| GK_Borrow e_now ar_outer e_body fid_s fid_d a rest' orig gsr k :
    S fid_s <= st_frame e_now ->
    v_frame rho fid_s = fid_d ->
    (forall f, f < fid_s -> v_frame rho f < fid_d) ->
    frame_lt fid_s a = true ->
    forallb (frame_lt fid_s) rest' = true ->
    forallb (wf_ty (with_frame fid_s e_body)) (a :: rest') = true ->
    (forall req, orig = Some req ->
       wf_ty (with_frame fid_s e_body) req = true /\
       any_pending req = false /\
       frame_lt fid_s req = true /\
       fits_ty a req = true) ->
    forallb (fun og => match og with None => true | Some req => frame_lt fid_s req end) gsr = true ->
    guarded_k ret ga rho h (with_frame fid_s e_now) ar_outer
      (with_frame fid_s e_body) (Some (a :: rest')) (Some (orig :: gsr)) k ->
    guarded_k ret ga rho h e_now false e_body
      (Some (TBorrowed fid_s a :: rest'))
      (Some (Some (TBorrowed fid_s a) :: gsr))
      (KEndBorrow fid_d :: k)
| GK_ElemMut e_now ar_outer e_out elem ke rest' orig gsr before after k :
    (ke = true -> False) ->
    wf_ty e_now elem = true ->
    forallb (wf_ty e_out) (TVec elem ke :: rest') = true ->
    (forall req, orig = Some req ->
       wf_ty e_out req = true /\
       any_pending req = false /\
       fits_ty (TVec elem false) req = true) ->
    Forall (fun w => val_has_type ga rho h w elem) before ->
    Forall (fun w => val_has_type ga rho h w elem) after ->
    guarded_k ret ga rho h e_now ar_outer e_out
      (Some (TVec elem ke :: rest')) (Some (orig :: gsr)) k ->
    guarded_k ret ga rho h e_now false e_out
      (Some (elem :: rest')) (Some (Some elem :: gsr))
      (KEndElemMut before after :: k)
| GK_WhilePop e_now ar_outer e elem ke' rest v gsr body k :
    any_pending elem = false ->
    forallb (wf_ty e) (TVec elem false :: rest) = true ->
    typed_stmt false ret e (elem :: TVec elem false :: rest) body
               e (Some (TVec elem ke' :: rest)) ->
    (guard_flow false ret e (elem :: TVec elem false :: rest) (None :: v :: gsr) body = Some None \/
     guard_flow false ret e (elem :: TVec elem false :: rest) (None :: v :: gsr) body = Some (Some (v :: gsr))) ->
    guarded_k ret ga rho h e_now ar_outer e (Some (TVec elem true :: rest)) (Some (v :: gsr)) k ->
    guarded_k ret ga rho h e_now false e (Some (TVec elem ke' :: rest)) (Some (v :: gsr))
      (KWhilePop body :: k)
| GK_Aborted e_now e_in k :
    guarded_k ret ga rho h e_now false e_in None None k.

Lemma guarded_k_allow_ret ret ga rho h e_now ar e_in out og k :
  guarded_k ret ga rho h e_now ar e_in out og k ->
  ar = true -> forallb is_kseq k = true.
Proof. induction 1; intros AR; try discriminate; cbn; auto. Qed.

Lemma guarded_k_mono_now ret ga rho h e1 ar e_in out og k :
  guarded_k ret ga rho h e1 ar e_in out og k ->
  forall e2, env_le e1 e2 -> guarded_k ret ga rho h e2 ar e_in out og k.
Proof.
  induction 1; intros en2 LE.
  - now constructor.
  - now constructor.
  - eapply GK_None; eauto.
  - eapply GK_Sub; eauto.
  - eapply GK_Seq; eauto.
  - eapply GK_Unique; eauto. unfold env_le in LE; lia.
  - eapply GK_Borrow; eauto.
    + unfold env_le in LE; lia.
    + apply IHguarded_k. exact (with_frame_mono _ _ _ LE).
  - eapply GK_ElemMut; eauto. eapply wf_ty_mono; eassumption.
  - eapply GK_WhilePop; eauto.
  - constructor.
Qed.

Lemma guarded_k_ext ret ga1 ga2 r1 r2 h e_now ar e_in out og k :
  guarded_k ret ga1 r1 h e_now ar e_in out og k ->
  val_agree e_now r1 r2 ->
  (forall g ts, nth_error ga1 g = Some ts -> nth_error ga2 g = Some ts) ->
  guarded_k ret ga2 r2 h e_now ar e_in out og k.
Proof.
  induction 1; intros AG Hga.
  - now constructor.
  - now constructor.
  - eapply GK_None; eauto.
  - eapply GK_Sub; eauto.
  - eapply GK_Seq; eauto.
  - eapply GK_Unique; eauto.
    destruct AG as (AR & _). rewrite <- (AR reg H); exact H0.
  - eapply GK_Borrow; eauto.
    + destruct AG as (_ & _ & AF & _). rewrite <- (AF fid_s ltac:(lia)); exact H0.
    + intros f LF. destruct AG as (_ & _ & AF & _).
      rewrite <- (AF f ltac:(lia)); exact (H1 f LF).
    + apply IHguarded_k; [|exact Hga].
      destruct AG as (AR & ARN & AF & AS); unfold val_agree, with_frame; cbn.
      repeat split; auto; intros f LF; apply AF; lia.
  - eapply GK_ElemMut; eauto.
    + eapply Forall_impl; [|exact H3]; intros w Hw; eapply val_has_type_ext; eauto.
    + eapply Forall_impl; [|exact H4]; intros w Hw; eapply val_has_type_ext; eauto.
  - eapply GK_WhilePop; eauto.
  - constructor.
Qed.

Lemma guarded_k_grow ret ga1 ga2 rho h1 h2 e_now ar e_in out og k :
  heap_grows ga1 ga2 h1 h2 ->
  guarded_k ret ga1 rho h1 e_now ar e_in out og k ->
  guarded_k ret ga2 rho h2 e_now ar e_in out og k.
Proof.
  intros HG. induction 1.
  - now constructor.
  - now constructor.
  - eapply GK_None; eauto.
  - eapply GK_Sub; eauto.
  - eapply GK_Seq; eauto.
  - eapply GK_Unique; eauto.
  - eapply GK_Borrow; eauto.
  - eapply GK_ElemMut; eauto.
    + eapply Forall_impl; [|exact H3]; intros w Hw; eapply val_has_type_grow; eauto.
    + eapply Forall_impl; [|exact H4]; intros w Hw; eapply val_has_type_grow; eauto.
  - eapply GK_WhilePop; eauto.
  - constructor.
Qed.

Lemma guarded_k_kill_arena ret ga rho h gid_dead extra_ar extra_ga e_now ar e_in out og k :
  k_arena k gid_dead = 0 ->
  k_cap k gid_dead = 0 ->
  guarded_k ret ga rho h e_now ar e_in out og k ->
  guarded_k ret (ga ++ extra_ga) rho
    (Heap (next_pkt h) (retired_pkts h)
          (update_nth gid_dead None (arenas h) ++ extra_ar)
          (gid_dead :: retired_arenas h)
          (rings h) (retired_rings h) (frames h) (outcomes h))
    e_now ar e_in out og k.
Proof.
  intros ZA ZC HK. induction HK; cbn [k_arena k_cap] in ZA, ZC.
  - now constructor.
  - now constructor.
  - eapply GK_None; eauto.
  - eapply GK_Sub; eauto.
  - eapply GK_Seq; eauto.
  - eapply GK_Unique; eauto.
  - eapply GK_Borrow; eauto.
  - eapply GK_ElemMut; eauto.
    + eapply Forall_kill_arena; [lia | lia | exact H3].
    + eapply Forall_kill_arena; [lia | lia | exact H4].
    + apply IHHK; lia.
  - eapply GK_WhilePop; eauto.
  - constructor.
Qed.

Lemma guarded_k_kill_ring ret ga rho h rid_dead e_now ar e_in out og k :
  k_ring_own k rid_dead = 0 ->
  k_ring_out k rid_dead = 0 ->
  guarded_k ret ga rho h e_now ar e_in out og k ->
  guarded_k ret ga rho
    (Heap (next_pkt h) (retired_pkts h)
          (arenas h) (retired_arenas h)
          (update_nth rid_dead (RingEntry false 0) (rings h))
          (rid_dead :: retired_rings h) (frames h) (outcomes h))
    e_now ar e_in out og k.
Proof.
  intros ZN ZO HK. induction HK; cbn [k_ring_own k_ring_out] in ZN, ZO.
  - now constructor.
  - now constructor.
  - eapply GK_None; eauto.
  - eapply GK_Sub; eauto.
  - eapply GK_Seq; eauto.
  - eapply GK_Unique; eauto.
  - eapply GK_Borrow; eauto.
  - eapply GK_ElemMut; eauto.
    + eapply Forall_kill_ring; [lia | lia | exact H3].
    + eapply Forall_kill_ring; [lia | lia | exact H4].
    + apply IHHK; lia.
  - eapply GK_WhilePop; eauto.
  - constructor.
Qed.

Lemma guarded_k_kill_frame ret ga rho h fid_s fid_d e_now ar e_in out og k :
  guarded_k ret ga rho h (with_frame fid_s e_now) ar e_in out og k ->
  (forall f, f < fid_s -> v_frame rho f <> fid_d) ->
  guarded_k ret ga rho
    (Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
          (rings h) (retired_rings h) (update_nth fid_d None (frames h)) (outcomes h))
    (with_frame fid_s e_now) ar e_in out og k.
Proof.
  remember (with_frame fid_s e_now) as ew eqn:Hew.
  intros HK. revert fid_s e_now Hew.
  induction HK; intros fid_s' e_now' Hew Hneq; subst.
  - now constructor.
  - now constructor.
  - eapply GK_None; eauto.
  - eapply GK_Sub; eauto.
  - eapply GK_Seq; eauto.
  - eapply GK_Unique; eauto.
  - eapply GK_Borrow; eauto.
    assert (LFS : fid_s < fid_s') by (unfold with_frame in H; cbn in H; lia).
    assert (EQW : with_frame fid_s (with_frame fid_s' e_now') = with_frame fid_s e_now')
      by (unfold with_frame; reflexivity).
    rewrite EQW in *.
    apply IHHK with (fid_s := fid_s) (e_now := e_now'); [reflexivity|].
    intros f LF; apply Hneq; lia.
  - eapply GK_ElemMut; eauto.
    + eapply Forall_impl; [|exact H3]; intros w Hw.
      eapply val_has_type_kill_frame; [| exact Hneq | exact Hw].
      apply wf_ty_frame_lt in H0; exact H0.
    + eapply Forall_impl; [|exact H4]; intros w Hw.
      eapply val_has_type_kill_frame; [| exact Hneq | exact Hw].
      apply wf_ty_frame_lt in H0; exact H0.
  - eapply GK_WhilePop; eauto.
  - constructor.
Qed.

Lemma guarded_k_join_left ret ga rho h e_now ar e1 e2 o1 o2 o og1 og2 og k :
  st_frame e1 = st_frame e2 ->
  join_out o1 o2 = Some o ->
  join_guards (Some og1) (Some og2) = Some og ->
  (o1 = None -> og1 = None) ->
  (o2 = None -> og2 = None) ->
  (forall g1, o1 = Some g1 -> exists gs1, og1 = Some gs1) ->
  (forall g2, o2 = Some g2 -> exists gs2, og2 = Some gs2) ->
  (forall g2 gs2, o2 = Some g2 -> og2 = Some gs2 -> weak_guards_fit g2 gs2 = true) ->
  guarded_k ret ga rho h e_now ar (max_env e1 e2) o og k ->
  guarded_k ret ga rho h e_now ar e1 o1 og1 k.
Proof.
  intros FE HJ HG HN1 HN2 HS1 HS2 HW2 HK.
  assert (LE : env_le e1 (max_env e1 e2)) by (unfold env_le, max_env; cbn; lia).
  assert (FM : st_frame e1 = st_frame (max_env e1 e2)) by (unfold max_env; cbn; lia).
  destruct o1 as [g1 |], o2 as [g2 |]; cbn in HJ; try discriminate.
  - destruct (HS1 g1 eq_refl) as [gs1 ->], (HS2 g2 eq_refl) as [gs2 ->].
    cbn in HG. destruct (guards_eqb gs1 gs2) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; subst gs2. inversion HG; subst og.
    destruct (join_ctx g1 g2) as [gj |] eqn:Hjc; [| discriminate].
    inversion HJ; subst o.
    eapply GK_Sub; [exact LE | exact FM | | | exact HK].
    + intros ga' rho' h' vs M; eapply join_ctx_left; eassumption.
    + intro WF1. eapply weak_guards_fit_join_ctx; [exact WF1 | exact (HW2 g2 gs1 eq_refl eq_refl) | exact Hjc].
  - inversion HJ; subst o.
    specialize (HN2 eq_refl); subst og2.
    destruct (HS1 g1 eq_refl) as [gs1 ->]. cbn in HG; inversion HG; subst og.
    eapply GK_Sub with (g2 := g1); [exact LE | exact FM | intros; assumption | intros; assumption | exact HK].
  - specialize (HN1 eq_refl); subst og1. eapply GK_None; exact HK.
  - specialize (HN1 eq_refl); subst og1. eapply GK_None; exact HK.
Qed.

Lemma guarded_k_join_right ret ga rho h e_now ar e1 e2 o1 o2 o og1 og2 og k :
  st_frame e1 = st_frame e2 ->
  join_out o1 o2 = Some o ->
  join_guards (Some og1) (Some og2) = Some og ->
  (o1 = None -> og1 = None) ->
  (o2 = None -> og2 = None) ->
  (forall g1, o1 = Some g1 -> exists gs1, og1 = Some gs1) ->
  (forall g2, o2 = Some g2 -> exists gs2, og2 = Some gs2) ->
  (forall g1 gs1, o1 = Some g1 -> og1 = Some gs1 -> weak_guards_fit g1 gs1 = true) ->
  guarded_k ret ga rho h e_now ar (max_env e1 e2) o og k ->
  guarded_k ret ga rho h e_now ar e2 o2 og2 k.
Proof.
  intros FE HJ HG HN1 HN2 HS1 HS2 HW1 HK.
  assert (LE : env_le e2 (max_env e1 e2)) by (unfold env_le, max_env; cbn; lia).
  assert (FM : st_frame e2 = st_frame (max_env e1 e2)) by (unfold max_env; cbn; lia).
  destruct o1 as [g1 |], o2 as [g2 |]; cbn in HJ; try discriminate.
  - destruct (HS1 g1 eq_refl) as [gs1 ->], (HS2 g2 eq_refl) as [gs2 ->].
    cbn in HG. destruct (guards_eqb gs1 gs2) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; subst gs2. inversion HG; subst og.
    destruct (join_ctx g1 g2) as [gj |] eqn:Hjc; [| discriminate].
    inversion HJ; subst o.
    eapply GK_Sub; [exact LE | exact FM | | | exact HK].
    + intros ga' rho' h' vs M; eapply join_ctx_right; eassumption.
    + intro WF2. eapply weak_guards_fit_join_ctx; [exact (HW1 g1 gs1 eq_refl eq_refl) | exact WF2 | exact Hjc].
  - specialize (HN2 eq_refl); subst og2. eapply GK_None; exact HK.
  - inversion HJ; subst o.
    specialize (HN1 eq_refl); subst og1.
    destruct (HS2 g2 eq_refl) as [gs2 ->]. cbn in HG; inversion HG; subst og.
    eapply GK_Sub with (g2 := g2); [exact LE | exact FM | intros; assumption | intros; assumption | exact HK].
  - specialize (HN2 eq_refl); subst og2. eapply GK_None; exact HK.
Qed.

(** Guard-enriched runtime machine state invariant: pairs [typed_stmt],
    [guard_stmt_ok], [guards_wf], [guards_no_pending], [weak_guards_fit],
    [ctx_matches], [guards_val_ok], [guarded_k], and [heap_wf]. *)
Definition guarded_mstate (ret : cty) (st : mstate) : Prop :=
  match st with
  | MRunning s k vs h =>
      exists ga rho ar e g gs e_out out og,
        forallb (wf_ty e) g = true /\
        guards_wf e gs = true /\
        guards_no_pending gs = true /\
        weak_guards_fit g gs = true /\
        typed_stmt ar ret e g s e_out out /\
        guard_stmt_ok ar ret e g gs s og /\
        ctx_matches ga rho h vs g /\
        guards_val_ok ga rho h vs gs /\
        guarded_k ret ga rho h e ar e_out out og k /\
        heap_wf ga rho e vs k h
  | MReturned v h =>
      exists ga rho,
        val_has_type ga rho h v ret /\
        pkts_balanced [v] [] h /\
        arenas_balanced [v] [] h /\
        rings_balanced [v] [] h
  | MTrapped => True
  | MFault => False
  end.

Lemma step_skip_guarded ret ga rho h e_start ar e_cur g_cur gs_cur k vs :
  guarded_k ret ga rho h e_start ar e_cur (Some g_cur) (Some gs_cur) k ->
  env_le e_start e_cur ->
  st_frame e_start = st_frame e_cur ->
  guards_wf e_cur gs_cur = true ->
  guards_no_pending gs_cur = true ->
  weak_guards_fit g_cur gs_cur = true ->
  ctx_matches ga rho h vs g_cur ->
  guards_val_ok ga rho h vs gs_cur ->
  heap_wf ga rho e_start vs k h ->
  guarded_mstate ret (step_skip k vs h).
Proof.
  intros HK.
  remember (Some g_cur) as oc eqn:Hoc.
  remember (Some gs_cur) as ogc eqn:Hogc.
  revert g_cur gs_cur Hoc Hogc vs.
  induction HK; intros g_cur gs_cur Hoc Hogc vs LE FE GWF GNP WFIT M GV HWF;
    try discriminate; inversion Hoc; inversion Hogc; subst.
  - (* GK_Nil *)
    unfold valid_return in H. destruct g_cur as [| a rest]; [discriminate|].
    apply andb_true_iff in H as [H1 DR].
    apply andb_true_iff in H1 as [H2 FT].
    inversion M as [| v ? rest_vs ? HV MR]; subst.
    destruct (droppable_ctx_zero _ _ _ _ _ MR DR) as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    destruct HWF as [HP HA HR _ _ _ _ _].
    cbn [step_skip guarded_mstate]. exists ga, rho.
    split; [eapply fits_ty_sound; eassumption|].
    split; [intro i; specialize (HP i); cbn in HP |- *; rewrite Z1 in HP; lia|].
    split; [intro x; specialize (HA x); cbn in HA |- *; rewrite Z3 in HA; lia|].
    intro r; specialize (HR r); cbn in HR |- *; rewrite Z4 in HR; lia.
  - (* GK_Sub *)
    apply (IHHK g2 gs_cur eq_refl eq_refl vs); auto.
    + exact (env_le_trans _ _ _ LE H).
    + congruence.
    + eapply guards_wf_mono; eassumption.
  - (* GK_Seq *)
    cbn [step_skip guarded_mstate].
    exists ga, rho, ar, e1, g_cur, gs_cur, e2, o2, og2.
    split; [exact H|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
    split; [exact H0|]. split; [right; exact H1|].
    split; [exact M|]. split; [exact GV|].
    split; [eapply guarded_k_mono_now; eassumption|].
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    apply (heap_wf_mono_env _ _ e_now e1); [exact LE | exact FE | constructor; auto].
  - (* GK_Unique *)
    inversion M as [| v1 ? vs1 ? HV1 M1]; subst.
    inversion M1 as [| v2 ? rest_vs ? HV2 MR]; subst.
    destruct HV1 as (cgid & cells & -> & <- & HN).
    destruct HV2 as (agid & cells2 & -> & <- & _).
    cbn [guards_val_ok] in GV.
    assert (GVr : guards_val_ok ga rho h rest_vs gsr).
    { destruct a; cbn in GV; [destruct GV as [_ Gr]; exact Gr | exact GV]. }
    assert (HV_a : val_has_type ga rho h (VArena (v_reg rho reg) true) (TArena reg false)).
    { exists (v_reg rho reg), cells; repeat split; auto. }
    assert (GV' : guards_val_ok ga rho h (VArena (v_reg rho reg) true :: rest_vs) (a :: gsr)).
    { destruct a as [req |]; cbn; [| exact GVr].
      destruct (H2 req eq_refl) as (_ & _ & Hft).
      split; [eapply fits_ty_sound; [exact HV_a | exact Hft] | exact GVr]. }
    assert (GWF' : guards_wf e_out (a :: gsr) = true).
    { cbn [guards_wf forallb] in GWF |- *.
      destruct a as [req |]; cbn in GWF |- *; [| exact GWF].
      apply andb_true_iff in GWF as [_ Gr].
      destruct (H2 req eq_refl) as (Hw & _ & _).
      apply andb_true_iff; split; [exact Hw | exact Gr]. }
    assert (GNP' : guards_no_pending (a :: gsr) = true).
    { cbn [guards_no_pending forallb guard_entry_no_pending] in GNP |- *.
      destruct a as [req |]; cbn in GNP |- *; [| exact GNP].
      destruct (H2 req eq_refl) as (_ & Hnp & _).
      rewrite Hnp; exact GNP. }
    assert (WFIT' : weak_guards_fit (TArena reg false :: rest') (a :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      destruct a as [req |]; cbn in WFIT |- *; [| exact WFIT].
      apply andb_true_iff in WFIT as [_ Hr].
      destruct (H2 req eq_refl) as (_ & _ & Hft).
      apply andb_true_iff; split; [exact Hft | exact Hr]. }
    cbn [step_skip guarded_mstate]. rewrite !Nat.eqb_refl; cbn.
    exists ga, rho, ar_outer, e_out, (TArena reg false :: rest'), (a :: gsr), e_out,
           (Some (TArena reg false :: rest')), (Some (a :: gsr)).
    split; [exact H1|]. split; [exact GWF'|]. split; [exact GNP'|]. split; [exact WFIT'|].
    split; [constructor|]. split; [left; auto|].
    split; [constructor; [exact HV_a | exact MR]|].
    split; [exact GV'|].
    split; [eapply guarded_k_mono_now; eassumption|].
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    apply (heap_wf_mono_env _ _ e_now e_out); [exact LE | exact FE|].
    constructor; auto.
    intro x; specialize (HCAP x); cbn in HCAP |- *; lia.
  - (* GK_Borrow *)
    inversion M as [| vb ? rest_vs ? HVB MR]; subst.
    destruct HVB as (BA & bfid & orig_v & -> & <- & HFN & HORIG).
    cbn [step_skip]. rewrite Nat.eqb_refl.
    assert (Hneq : forall f, f < fid_s -> v_frame rho f <> v_frame rho fid_s).
    { intros f LF. specialize (H1 f LF). lia. }
    assert (FLT_d : v_frame rho fid_s < length (frames h))
      by (apply nth_error_Some; congruence).
    cbn [guards_val_ok] in GV. destruct GV as [_ GVr].
    cbn [guards_wf forallb] in GWF. apply andb_true_iff in GWF as [_ GWFr].
    cbn [guards_no_pending forallb guard_entry_no_pending] in GNP.
    apply andb_true_iff in GNP as [_ GNPr].
    cbn [weak_guards_fit] in WFIT. apply andb_true_iff in WFIT as [_ WFITr].
    assert (GWF' : guards_wf (with_frame fid_s e_body) (orig :: gsr) = true).
    { cbn [guards_wf forallb].
      destruct orig as [req |]; cbn; [| exact (guards_wf_restore_frame _ _ _ GWFr H6)].
      destruct (H5 req eq_refl) as (Hw & _ & _ & _).
      apply andb_true_iff; split; [exact Hw | exact (guards_wf_restore_frame _ _ _ GWFr H6)]. }
    assert (GNP' : guards_no_pending (orig :: gsr) = true).
    { cbn [guards_no_pending forallb guard_entry_no_pending].
      destruct orig as [req |]; cbn; [| exact GNPr].
      destruct (H5 req eq_refl) as (_ & Hnp & _ & _).
      rewrite Hnp; exact GNPr. }
    assert (WFIT' : weak_guards_fit (a :: rest') (orig :: gsr) = true).
    { cbn [weak_guards_fit].
      destruct orig as [req |]; cbn; [| exact WFITr].
      destruct (H5 req eq_refl) as (_ & _ & _ & Hft).
      apply andb_true_iff; split; [apply fits_ty_implies_weak; exact Hft | exact WFITr]. }
    cbn [guarded_mstate].
    exists ga, rho, ar_outer, (with_frame fid_s e_body), (a :: rest'), (orig :: gsr),
           (with_frame fid_s e_body), (Some (a :: rest')), (Some (orig :: gsr)).
    split; [exact H4|]. split; [exact GWF'|]. split; [exact GNP'|]. split; [exact WFIT'|].
    split; [constructor|]. split; [left; auto|].
    split.
    + constructor.
      * eapply val_has_type_kill_frame; eassumption.
      * eapply ctx_matches_kill_frame; eassumption.
    + split.
      * destruct orig as [req |]; cbn [guards_val_ok].
        -- destruct (H5 req eq_refl) as (_ & _ & Hfl & Hft).
           split.
           ++ eapply val_has_type_kill_frame; [exact Hfl | exact Hneq | eapply fits_ty_sound; eassumption].
           ++ eapply guards_val_ok_kill_frame; eassumption.
        -- eapply guards_val_ok_kill_frame; eassumption.
      * split.
        -- eapply guarded_k_mono_now; [| exact (with_frame_mono fid_s _ _ LE)].
           eapply guarded_k_kill_frame; [exact HK | exact Hneq].
        -- destruct HWF as [HP HAR HRN HRO HCAP HGL HGC _].
           assert (RL : st_reg e_now <= st_reg (with_frame fid_s e_body))
             by (unfold env_le, with_frame in *; cbn; lia).
           constructor; cbn; auto.
           ++ intros gid cells HAr.
              destruct (HGC _ _ HAr) as (tys & HG & HF2).
              exists tys; split; [exact HG|].
              eapply ga_cells_preserve; [exact RL | auto | | exact HF2].
              intros g ts E; exists ts; split; auto.
           ++ intros f LF. specialize (H1 f LF). rewrite length_update_nth. lia.
  - (* GK_ElemMut *)
    inversion M as [| ve ? rest_vs ? HVE MR]; subst.
    cbn [guards_val_ok] in GV. destruct GV as [_ GVr].
    cbn [guards_wf forallb] in GWF. apply andb_true_iff in GWF as [_ GWFr].
    cbn [guards_no_pending forallb guard_entry_no_pending] in GNP.
    apply andb_true_iff in GNP as [_ GNPr].
    cbn [weak_guards_fit] in WFIT. apply andb_true_iff in WFIT as [_ WFITr].
    assert (Hvec_f : val_has_type ga rho h (VVec (before ++ ve :: after)) (TVec elem false)).
    { cbn. exists (before ++ ve :: after); repeat split; [intro; discriminate|].
      apply Forall_app; split; [exact H3 | constructor; [exact HVE | exact H4]]. }
    assert (Hvec_ke : val_has_type ga rho h (VVec (before ++ ve :: after)) (TVec elem ke)).
    { destruct ke; [exfalso; exact (H eq_refl) | exact Hvec_f]. }
    assert (GWF' : guards_wf e_out (orig :: gsr) = true).
    { cbn [guards_wf forallb].
      destruct orig as [req |]; cbn; [| exact GWFr].
      destruct (H2 req eq_refl) as (Hw & _ & _).
      apply andb_true_iff; split; [exact Hw | exact GWFr]. }
    assert (GNP' : guards_no_pending (orig :: gsr) = true).
    { cbn [guards_no_pending forallb guard_entry_no_pending].
      destruct orig as [req |]; cbn; [| exact GNPr].
      destruct (H2 req eq_refl) as (_ & Hnp & _).
      rewrite Hnp; exact GNPr. }
    assert (WFIT' : weak_guards_fit (TVec elem ke :: rest') (orig :: gsr) = true).
    { cbn [weak_guards_fit].
      destruct orig as [req |]; cbn; [| exact WFITr].
      destruct (H2 req eq_refl) as (_ & _ & Hft).
      apply fits_ty_implies_weak in Hft.
      destruct req; cbn in Hft |- *; try discriminate.
      apply andb_true_iff; split; [exact Hft | exact WFITr]. }
    cbn [step_skip guarded_mstate].
    exists ga, rho, ar_outer, e_out, (TVec elem ke :: rest'), (orig :: gsr),
           e_out, (Some (TVec elem ke :: rest')), (Some (orig :: gsr)).
    split; [exact H1|]. split; [exact GWF'|]. split; [exact GNP'|]. split; [exact WFIT'|].
    split; [constructor|]. split; [left; auto|].
    split; [constructor; [exact Hvec_ke | exact MR]|].
    split.
    + destruct orig as [req |]; cbn [guards_val_ok]; [| exact GVr].
      destruct (H2 req eq_refl) as (_ & _ & Hft).
      split; [eapply fits_ty_sound; [exact Hvec_f | exact Hft] | exact GVr].
    + split; [eapply guarded_k_mono_now; eassumption|].
      apply (heap_wf_mono_env _ _ e_now e_out); [exact LE | exact FE|].
      eapply heap_wf_same_counters; [| | | | | | exact HWF]; intro x;
        cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
             k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
        [rewrite val_pkt_vec, stack_pkt_app |
         rewrite val_ring_out_vec, stack_ring_out_app |
         rewrite val_arena_vec, stack_arena_app |
         rewrite val_ring_own_vec, stack_ring_own_app |
         rewrite val_cap_vec, stack_cap_app |
         rewrite val_locked_vec, stack_locked_app]; cbn; lia.
  - (* GK_WhilePop *)
    inversion M as [| vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & HK_e & HF_e).
    cbn [step_skip guarded_mstate].
    exists ga, rho, ar_outer, e, (TVec elem ke' :: rest), (v :: gsr),
           e, (Some (TVec elem true :: rest)), (Some (v :: gsr)).
    split; [exact H0|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
    split; [eapply CTyWhilePop; eassumption|].
    split.
    + right. cbn [guard_flow].
      destruct H2 as [GFb | GFb]; rewrite GFb; [reflexivity|].
      rewrite (proj2 (guards_eqb_spec _ _) eq_refl); reflexivity.
    + split; [constructor; [exists elems; auto | exact MR]|].
      split; [exact GV|].
      split; [eapply guarded_k_mono_now; eassumption|].
      destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
      apply (heap_wf_mono_env _ _ e_now e); [exact LE | exact FE | constructor; auto].
Qed.

Lemma exec_op_guarded ret b o ga rho ar e g gs e' g' gs' k vs h :
  forallb (wf_ty e) g = true ->
  guards_wf e gs = true ->
  guards_no_pending gs = true ->
  transfer_op e o g = Some (e', g') ->
  guard_op o gs = Some gs' ->
  guards_fit g' gs' = true ->
  ctx_matches ga rho h vs g ->
  guarded_k ret ga rho h e ar e' (Some g') (Some gs') k ->
  heap_wf ga rho e vs k h ->
  guarded_mstate ret (exec_op b o k vs h).
Proof.
  intros W GWF GNP T Hop HF M HK HWF.
  destruct (transfer_op_wf _ _ _ _ _ W T) as (LE_op & _ & W').
  assert (GWF' : guards_wf e' gs' = true).
  { apply guards_wf_mono with (e1 := e); [exact LE_op |].
    apply gcount_zero_forallb.
    rewrite (guard_op_preserves_gcount (fun og => negb (match og with None => true | Some req => wf_ty e req end)) o gs gs');
      [| reflexivity | exact Hop].
    apply gcount_zero_forallb; exact GWF. }
  assert (GNP' : guards_no_pending gs' = true)
    by (eapply guard_op_preserves_no_pending; eassumption).
  assert (KC : k_closed k (fun ga0 rho0 h0 e0 => guarded_k ret ga0 rho0 h0 e0 ar e' (Some g') (Some gs') k)).
  { constructor.
    - intros; eapply guarded_k_mono_now; eassumption.
    - intros; eapply guarded_k_ext; eassumption.
    - intros; eapply guarded_k_grow; eassumption.
    - intros; eapply guarded_k_kill_arena; eassumption. }
  pose proof (exec_op_post _ b o ga rho e g e' g' k vs h KC W T M HK HWF) as HP.
  destruct (exec_op b o k vs h) as [s k' vs' h' | v' h' | |]; cbn in HP |- *;
    try exact HP; try contradiction.
  destruct s; try contradiction.
  destruct HP as [-> (ga' & rho' & M' & HK' & HWF')].
  exists ga', rho', ar, e', g', gs', e', (Some g'), (Some gs').
  split; [exact W'|]. split; [exact GWF'|]. split; [exact GNP'|].
  split; [apply guards_fit_implies_weak; exact HF|].
  split; [constructor|]. split; [left; auto|].
  split; [exact M'|].
  split; [eapply guards_fit_implies_val_ok; eassumption|].
  split; [exact HK' | exact HWF'].
Qed.

(** Full multi-step preservation of [guarded_mstate] across every Core-Cap
    small-step transition (C3). *)
Theorem core_guard_preservation ret s1 s2 :
  guarded_mstate ret s1 -> mstep s1 s2 -> guarded_mstate ret s2.
Proof.
  intros SAFE STEP. destruct STEP as [b s k vs h].
  destruct SAFE as (ga & rho & allow_ret & e & g & gs & e' & out & og & W & GWF & GNP & WFIT & TS & GSO & M & GV & HK & HWF).
  destruct TS.
  - (* CTySkip *)
    destruct GSO as [[_ ->] | GF].
    + cbn [madvance].
      eapply step_skip_guarded; [exact HK | apply env_le_refl | reflexivity | exact GWF | exact GNP | exact WFIT | exact M | exact GV | exact HWF].
    + cbn [guard_flow] in GF. destruct (guards_fit g gs); [| discriminate].
      inversion GF; subst og.
      cbn [madvance].
      eapply step_skip_guarded; [exact HK | apply env_le_refl | reflexivity | exact GWF | exact GNP | exact WFIT | exact M | exact GV | exact HWF].
  - (* CTyOp *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. rewrite H in GF.
    destruct (guard_op o gs) as [gs' |] eqn:Hop; [| discriminate].
    destruct (guards_fit g' gs') eqn:HF; [| discriminate].
    inversion GF; subst og.
    cbn [madvance]. eapply exec_op_guarded; eassumption.
  - (* CTySeq *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF.
    pose proof (proj2 (check_stmt_spec _ _ _ _ _ _ _) TS1) as Hcs1.
    rewrite Hcs1 in GF.
    destruct (guard_flow allow_ret ret e g gs s1) as [[gs1 |] |] eqn:GF1; try discriminate.
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 W) as (_ & _ & W1).
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    cbn [madvance guarded_mstate].
    exists ga, rho, allow_ret, e, g, gs, e1, (Some g1), (Some gs1).
    split; [exact W|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
    split; [exact TS1|]. split; [right; exact GF1|].
    split; [exact M|]. split; [exact GV|].
    split; [eapply GK_Seq; eassumption | constructor; auto].
  - (* CTyReturn *)
    unfold valid_return in H0. destruct g as [| a rest]; [discriminate|].
    apply andb_true_iff in H0 as [H1 DR].
    apply andb_true_iff in H1 as [_ FT].
    inversion M as [| v ? rest_vs ? HV MR]; subst.
    pose proof (guarded_k_allow_ret _ _ _ _ _ _ _ _ _ _ HK eq_refl) as KS.
    destruct (kseq_zero _ KS) as (K1 & K2 & K3 & K4 & _).
    destruct (droppable_ctx_zero _ _ _ _ _ MR DR) as (Z1 & _ & Z3 & Z4 & _).
    destruct HWF as [HP HAR HRN _ _ _ _ _].
    cbn [madvance]. rewrite KS. cbn [guarded_mstate].
    exists ga, rho.
    split; [eapply fits_ty_sound; eassumption|].
    split; [intro i; specialize (HP i); cbn in HP |- *; rewrite Z1, K1 in HP; lia|].
    split; [intro x; specialize (HAR x); cbn in HAR |- *; rewrite Z3, K3 in HAR; lia|].
    intro r; specialize (HRN r); cbn in HRN |- *; rewrite Z4, K4 in HRN; lia.
  - (* CTyTrap *)
    cbn [madvance guarded_mstate]; exact I.
  - (* CTyBranchAbsent *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| [] gsr]; try discriminate.
    inversion M as [| v ? rest_vs ? HV MR]; subst. cbn in HV; subst v.
    cbn [forallb guards_wf guards_no_pending weak_guards_fit guards_val_ok] in W, GWF, GNP, WFIT, GV.
    cbn [madvance guarded_mstate].
    exists ga, rho, allow_ret, e, rest, gsr, e', o, og.
    split; [exact W|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
    split; [exact TS|]. split; [right; exact GF|].
    split; [exact MR|]. split; [exact GV|].
    split; [exact HK | same_hwf HWF].
  - (* CTyBranchPresent *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| [] gsr]; try discriminate.
    inversion M as [| v ? rest_vs ? HV MR]; subst.
    destruct HV as (w & -> & Hw).
    cbn [forallb guards_wf guards_no_pending weak_guards_fit guards_val_ok] in W, GWF, GNP, WFIT, GV.
    cbn [madvance guarded_mstate].
    exists ga, rho, allow_ret, e, (a :: rest), (None :: gsr), e', o, og.
    split; [exact W|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
    split; [exact TS|]. split; [right; exact GF|].
    split; [constructor; [exact Hw | exact MR]|].
    split; [exact GV|].
    split; [exact HK | same_hwf HWF].
  - (* CTyBranchOptional *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| [] gsr]; try discriminate.
    destruct (guard_flow allow_ret ret e (a :: rest) (None :: gsr) s_some) as [og1 |] eqn:GF1; [| destruct (guard_flow allow_ret ret e rest gsr s_none); discriminate].
    destruct (guard_flow allow_ret ret e rest gsr s_none) as [og2 |] eqn:GF2; [| cbn in GF; destruct og1; discriminate].
    inversion M as [| v ? rest_vs ? HV MR]; subst.
    cbn [forallb wf_ty] in W.
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 W) as (_ & F1 & _).
    apply andb_true_iff in W as [WA WR].
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 WR) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    cbn [guards_wf guards_no_pending weak_guards_fit guards_val_ok] in GWF, GNP, WFIT, GV.
    destruct HV as [-> | (w & -> & Hw)]; cbn [madvance guarded_mstate].
    + exists ga, rho, allow_ret, e, rest, gsr, e2, o2, og2.
      split; [exact WR|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
      split; [exact TS2|]. split; [right; exact GF2|].
      split; [exact MR|]. split; [exact GV|].
      split.
      * eapply guarded_k_join_right; [exact FE | exact H | exact GF | | | | | | exact HK].
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g1 gs1 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS1 | exact GF1 | exact WFIT | exact GNP].
      * same_hwf HWF.
    + exists ga, rho, allow_ret, e, (a :: rest), (None :: gsr), e1, o1, og1.
      split; [cbn [forallb]; apply andb_true_iff; auto|].
      split; [cbn; exact GWF|]. split; [cbn; exact GNP|]. split; [cbn; exact WFIT|].
      split; [exact TS1|]. split; [right; exact GF1|].
      split; [constructor; [exact Hw | exact MR]|]. split; [cbn; exact GV|].
      split.
      * eapply guarded_k_join_left; [exact FE | exact H | exact GF | | | | | | exact HK].
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 gs2 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS2 | exact GF2 | exact WFIT | exact GNP].
      * same_hwf HWF.
  - (* CTyMatchRes *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| [] gsr]; try discriminate.
    destruct (guard_flow allow_ret ret e (map (resolve_ty step true) rest) gsr s_sent) as [og1 |] eqn:GF1;
      [| destruct (guard_flow allow_ret ret e (map (resolve_ty step false) rest) gsr s_busy); discriminate].
    destruct (guard_flow allow_ret ret e (map (resolve_ty step false) rest) gsr s_busy) as [og2 |] eqn:GF2;
      [| cbn in GF; destruct og1; discriminate].
    inversion M as [| vr ? rest_vs ? HVR MR]; subst.
    destruct HVR as (dstep & sent & -> & HS & HO).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ WR].
    cbn [guards_wf guards_no_pending weak_guards_fit guards_val_ok] in GWF, GNP, WFIT, GV.
    assert (WM : forall b0, forallb (wf_ty e) (map (resolve_ty step b0) rest) = true).
    { intro b0; clear -WR. induction rest as [| x xs IH]; cbn in *; auto.
      apply andb_true_iff in WR as [WX WXS]. apply andb_true_iff; split; [now apply resolve_ty_wf | auto]. }
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 (WM true)) as (_ & F1 & _).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 (WM false)) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    assert (W1 : weak_guards_fit (map (resolve_ty step true) rest) gsr = true)
      by (apply weak_guards_fit_resolve; auto).
    assert (W2 : weak_guards_fit (map (resolve_ty step false) rest) gsr = true)
      by (apply weak_guards_fit_resolve; auto).
    destruct sent; cbn [madvance guarded_mstate].
    + exists ga, rho, allow_ret, e, (map (resolve_ty step true) rest), gsr, e1, o1, og1.
      split; [exact (WM true)|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact W1|].
      split; [exact TS1|]. split; [right; exact GF1|].
      split; [eapply resolve_ctx_sound; eassumption|]. split; [exact GV|].
      split.
      * eapply guarded_k_join_left; [exact FE | exact H | exact GF | | | | | | exact HK].
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 gs2 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS2 | exact GF2 | exact W2 | exact GNP].
      * same_hwf HWF.
    + exists ga, rho, allow_ret, e, (map (resolve_ty step false) rest), gsr, e2, o2, og2.
      split; [exact (WM false)|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact W2|].
      split; [exact TS2|]. split; [right; exact GF2|].
      split; [eapply resolve_ctx_sound; eassumption|]. split; [exact GV|].
      split.
      * eapply guarded_k_join_right; [exact FE | exact H | exact GF | | | | | | exact HK].
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g1 gs1 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS1 | exact GF1 | exact W1 | exact GNP].
      * same_hwf HWF.
  - (* CTyPopBranch *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| vg gsr]; try discriminate.
    destruct (guard_flow allow_ret ret e (elem :: TVec elem false :: rest) (None :: vg :: gsr) s_some) as [og1 |] eqn:GF1;
      [| destruct (guard_flow allow_ret ret e (TVec elem true :: rest) (vg :: gsr) s_none); discriminate].
    destruct (guard_flow allow_ret ret e (TVec elem true :: rest) (vg :: gsr) s_none) as [og2 |] eqn:GF2;
      [| cbn in GF; destruct og1; discriminate].
    inversion M as [| vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & _ & HF).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WS1 : forallb (wf_ty e) (elem :: TVec elem false :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    assert (WS2 : forallb (wf_ty e) (TVec elem true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 WS1) as (_ & F1 & _).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 WS2) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    assert (W1 : weak_guards_fit (elem :: TVec elem false :: rest) (None :: vg :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      destruct vg as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]. }
    assert (W2 : weak_guards_fit (TVec elem true :: rest) (vg :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      destruct vg as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]. }
    destruct elems as [| x rest_e]; cbn [madvance guarded_mstate].
    + exists ga, rho, allow_ret, e, (TVec elem true :: rest), (vg :: gsr), e2, o2, og2.
      split; [exact WS2|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact W2|].
      split; [exact TS2|]. split; [right; exact GF2|].
      split; [constructor; [exists []; repeat split; auto | exact MR]|].
      split; [exact GV|].
      split.
      * eapply guarded_k_join_right; [exact FE | exact H | exact GF | | | | | | exact HK].
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g1 gs1 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS1 | exact GF1 | exact W1 | cbn; exact GNP].
      * same_hwf HWF.
    + inversion HF as [| ? ? Hx Hrest_e]; subst.
      exists ga, rho, allow_ret, e, (elem :: TVec elem false :: rest), (None :: vg :: gsr), e1, o1, og1.
      split; [exact WS1|]. split; [cbn; exact GWF|]. split; [cbn; exact GNP|]. split; [exact W1|].
      split; [exact TS1|]. split; [right; exact GF1|].
      split; [constructor; [exact Hx | constructor; [exists rest_e; repeat split; [discriminate | exact Hrest_e] | exact MR]]|].
      split.
      * destruct vg as [req |]; cbn [guards_val_ok] in GV |- *; [| exact GV].
        destruct GV as [Hv Hr]; split; [eapply val_has_type_vec_tail; exact Hv | exact Hr].
      * split.
        -- eapply guarded_k_join_left; [exact FE | exact H | exact GF | | | | | | exact HK].
           ++ intro E; subst; eapply guard_flow_none_agree; eassumption.
           ++ intro E; subst; eapply guard_flow_none_agree; eassumption.
           ++ intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
           ++ intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
           ++ intros g2 gs2 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS2 | exact GF2 | exact W2 | exact GNP].
        -- eapply heap_wf_same_counters; [| | | | | | exact HWF]; intro id;
             cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked];
             [rewrite !val_pkt_vec | rewrite !val_ring_out_vec | rewrite !val_arena_vec |
              rewrite !val_ring_own_vec | rewrite !val_cap_vec | rewrite !val_locked_vec];
             cbn; lia.
  - (* CTyWhilePop *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| vg gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: TVec elem false :: rest) (None :: vg :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate;
      [destruct (guards_eqb gs_b (vg :: gsr)) eqn:Heq; [| discriminate];
       apply guards_eqb_spec in Heq; subst gs_b |];
      inversion GF; subst og.
    + inversion M as [| vv ? rest_vs ? HVV MR]; subst.
      destruct HVV as (elems & -> & _ & HF).
      cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
      assert (WS1 : forallb (wf_ty e) (elem :: TVec elem false :: rest) = true)
        by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
      assert (W_loop : forallb (wf_ty e) (TVec elem false :: rest) = true)
        by (cbn [forallb wf_ty]; apply andb_true_iff; auto).
      assert (W1 : weak_guards_fit (elem :: TVec elem false :: rest) (None :: vg :: gsr) = true).
      { cbn [weak_guards_fit] in WFIT |- *.
        destruct vg as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]. }
      assert (W2 : weak_guards_fit (TVec elem true :: rest) (vg :: gsr) = true).
      { cbn [weak_guards_fit] in WFIT |- *.
        destruct vg as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]. }
      destruct elems as [| x rest_e]; cbn [madvance guarded_mstate].
      * exists ga, rho, allow_ret, e, (TVec elem true :: rest), (vg :: gsr),
               e, (Some (TVec elem true :: rest)), (Some (vg :: gsr)).
        split; [exact W_loop|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact W2|].
        split; [constructor|]. split; [left; auto|].
        split; [constructor; [exists []; repeat split; auto | exact MR]|].
        split; [exact GV|]. split; [exact HK | exact HWF].
      * inversion HF as [| ? ? Hx Hrest_e]; subst.
        exists ga, rho, false, e, (elem :: TVec elem false :: rest), (None :: vg :: gsr),
               e, (Some (TVec elem ke' :: rest)), (Some (vg :: gsr)).
        split; [exact WS1|]. split; [cbn; exact GWF|]. split; [cbn; exact GNP|]. split; [exact W1|].
        split; [exact TS|]. split; [right; exact GFb|].
        split; [constructor; [exact Hx | constructor; [exists rest_e; repeat split; [discriminate | exact Hrest_e] | exact MR]]|].
        split.
        -- destruct vg as [req |]; cbn [guards_val_ok] in GV |- *; [| exact GV].
           destruct GV as [Hv Hr]; split; [eapply val_has_type_vec_tail; exact Hv | exact Hr].
        -- split.
           ++ eapply GK_WhilePop; [exact H | exact W_loop | exact TS | right; exact GFb | exact HK].
           ++ eapply heap_wf_same_counters; [| | | | | | exact HWF]; intro id;
                cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
                     k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
                [rewrite !val_pkt_vec | rewrite !val_ring_out_vec | rewrite !val_arena_vec |
                 rewrite !val_ring_own_vec | rewrite !val_cap_vec | rewrite !val_locked_vec];
                cbn; lia.
    + destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS _ GFb) as [? ?]; discriminate.
  - (* CTyRetry *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| [] [| rg gsr]]; try discriminate.
    destruct (guard_flow allow_ret ret e (TPkt r PSSpent :: TRing r :: rest) (None :: rg :: gsr) s_sent) as [og1 |] eqn:GF1;
      [| destruct (guard_flow allow_ret ret e (TPkt r (PSLive true) :: TRing r :: rest) (None :: rg :: gsr) s_ex); discriminate].
    destruct (guard_flow allow_ret ret e (TPkt r (PSLive true) :: TRing r :: rest) (None :: rg :: gsr) s_ex) as [og2 |] eqn:GF2;
      [| cbn in GF; destruct og1; discriminate].
    inversion M as [| vp ? vs1 ? HVP M1]; subst.
    inversion M1 as [| vr ? rest_vs ? HVR MR]; subst.
    destruct HVP as (tid & prid & plive & pcsum & -> & HPR & -> & HPM & (oc0 & HN0)).
    specialize (HPM eq_refl); subst pcsum.
    destruct HVR as (rrid & outc & -> & HRR & HN).
    assert (EQ : prid = rrid) by congruence; rewrite EQ in *; clear EQ prid.
    assert (W_spent : forallb (wf_ty e) (TPkt r PSSpent :: TRing r :: rest) = true) by exact W.
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 W_spent) as (_ & F1 & _).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 W) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    assert (RLT : rrid < length (rings h)) by (apply nth_error_Some; congruence).
    assert (OUT_POS : exists outc', outc = S outc').
    { specialize (HRO rrid); rewrite HN in HRO; cbn in HRO.
      unfold mhit in HRO; rewrite Nat.eqb_refl in HRO.
      destruct outc; [lia | exists outc; reflexivity]. }
    destruct OUT_POS as [outc' ->].
    destruct lim as [| fuel']; cbn [madvance]; rewrite Nat.eqb_refl, HN; cbn [guarded_mstate].
    + exists ga, rho, allow_ret, e, (TPkt r (PSLive true) :: TRing r :: rest), (None :: rg :: gsr), e2, o2, og2.
      split; [exact W|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
      split; [exact TS2|]. split; [right; exact GF2|].
      split; [constructor; [exists tid, rrid, true, true; repeat split; auto; exists (S outc'); exact HN | constructor; [exists rrid, (S outc'); auto | exact MR]]|].
      split; [exact GV|].
      split.
      * eapply guarded_k_join_right; [exact FE | exact H | exact GF | | | | | | exact HK].
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g1 gs1 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS1 | exact GF1 | exact WFIT | exact GNP].
      * exact (HeapWf _ _ _ _ _ _ HP HAR HRN HRO HCAP HGL HGC HBF).
    + destruct b; cbn [guarded_mstate].
      * set (h' := Heap (next_pkt h) (tid :: retired_pkts h) (arenas h) (retired_arenas h)
                        (update_nth rrid (RingEntry true outc') (rings h))
                        (retired_rings h) (frames h) (outcomes h)).
        assert (HG : heap_grows ga ga h h').
        { unfold heap_grows, h'; cbn; repeat split; auto.
          - intros g0 ts E; exists ts; split; auto.
          - intros g0 cls E; exists cls; exact E.
          - intros r0 oc E. destruct (Nat.eq_dec rrid r0) as [-> | NE].
            + exists outc'; now apply nth_error_update_eq.
            + exists oc; rewrite nth_error_update_neq by exact NE; exact E. }
        exists ga, rho, allow_ret, e, (TPkt r PSSpent :: TRing r :: rest), (None :: rg :: gsr), e1, o1, og1.
        split; [exact W_spent|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
        split; [exact TS1|]. split; [right; exact GF1|].
        split.
        -- constructor; [exists tid, rrid, false, false; auto|].
           constructor.
           ++ exists rrid, outc'; repeat split; auto.
              unfold h'; cbn; now apply nth_error_update_eq.
           ++ eapply ctx_matches_grow; eassumption.
        -- split.
           ++ cbn [guards_val_ok] in GV |- *.
              destruct rg as [req |]; cbn in GV |- *; [| eapply guards_val_ok_grow; eassumption].
              destruct GV as [Hrg GVr].
              split; [eapply val_has_type_grow; eassumption | eapply guards_val_ok_grow; eassumption].
           ++ split.
              ** eapply guarded_k_grow; [exact HG|].
                 eapply guarded_k_join_left; [exact FE | exact H | exact GF | | | | | | exact HK].
                 --- intro E; subst; eapply guard_flow_none_agree; eassumption.
                 --- intro E; subst; eapply guard_flow_none_agree; eassumption.
                 --- intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
                 --- intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
                 --- intros g2 gs2 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS2 | exact GF2 | exact WFIT | exact GNP].
              ** constructor; cbn; auto.
                 --- intro i. exact (ledger_retire_step (stack_pkt (VRing rrid true :: rest_vs))
                                       (k_pkt k) (count_uses (retired_pkts h)) (next_pkt h) tid i (HP i)).
                 --- intro r0; cbn; rewrite length_update_nth; exact (HRN r0).
                 --- intro r0; specialize (HRO r0); cbn in HRO.
                     destruct (Nat.eq_dec rrid r0) as [-> | NE].
                     +++ rewrite HN in HRO; rewrite nth_error_update_eq by exact RLT.
                         unfold mhit in HRO; rewrite Nat.eqb_refl in HRO; lia.
                     +++ rewrite nth_error_update_neq by exact NE.
                         unfold mhit in HRO.
                         destruct (rrid =? r0) eqn:ER; [apply Nat.eqb_eq in ER; congruence | exact HRO].
                 --- intros g0 cls E.
                     destruct (HGC _ _ E) as (tys & Hgt & HF2).
                     exists tys; split; [exact Hgt|].
                     eapply ga_cells_preserve; [apply Nat.le_refl | auto | | exact HF2].
                     intros gx ts Ex; exists ts; split; auto.
      * exists ga, rho, allow_ret, e, (TPkt r (PSLive true) :: TRing r :: rest), (None :: rg :: gsr),
               (max_env e1 e2), o, og.
        split; [exact W|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
        split; [eapply CTyRetry; eassumption|].
        split; [right; cbn [guard_flow]; rewrite GF1, GF2; exact GF|].
        split.
        -- constructor; [exists tid, rrid, true, true; repeat split; auto; exists (S outc'); exact HN|].
           constructor; [exists rrid, (S outc'); auto | exact MR].
        -- split; [exact GV|].
           split; [exact HK | exact (HeapWf _ _ _ _ _ _ HP HAR HRN HRO HCAP HGL HGC HBF)].
  - (* CTyWithUnique *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| a gsr]; try discriminate.
    destruct (guard_flow false ret e (TRegionCap reg :: TArena reg true :: rest)
                (None :: option_map (fun _ => TArena reg true) a :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate;
      [| destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS _ GFb) as [? ?]; discriminate].
    destruct gs_b as [| [] [| lk gsr']]; try discriminate.
    destruct (guards_eqb [lk] [option_map (fun _ => TArena reg true) a]) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; inversion Heq; subst lk.
    inversion GF; subst og.
    inversion M as [| va ? rest_vs ? HVA MR]; subst.
    destruct HVA as (gid & cells & -> & HR & HN).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WREG WR].
    assert (WB : forallb (wf_ty e) (TRegionCap reg :: TArena reg true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS WB) as (LE_b & _ & W_out).
    cbn [forallb wf_ty] in W_out. apply andb_true_iff in W_out as [_ W_out2].
    apply Nat.ltb_lt in WREG.
    assert (GWF_b : guards_wf e (None :: option_map (fun _ => TArena reg true) a :: gsr) = true).
    { cbn [guards_wf forallb] in GWF |- *.
      destruct a as [req |]; cbn in GWF |- *; [| exact GWF].
      apply andb_true_iff in GWF as [_ GWFr].
      apply andb_true_iff; split; [apply Nat.ltb_lt; exact WREG | exact GWFr]. }
    assert (GNP_b : guards_no_pending (None :: option_map (fun _ => TArena reg true) a :: gsr) = true).
    { cbn [guards_no_pending forallb guard_entry_no_pending] in GNP |- *.
      destruct a as [req |]; cbn in GNP |- *; [apply andb_true_iff in GNP as [_ GNPr]; exact GNPr | exact GNP]. }
    assert (WFIT_b : weak_guards_fit (TRegionCap reg :: TArena reg true :: rest)
                       (None :: option_map (fun _ => TArena reg true) a :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      destruct a as [req |]; cbn in WFIT |- *; [| exact WFIT].
      apply andb_true_iff in WFIT as [_ Hr].
      apply andb_true_iff; split; [apply fits_ty_refl | exact Hr]. }
    assert (GV_b : guards_val_ok ga rho h (VRegionCap gid :: VArena gid false :: rest_vs)
                     (None :: option_map (fun _ => TArena reg true) a :: gsr)).
    { cbn [guards_val_ok] in GV |- *.
      destruct a as [req |]; cbn in GV |- *; [| exact GV].
      destruct GV as [_ GVr]; split; [exists gid, cells; repeat split; auto | exact GVr]. }
    assert (Ha_req : forall req, a = Some req -> wf_ty e' req = true /\ any_pending req = false /\ fits_ty (TArena reg false) req = true).
    { intros req Ha; subst a.
      cbn [guards_wf guards_no_pending weak_guards_fit forallb guard_entry_no_pending] in GWF, GNP, WFIT.
      apply andb_true_iff in GWF as [Hw _].
      apply andb_true_iff in GNP as [Hnp _]; apply negb_true_iff in Hnp.
      apply andb_true_iff in WFIT as [Hft _].
      repeat split; [eapply wf_ty_mono; eassumption | exact Hnp | exact Hft]. }
    cbn [madvance]; rewrite HN; cbn [guarded_mstate].
    exists ga, rho, false, e, (TRegionCap reg :: TArena reg true :: rest),
           (None :: option_map (fun _ => TArena reg true) a :: gsr),
           e', (Some (TRegionCap reg :: TArena reg true :: rest')),
           (Some (None :: option_map (fun _ => TArena reg true) a :: gsr')).
    split; [exact WB|]. split; [exact GWF_b|]. split; [exact GNP_b|]. split; [exact WFIT_b|].
    split; [exact TS|]. split; [right; exact GFb|].
    split; [constructor; [exists gid, cells; auto | constructor; [exists gid, cells; auto | exact MR]]|].
    split; [exact GV_b|].
    split.
    + eapply GK_Unique; eassumption.
    + destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
      constructor; auto.
      intro x; specialize (HCAP x); cbn in HCAP |- *; lia.
  - (* CTyWithBorrow *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret (inc_frame e)
                (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest)
                (None :: Some (TBorrowed (st_frame e) a) :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate;
      [| destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS _ GFb) as [? ?]; discriminate].
    destruct gs_b as [| br gsr']; try discriminate.
    destruct (guards_eqb [br] [Some (TBorrowed (st_frame e) a)]) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; inversion Heq; subst br.
    inversion GF; subst og.
    inversion M as [| v ? rest_vs ? HV MR]; subst.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WA WR].
    set (fid_s := st_frame e).
    set (fid_d := length (frames h)).
    set (rho' := upd_frame rho fid_s fid_d).
    set (h' := Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
                    (rings h) (retired_rings h) (frames h ++ [Some v]) (outcomes h)).
    assert (AG : val_agree e rho rho') by apply val_agree_upd_frame.
    assert (HG : heap_grows ga ga h h').
    { unfold heap_grows; cbn; repeat split; auto.
      - intros g0 ts E; exists ts; split; auto.
      - intros g0 cls E; exists cls; exact E.
      - intros r0 oc E; exists oc; exact E.
      - intros f0 v0 E; rewrite nth_error_app1; [exact E | apply nth_error_Some; congruence]. }
    assert (LI : env_le e (inc_frame e)) by (unfold env_le, inc_frame; cbn; lia).
    assert (WB : forallb (wf_ty (inc_frame e))
                   (TRef fid_s a :: TBorrowed fid_s a :: rest) = true).
    { cbn [forallb wf_ty inc_frame st_frame].
      assert (FS : fid_s <? S fid_s = true) by (apply Nat.ltb_lt; lia).
      repeat (apply andb_true_iff; split); eauto using wf_ty_mono, wf_ctx_mono. }
    assert (HV' : val_has_type ga rho' h' v a).
    { eapply val_has_type_grow; [exact HG|].
      eapply val_has_type_ext; [exact WA | exact AG | | exact HV]; auto. }
    assert (MR' : ctx_matches ga rho' h' rest_vs rest).
    { eapply ctx_matches_grow; [exact HG|].
      eapply ctx_matches_ext; [exact WR | exact AG | | exact MR]; auto. }
    assert (T_full : typed_stmt false ret e (a :: rest) (SWithBorrow body) (restore_frame e e') (Some (a :: rest')))
      by (eapply CTyWithBorrow; eassumption).
    assert (W_in : forallb (wf_ty e) (a :: rest) = true)
      by (cbn [forallb]; apply andb_true_iff; auto).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ T_full W_in) as (LE_outer & _ & W_outer).
    assert (GWFr : guards_wf e gsr = true).
    { cbn [guards_wf forallb] in GWF.
      destruct orig; [apply andb_true_iff in GWF as [_ Hr]; exact Hr | exact GWF]. }
    assert (GWF_b : guards_wf (inc_frame e) (None :: Some (TBorrowed fid_s a) :: gsr) = true).
    { cbn [guards_wf forallb wf_ty inc_frame st_frame].
      assert (FS : fid_s <? S (st_frame e) = true) by (unfold fid_s; apply Nat.ltb_lt; lia).
      rewrite FS; cbn. apply andb_true_iff; split; [eapply wf_ty_mono; eassumption | eapply guards_wf_mono; eassumption]. }
    assert (GNP_b : guards_no_pending (None :: Some (TBorrowed fid_s a) :: gsr) = true).
    { cbn in GNP |- *.
      apply andb_true_iff in GNP as [_ GNPr].
      rewrite (borrowable_no_pending _ H); exact GNPr. }
    assert (WFIT_b : weak_guards_fit (TRef fid_s a :: TBorrowed fid_s a :: rest)
                       (None :: Some (TBorrowed fid_s a) :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      apply andb_true_iff; split; [apply weak_fits_ty_refl|].
      destruct orig; [apply andb_true_iff in WFIT as [_ Hr]; exact Hr | exact WFIT]. }
    assert (GVr : guards_val_ok ga rho h rest_vs gsr).
    { destruct orig; cbn [guards_val_ok] in GV; [destruct GV as [_ Hr]; exact Hr | exact GV]. }
    assert (GVr' : guards_val_ok ga rho' h' rest_vs gsr).
    { eapply guards_val_ok_grow; [exact HG|].
      eapply guards_val_ok_ext; [exact GWFr | exact AG | | exact GVr]; auto. }
    assert (Hfl_gsr' : forallb (fun og => match og with None => true | Some req => frame_lt fid_s req end) gsr' = true).
    { set (Pfl := fun og => match og with None => true | Some req => frame_lt fid_s req end).
      pose proof (guard_flow_preserves_gcount (fun og => negb (Pfl og))
                    body eq_refl _ _ _ _ _ _ GFb) as HC.
      assert (HZ : gcount (fun og => negb (Pfl og)) gsr = 0)
        by (apply (proj2 (gcount_zero_forallb Pfl gsr)); exact (guards_wf_frame_lt e gsr GWFr)).
      unfold gcount in HC, HZ; cbn [filter length] in HC.
      assert (HPn : negb (Pfl None) = false) by reflexivity.
      rewrite HPn in HC.
      destruct (negb (Pfl (Some (TBorrowed (st_frame e) a)))); cbn [length] in HC;
        apply (proj1 (gcount_zero_forallb Pfl gsr')); unfold gcount; lia. }
    assert (Horig_req : forall req, orig = Some req ->
                          wf_ty (with_frame fid_s e') req = true /\
                          any_pending req = false /\
                          frame_lt fid_s req = true /\
                          fits_ty a req = true).
    { intros req Ho; subst orig.
      cbn [guards_wf guards_no_pending weak_guards_fit forallb guard_entry_no_pending] in GWF, GNP, WFIT.
      apply andb_true_iff in GWF as [Hw _].
      apply andb_true_iff in GNP as [Hnp _]; apply negb_true_iff in Hnp.
      apply andb_true_iff in WFIT as [Hft _].
      assert (Hfit : fits_ty a req = true) by (destruct a; cbn in H, Hft; try discriminate; exact Hft).
      repeat split; [eapply wf_ty_mono; [exact LE_outer | exact Hw] | exact Hnp | exact (wf_ty_frame_lt _ _ Hw) | exact Hfit]. }
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    cbn [madvance guarded_mstate].
    exists ga, rho', false, (inc_frame e),
           (TRef fid_s a :: TBorrowed fid_s a :: rest),
           (None :: Some (TBorrowed fid_s a) :: gsr),
           e', (Some (TBorrowed fid_s a :: rest')),
           (Some (Some (TBorrowed fid_s a) :: gsr')).
    split; [exact WB|]. split; [exact GWF_b|]. split; [exact GNP_b|]. split; [exact WFIT_b|].
    split; [exact TS|]. split; [right; exact GFb|].
    split.
    + constructor.
      * split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
      * constructor; [| exact MR'].
        split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
    + split.
      * cbn [guards_val_ok]; split; [| exact GVr'].
        split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
      * split.
        -- eapply GK_Borrow with (ar_outer := allow_ret).
           ++ cbn; lia.
           ++ unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
           ++ intros f LF. unfold rho', upd_frame; cbn.
              destruct (f =? fid_s) eqn:EF; [apply Nat.eqb_eq in EF; lia | exact (HBF f LF)].
           ++ exact (wf_ty_frame_lt _ _ WA).
           ++ exact H0.
           ++ exact W_outer.
           ++ exact Horig_req.
           ++ exact Hfl_gsr'.
           ++ unfold fid_s.
              replace (with_frame (st_frame e) (inc_frame e)) with e by (destruct e; reflexivity).
              eapply guarded_k_grow; [exact HG|].
              eapply guarded_k_ext; [exact HK | exact AG | auto].
        -- constructor; cbn; auto.
           ++ intros g0 cls E.
              destruct (HGC _ _ E) as (tys & Hgt & HF2).
              exists tys; split; [exact Hgt|].
              eapply ga_cells_preserve; [apply Nat.le_refl | | | exact HF2].
              ** destruct AG as (AR & _); exact AR.
              ** intros gx ts Ex; exists ts; split; auto.
           ++ intros f LF; cbn. rewrite length_app; cbn.
              unfold rho', upd_frame; cbn.
              destruct (Nat.eq_dec f fid_s) as [-> | NE].
              ** rewrite Nat.eqb_refl; unfold fid_d; lia.
              ** assert (EF : (f =? fid_s) = false) by (apply Nat.eqb_neq; exact NE).
                 rewrite EF. assert (f < fid_s) by (unfold fid_s in *; lia).
                 pose proof (HBF f H1); lia.
  - (* CTyWithElemMut *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: rest) (Some elem :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate;
      [| destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS _ GFb) as [? ?]; discriminate].
    destruct gs_b as [| el gsr']; try discriminate.
    destruct (guards_eqb [el] [Some elem]) eqn:Heq; [| discriminate].
    apply guards_eqb_spec in Heq; inversion Heq; subst el.
    inversion GF; subst og.
    inversion M as [| vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & HKE & HF).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WB : forallb (wf_ty e) (elem :: rest) = true)
      by (cbn [forallb]; apply andb_true_iff; auto).
    pose proof (CTyWithElemMut false ret e e' idx elem ke rest rest' body H TS) as T_full.
    assert (W_in : forallb (wf_ty e) (TVec elem ke :: rest) = true)
      by (cbn [forallb wf_ty]; apply andb_true_iff; auto).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ T_full W_in) as (LE_out & _ & W_out).
    cbn [madvance].
    destruct (split_nth idx elems) as [[[before ev] after] |] eqn:SP; [| exact I].
    pose proof (split_nth_spec _ _ _ _ _ SP) as HEQ.
    destruct (Forall_split_nth _ _ _ _ _ _ HF SP) as (Hbef & Hev & Haft).
    assert (NK : ke = true -> False).
    { intros K; specialize (HKE K); subst elems.
      destruct before; discriminate. }
    assert (GWF_b : guards_wf e (Some elem :: gsr) = true).
    { cbn [guards_wf forallb] in GWF |- *.
      apply andb_true_iff; split; [exact WE|].
      destruct orig; [apply andb_true_iff in GWF as [_ Hr]; exact Hr | exact GWF]. }
    assert (GNP_b : guards_no_pending (Some elem :: gsr) = true).
    { cbn [guards_no_pending forallb guard_entry_no_pending] in GNP |- *.
      apply andb_true_iff in GNP as [_ GNPr].
      rewrite H; exact GNPr. }
    assert (WFIT_b : weak_guards_fit (elem :: rest) (Some elem :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      apply andb_true_iff; split; [apply weak_fits_ty_refl|].
      destruct orig; [apply andb_true_iff in WFIT as [_ Hr]; exact Hr | exact WFIT]. }
    assert (GVr : guards_val_ok ga rho h rest_vs gsr).
    { destruct orig; cbn [guards_val_ok] in GV; [destruct GV as [_ Hr]; exact Hr | exact GV]. }
    assert (Horig_req : forall req, orig = Some req ->
                          wf_ty e' req = true /\ any_pending req = false /\ fits_ty (TVec elem false) req = true).
    { intros req Ho; subst orig.
      cbn [guards_wf guards_no_pending weak_guards_fit guards_val_ok forallb guard_entry_no_pending] in GWF, GNP, WFIT, GV.
      apply andb_true_iff in GWF as [Hw _].
      apply andb_true_iff in GNP as [Hnp _]; apply negb_true_iff in Hnp.
      apply andb_true_iff in WFIT as [Hft _].
      destruct GV as [Hv_req _].
      destruct req; cbn in Hft, Hv_req; try discriminate; try contradiction.
      apply cty_eqb_spec in Hft; subst req.
      destruct Hv_req as (es0 & Heq0 & Hke0 & _).
      inversion Heq0; subst es0.
      destruct known_empty; [exfalso; specialize (Hke0 eq_refl); subst elems; destruct before; discriminate |].
      repeat split; [eapply wf_ty_mono; eassumption | exact Hnp | apply fits_ty_refl]. }
    cbn [guarded_mstate].
    exists ga, rho, false, e, (elem :: rest), (Some elem :: gsr),
           e', (Some (elem :: rest')), (Some (Some elem :: gsr')).
    split; [exact WB|]. split; [exact GWF_b|]. split; [exact GNP_b|]. split; [exact WFIT_b|].
    split; [exact TS|]. split; [right; exact GFb|].
    split; [constructor; [exact Hev | exact MR]|].
    split; [cbn; split; [exact Hev | exact GVr]|].
    split.
    + eapply GK_ElemMut; eassumption.
    + eapply heap_wf_same_counters; [| | | | | | exact HWF]; intro x; subst elems;
        cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
             k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
        [rewrite val_pkt_vec, stack_pkt_app |
         rewrite val_ring_out_vec, stack_ring_out_app |
         rewrite val_arena_vec, stack_arena_app |
         rewrite val_ring_own_vec, stack_ring_own_app |
         rewrite val_cap_vec, stack_cap_app |
         rewrite val_locked_vec, stack_locked_app]; cbn; lia.
  - (* CTyWithUniqueTrap *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| a gsr]; try discriminate.
    destruct (guard_flow false ret e (TRegionCap reg :: TArena reg true :: rest)
                (None :: option_map (fun _ => TArena reg true) a :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate;
      [pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS _ GFb); discriminate |].
    inversion M as [| va ? rest_vs ? HVA MR]; subst.
    destruct HVA as (gid & cells & -> & HR & HN).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WREG WR].
    assert (WB : forallb (wf_ty e) (TRegionCap reg :: TArena reg true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    apply Nat.ltb_lt in WREG.
    assert (GWF_b : guards_wf e (None :: option_map (fun _ => TArena reg true) a :: gsr) = true).
    { cbn [guards_wf forallb] in GWF |- *.
      destruct a as [req |]; cbn in GWF |- *; [| exact GWF].
      apply andb_true_iff in GWF as [_ GWFr].
      apply andb_true_iff; split; [apply Nat.ltb_lt; exact WREG | exact GWFr]. }
    assert (GNP_b : guards_no_pending (None :: option_map (fun _ => TArena reg true) a :: gsr) = true).
    { cbn [guards_no_pending forallb guard_entry_no_pending] in GNP |- *.
      destruct a as [req |]; cbn in GNP |- *; [apply andb_true_iff in GNP as [_ GNPr]; exact GNPr | exact GNP]. }
    assert (WFIT_b : weak_guards_fit (TRegionCap reg :: TArena reg true :: rest)
                       (None :: option_map (fun _ => TArena reg true) a :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      destruct a as [req |]; cbn in WFIT |- *; [| exact WFIT].
      apply andb_true_iff in WFIT as [_ Hr].
      apply andb_true_iff; split; [apply fits_ty_refl | exact Hr]. }
    assert (GV_b : guards_val_ok ga rho h (VRegionCap gid :: VArena gid false :: rest_vs)
                     (None :: option_map (fun _ => TArena reg true) a :: gsr)).
    { cbn [guards_val_ok] in GV |- *.
      destruct a as [req |]; cbn in GV |- *; [| exact GV].
      destruct GV as [_ GVr]; split; [exists gid, cells; repeat split; auto | exact GVr]. }
    cbn [madvance]; rewrite HN; cbn [guarded_mstate].
    exists ga, rho, false, e, (TRegionCap reg :: TArena reg true :: rest),
           (None :: option_map (fun _ => TArena reg true) a :: gsr), e', None, None.
    split; [exact WB|]. split; [exact GWF_b|]. split; [exact GNP_b|]. split; [exact WFIT_b|].
    split; [exact TS|]. split; [right; exact GFb|].
    split; [constructor; [exists gid, cells; auto | constructor; [exists gid, cells; auto | exact MR]]|].
    split; [exact GV_b|].
    split; [apply GK_Aborted|].
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    constructor; auto.
    intro x; specialize (HCAP x); cbn in HCAP |- *; lia.
  - (* CTyWithBorrowTrap *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret (inc_frame e)
                (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest)
                (None :: Some (TBorrowed (st_frame e) a) :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate;
      [pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS _ GFb); discriminate |].
    inversion M as [| v ? rest_vs ? HV MR]; subst.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WA WR].
    set (fid_s := st_frame e).
    set (fid_d := length (frames h)).
    set (rho' := upd_frame rho fid_s fid_d).
    set (h' := Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
                    (rings h) (retired_rings h) (frames h ++ [Some v]) (outcomes h)).
    assert (AG : val_agree e rho rho') by apply val_agree_upd_frame.
    assert (HG : heap_grows ga ga h h').
    { unfold heap_grows; cbn; repeat split; auto.
      - intros g0 ts E; exists ts; split; auto.
      - intros g0 cls E; exists cls; exact E.
      - intros r0 oc E; exists oc; exact E.
      - intros f0 v0 E; rewrite nth_error_app1; [exact E | apply nth_error_Some; congruence]. }
    assert (LI : env_le e (inc_frame e)) by (unfold env_le, inc_frame; cbn; lia).
    assert (WB : forallb (wf_ty (inc_frame e))
                   (TRef fid_s a :: TBorrowed fid_s a :: rest) = true).
    { cbn [forallb wf_ty inc_frame st_frame].
      assert (FS : fid_s <? S fid_s = true) by (apply Nat.ltb_lt; lia).
      repeat (apply andb_true_iff; split); eauto using wf_ty_mono, wf_ctx_mono. }
    assert (HV' : val_has_type ga rho' h' v a).
    { eapply val_has_type_grow; [exact HG|].
      eapply val_has_type_ext; [exact WA | exact AG | | exact HV]; auto. }
    assert (MR' : ctx_matches ga rho' h' rest_vs rest).
    { eapply ctx_matches_grow; [exact HG|].
      eapply ctx_matches_ext; [exact WR | exact AG | | exact MR]; auto. }
    assert (GWFr : guards_wf e gsr = true).
    { cbn [guards_wf forallb] in GWF.
      destruct orig; [apply andb_true_iff in GWF as [_ Hr]; exact Hr | exact GWF]. }
    assert (GWF_b : guards_wf (inc_frame e) (None :: Some (TBorrowed fid_s a) :: gsr) = true).
    { cbn [guards_wf forallb wf_ty inc_frame st_frame].
      assert (FS : fid_s <? S (st_frame e) = true) by (unfold fid_s; apply Nat.ltb_lt; lia).
      rewrite FS; cbn. apply andb_true_iff; split; [eapply wf_ty_mono; eassumption | eapply guards_wf_mono; eassumption]. }
    assert (GNP_b : guards_no_pending (None :: Some (TBorrowed fid_s a) :: gsr) = true).
    { cbn in GNP |- *.
      apply andb_true_iff in GNP as [_ GNPr].
      rewrite (borrowable_no_pending _ H); exact GNPr. }
    assert (WFIT_b : weak_guards_fit (TRef fid_s a :: TBorrowed fid_s a :: rest)
                       (None :: Some (TBorrowed fid_s a) :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      apply andb_true_iff; split; [apply weak_fits_ty_refl|].
      destruct orig; [apply andb_true_iff in WFIT as [_ Hr]; exact Hr | exact WFIT]. }
    assert (GVr : guards_val_ok ga rho h rest_vs gsr).
    { destruct orig; cbn [guards_val_ok] in GV; [destruct GV as [_ Hr]; exact Hr | exact GV]. }
    assert (GVr' : guards_val_ok ga rho' h' rest_vs gsr).
    { eapply guards_val_ok_grow; [exact HG|].
      eapply guards_val_ok_ext; [exact GWFr | exact AG | | exact GVr]; auto. }
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    cbn [madvance guarded_mstate].
    exists ga, rho', false, (inc_frame e),
           (TRef fid_s a :: TBorrowed fid_s a :: rest),
           (None :: Some (TBorrowed fid_s a) :: gsr), e', None, None.
    split; [exact WB|]. split; [exact GWF_b|]. split; [exact GNP_b|]. split; [exact WFIT_b|].
    split; [exact TS|]. split; [right; exact GFb|].
    split.
    + constructor.
      * split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
      * constructor; [| exact MR'].
        split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
    + split.
      * cbn [guards_val_ok]; split; [| exact GVr'].
        split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
      * split; [apply GK_Aborted|].
        constructor; cbn; auto.
        -- intros g0 cls E.
           destruct (HGC _ _ E) as (tys & Hgt & HF2).
           exists tys; split; [exact Hgt|].
           eapply ga_cells_preserve; [apply Nat.le_refl | | | exact HF2].
           ++ destruct AG as (AR & _); exact AR.
           ++ intros gx ts Ex; exists ts; split; auto.
        -- intros f LF; cbn. rewrite length_app; cbn.
           unfold rho', upd_frame; cbn.
           destruct (Nat.eq_dec f fid_s) as [-> | NE].
           ++ rewrite Nat.eqb_refl; unfold fid_d; lia.
           ++ assert (EF : (f =? fid_s) = false) by (apply Nat.eqb_neq; exact NE).
              rewrite EF. assert (f < fid_s) by (unfold fid_s in *; lia).
              pose proof (HBF f H0); lia.
  - (* CTyWithElemMutTrap *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| orig gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: rest) (Some elem :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate;
      [pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS _ GFb); discriminate |].
    inversion M as [| vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & _ & HF).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WB : forallb (wf_ty e) (elem :: rest) = true)
      by (cbn [forallb]; apply andb_true_iff; auto).
    cbn [madvance].
    destruct (split_nth idx elems) as [[[before ev] after] |] eqn:SP; [| exact I].
    pose proof (split_nth_spec _ _ _ _ _ SP) as HEQ.
    destruct (Forall_split_nth _ _ _ _ _ _ HF SP) as (Hbef & Hev & Haft).
    assert (GWF_b : guards_wf e (Some elem :: gsr) = true).
    { cbn [guards_wf forallb] in GWF |- *.
      apply andb_true_iff; split; [exact WE|].
      destruct orig; [apply andb_true_iff in GWF as [_ Hr]; exact Hr | exact GWF]. }
    assert (GNP_b : guards_no_pending (Some elem :: gsr) = true).
    { cbn [guards_no_pending forallb guard_entry_no_pending] in GNP |- *.
      apply andb_true_iff in GNP as [_ GNPr].
      rewrite H; exact GNPr. }
    assert (WFIT_b : weak_guards_fit (elem :: rest) (Some elem :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      apply andb_true_iff; split; [apply weak_fits_ty_refl|].
      destruct orig; [apply andb_true_iff in WFIT as [_ Hr]; exact Hr | exact WFIT]. }
    assert (GVr : guards_val_ok ga rho h rest_vs gsr).
    { destruct orig; cbn [guards_val_ok] in GV; [destruct GV as [_ Hr]; exact Hr | exact GV]. }
    cbn [guarded_mstate].
    exists ga, rho, false, e, (elem :: rest), (Some elem :: gsr), e', None, None.
    split; [exact WB|]. split; [exact GWF_b|]. split; [exact GNP_b|]. split; [exact WFIT_b|].
    split; [exact TS|]. split; [right; exact GFb|].
    split; [constructor; [exact Hev | exact MR]|].
    split; [cbn; split; [exact Hev | exact GVr]|].
    split; [apply GK_Aborted|].
    eapply heap_wf_same_counters; [| | | | | | exact HWF]; intro x; subst elems;
      cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
           k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
      [rewrite val_pkt_vec, stack_pkt_app |
       rewrite val_ring_out_vec, stack_ring_out_app |
       rewrite val_arena_vec, stack_arena_app |
       rewrite val_ring_own_vec, stack_ring_own_app |
       rewrite val_cap_vec, stack_cap_app |
       rewrite val_locked_vec, stack_locked_app]; cbn; lia.
  - (* CTyWhilePopTrap *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| vg gsr]; try discriminate.
    destruct (guard_flow false ret e (elem :: TVec elem false :: rest) (None :: vg :: gsr) body)
      as [[gs_b |] |] eqn:GFb; try discriminate;
      [pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS _ GFb); discriminate |].
    inversion GF; subst og.
    inversion M as [| vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & _ & HF).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WS1 : forallb (wf_ty e) (elem :: TVec elem false :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    assert (W_loop : forallb (wf_ty e) (TVec elem false :: rest) = true)
      by (cbn [forallb wf_ty]; apply andb_true_iff; auto).
    assert (W1 : weak_guards_fit (elem :: TVec elem false :: rest) (None :: vg :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      destruct vg as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]. }
    assert (W2 : weak_guards_fit (TVec elem true :: rest) (vg :: gsr) = true).
    { cbn [weak_guards_fit] in WFIT |- *.
      destruct vg as [req |]; [destruct req; cbn in WFIT |- *; exact WFIT | exact WFIT]. }
    destruct elems as [| x rest_e]; cbn [madvance guarded_mstate].
    + exists ga, rho, allow_ret, e, (TVec elem true :: rest), (vg :: gsr),
             e, (Some (TVec elem true :: rest)), (Some (vg :: gsr)).
      split; [exact W_loop|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact W2|].
      split; [constructor|]. split; [left; auto|].
      split; [constructor; [exists []; repeat split; auto | exact MR]|].
      split; [exact GV|]. split; [exact HK | exact HWF].
    + inversion HF as [| ? ? Hx Hrest_e]; subst.
      exists ga, rho, false, e, (elem :: TVec elem false :: rest), (None :: vg :: gsr),
             eb, None, None.
      split; [exact WS1|]. split; [cbn; exact GWF|]. split; [cbn; exact GNP|]. split; [exact W1|].
      split; [exact TS|]. split; [right; exact GFb|].
      split; [constructor; [exact Hx | constructor; [exists rest_e; repeat split; [discriminate | exact Hrest_e] | exact MR]]|].
      split.
      * destruct vg as [req |]; cbn [guards_val_ok] in GV |- *; [| exact GV].
        destruct GV as [Hv Hr]; split; [eapply val_has_type_vec_tail; exact Hv | exact Hr].
      * split; [apply GK_Aborted|].
        eapply heap_wf_same_counters; [| | | | | | exact HWF]; intro id;
          cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
               k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
          [rewrite !val_pkt_vec | rewrite !val_ring_out_vec | rewrite !val_arena_vec |
           rewrite !val_ring_own_vec | rewrite !val_cap_vec | rewrite !val_locked_vec];
          cbn; lia.
  - (* CTyRingTryDestroy *)
    destruct GSO as [[Disc _] | GF]; [discriminate|].
    cbn [guard_flow] in GF. destruct gs as [| [] gsr]; try discriminate.
    destruct (guard_flow allow_ret ret e (TRingSpent :: rest) (None :: gsr) s_ok) as [og1 |] eqn:GF1;
      [| destruct (guard_flow allow_ret ret e (TRing r :: rest) (None :: gsr) s_busy); discriminate].
    destruct (guard_flow allow_ret ret e (TRing r :: rest) (None :: gsr) s_busy) as [og2 |] eqn:GF2;
      [| cbn in GF; destruct og1; discriminate].
    inversion M as [| vr ? rest_vs ? HVR MR]; subst.
    destruct HVR as (rid & outc & -> & HRR & HN).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WRG WR].
    assert (WS1 : forallb (wf_ty e) (TRingSpent :: rest) = true) by (cbn; exact WR).
    assert (WS2 : forallb (wf_ty e) (TRing r :: rest) = true)
      by (cbn [forallb wf_ty]; apply andb_true_iff; auto).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 WS1) as (_ & F1 & _).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 WS2) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    cbn [madvance]; rewrite HN; cbn [guarded_mstate].
    destruct outc as [| outc'].
    + destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
      assert (RLT : rid < length (rings h)) by (apply nth_error_Some; congruence).
      assert (ZOWN : stack_ring_own rest_vs rid = 0 /\ k_ring_own k rid = 0).
      { specialize (HRN rid); cbn [stack_ring_own val_ring_own] in HRN; unfold mhit in HRN.
        rewrite Nat.eqb_refl in HRN. destruct (Nat.ltb_spec rid (length (rings h))); lia. }
      destruct ZOWN as [ZO_s ZO_k].
      assert (ZOUT : stack_ring_out rest_vs rid = 0 /\ k_ring_out k rid = 0).
      { specialize (HRO rid); rewrite HN in HRO; cbn in HRO; lia. }
      destruct ZOUT as [ZRO_s ZRO_k].
      exists ga, rho, allow_ret, e, (TRingSpent :: rest), (None :: gsr), e1, o1, og1.
      split; [exact WS1|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
      split; [exact TS1|]. split; [right; exact GF1|].
      split; [constructor; [exists rid; reflexivity | eapply ctx_matches_kill_ring; eassumption]|].
      split; [cbn [guards_val_ok] in GV |- *; eapply guards_val_ok_kill_ring; eassumption|].
      split.
      * eapply guarded_k_kill_ring; [exact ZO_k | exact ZRO_k|].
        eapply guarded_k_join_left; [exact FE | exact H | exact GF | | | | | | exact HK].
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 gs2 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS2 | exact GF2 | exact WFIT | exact GNP].
      * constructor; cbn; auto.
        -- intro r0; cbn; rewrite length_update_nth.
           exact (ledger_retire_step (stack_ring_own rest_vs) (k_ring_own k)
                    (count_uses (retired_rings h)) (length (rings h)) rid r0 (HRN r0)).
        -- intro r0. destruct (Nat.eq_dec rid r0) as [-> | NE].
           ++ rewrite nth_error_update_eq by exact RLT; lia.
           ++ rewrite nth_error_update_neq by exact NE. exact (HRO r0).
        -- intros g0 cls E.
           destruct (HGC _ _ E) as (tys & Hgt & HF2).
           exists tys; split; [exact Hgt|].
           eapply ga_cells_preserve; [apply Nat.le_refl | auto | | exact HF2].
           intros gx ts Ex; exists ts; split; auto.
    + exists ga, rho, allow_ret, e, (TRing r :: rest), (None :: gsr), e2, o2, og2.
      split; [exact WS2|]. split; [exact GWF|]. split; [exact GNP|]. split; [exact WFIT|].
      split; [exact TS2|]. split; [right; exact GF2|].
      split; [constructor; [exists rid, (S outc'); auto | exact MR]|].
      split; [exact GV|].
      split.
      * eapply guarded_k_join_right; [exact FE | exact H | exact GF | | | | | | exact HK].
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intro E; subst; eapply guard_flow_none_agree; eassumption.
        -- intros g1 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g2 E; subst; eapply guard_flow_some_agree; eassumption.
        -- intros g1 gs1 E1 E2; subst; eapply guard_flow_out_weak_fits; [exact TS1 | exact GF1 | exact WFIT | exact GNP].
      * exact HWF.
Qed.

(** End-to-end multi-step reachability theorem for [guarded_mstate]:
    every state reachable from a [check_prog]-accepted program satisfies
    [guarded_mstate]. *)
Theorem core_guarded_reachable p st :
  check_prog p = true ->
  mreaches (minitial p) st ->
  guarded_mstate (ret_ty p) st.
Proof.
  intros CP R. induction R as [| x y _ IH STEP]; [| eapply core_guard_preservation; eassumption].
  apply check_prog_spec in CP as [TP SC].
  unfold storage_checked in SC.
  destruct (guard_flow true (ret_ty p) empty_env [] [] (body p)) as [og |] eqn:GF; try discriminate.
  inversion TP as [e' TS _ | e' g' TS VR]; cbn [minitial guarded_mstate].
  - pose proof (guard_flow_none_agree _ _ _ _ _ _ _ TS _ GF) as ->.
    exists [], empty_val, true, empty_env, [], [], e', None, None.
    split; [reflexivity|]. split; [reflexivity|]. split; [reflexivity|]. split; [reflexivity|].
    split; [exact TS|]. split; [right; exact GF|].
    split; [constructor|]. split; [exact I|].
    split; [constructor | exact initial_heap_wf].
  - destruct (guard_flow_some_agree _ _ _ _ _ _ _ _ TS _ GF) as [gs' ->].
    exists [], empty_val, true, empty_env, [], [], e', (Some g'), (Some gs').
    split; [reflexivity|]. split; [reflexivity|]. split; [reflexivity|]. split; [reflexivity|].
    split; [exact TS|]. split; [right; exact GF|].
    split; [constructor|]. split; [exact I|].
    split; [now constructor | exact initial_heap_wf].
Qed.

(** Reachable observable-point storage soundness corollary:
    at every reachable running state of a [check_prog]-accepted program,
    there exist well-formed runtime typing and storage-guard contexts such that
    every stack value satisfies its type ([ctx_matches]) and every guarded
    storage slot satisfies its fixed storage type ([guards_val_ok]). *)
Corollary core_reachable_observable_storage_sound p s k vs h :
  check_prog p = true ->
  mreaches (minitial p) (MRunning s k vs h) ->
  exists ga rho e g gs,
    forallb (wf_ty e) g = true /\
    guards_wf e gs = true /\
    guards_no_pending gs = true /\
    ctx_matches ga rho h vs g /\
    guards_val_ok ga rho h vs gs.
Proof.
  intros CP R.
  destruct (core_guarded_reachable p _ CP R)
    as (ga & rho & ar & e & g & gs & e_out & out & og & W & GWF & GNP & _ & _ & _ & M & GV & _ & _).
  exists ga, rho, e, g, gs. repeat split; assumption.
Qed.

Print Assumptions core_guard_preservation.
Print Assumptions core_guarded_reachable.
Print Assumptions core_reachable_observable_storage_sound.



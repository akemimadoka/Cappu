From Coq Require Import List Arith.PeanoNat Bool Lia.
From ResourceCore Require Export CoreLemmas.
Import ListNotations.

Record valuation := Val {
  v_reg : nat -> nat;
  v_ring : nat -> nat;
  v_frame : nat -> nat;
  v_step : nat -> nat
}.

Definition empty_val : valuation :=
  Val (fun _ => 0) (fun _ => 0) (fun _ => 0) (fun _ => 0).

Definition upd_reg (rho : valuation) (k v : nat) : valuation :=
  Val (fun x => if x =? k then v else v_reg rho x)
      (v_ring rho) (v_frame rho) (v_step rho).

Definition upd_ring (rho : valuation) (k v : nat) : valuation :=
  Val (v_reg rho)
      (fun x => if x =? k then v else v_ring rho x)
      (v_frame rho) (v_step rho).

Definition upd_frame (rho : valuation) (k v : nat) : valuation :=
  Val (v_reg rho) (v_ring rho)
      (fun x => if x =? k then v else v_frame rho x)
      (v_step rho).

Definition upd_step (rho : valuation) (k v : nat) : valuation :=
  Val (v_reg rho) (v_ring rho) (v_frame rho)
      (fun x => if x =? k then v else v_step rho x).

Definition g_store := list (list cty).

Fixpoint val_has_type (ga : g_store) (rho : valuation) (h : mheap)
                      (v : mval) (t : cty) {struct t} : Prop :=
  match t with
  | TUnit => v = VUnit
  | TInt => exists n, v = VInt n
  | TRef f_s a =>
      borrowable a = true /\
      exists fid v_snap,
        v = VRef fid /\ v_frame rho f_s = fid /\
        nth_error (frames h) fid = Some (Some v_snap) /\
        val_has_type ga rho h v_snap a
  | TBorrowed f_s a =>
      borrowable a = true /\
      exists fid orig,
        v = VBorrowed fid orig /\ v_frame rho f_s = fid /\
        nth_error (frames h) fid = Some (Some orig) /\
        val_has_type ga rho h orig a
  | TArena r_s locked =>
      exists gid cells,
        v = VArena gid (negb locked) /\ v_reg rho r_s = gid /\
        nth_error (arenas h) gid = Some (Some cells)
  | TRegionCap r_s =>
      exists gid cells,
        v = VRegionCap gid /\ v_reg rho r_s = gid /\
        nth_error (arenas h) gid = Some (Some cells)
  | TPtr r_s a =>
      region_storable a = true /\
      exists gid ofs tys,
        v = VPtr gid ofs /\ v_reg rho r_s = gid /\
        nth_error ga gid = Some tys /\ nth_error tys ofs = Some a
  | TRing r_s =>
      exists rid outc,
        v = VRing rid true /\ v_ring rho r_s = rid /\
        nth_error (rings h) rid = Some (RingEntry true outc)
  | TRingSpent =>
      exists rid, v = VRing rid false
  | TPkt r_s st =>
      exists tid rid live csum,
        v = VPkt tid rid live csum /\ v_ring rho r_s = rid /\
        match st with
        | PSLive req_c =>
            live = true /\ (req_c = true -> csum = true) /\
            exists outc, nth_error (rings h) rid = Some (RingEntry true outc)
        | PSSpent => live = false
        | PSPending s_id req_c =>
            exists dstep sent,
              v_step rho s_id = dstep /\
              nth_error (outcomes h) dstep = Some sent /\
              if sent then live = false
              else (live = true /\ (req_c = true -> csum = true) /\
                    exists outc, nth_error (rings h) rid = Some (RingEntry true outc))
        end
  | TRes s_id =>
      exists dstep sent,
        v = VRes dstep sent /\ v_step rho s_id = dstep /\
        nth_error (outcomes h) dstep = Some sent
  | TAbsent => v = VNone
  | TPresent a => exists w, v = VSome w /\ val_has_type ga rho h w a
  | TOptional a => v = VNone \/ exists w, v = VSome w /\ val_has_type ga rho h w a
  | TVec a ke =>
      exists elems,
        v = VVec elems /\ (ke = true -> elems = []) /\
        Forall (fun w => val_has_type ga rho h w a) elems
  end.

Definition ctx_matches (ga : g_store) (rho : valuation) (h : mheap) :=
  Forall2 (val_has_type ga rho h).

(** Droppable values hold zero linear tickets, arenas, rings, or region caps. *)
Lemma droppable_zero ga rho h v t :
  val_has_type ga rho h v t -> droppable t = true ->
  (forall i, val_pkt v i = 0) /\
  (forall r, val_ring_out v r = 0) /\
  (forall g, val_arena v g = 0) /\
  (forall r, val_ring_own v r = 0) /\
  (forall g, val_cap v g = 0) /\
  (forall g, val_locked v g = 0).
Proof.
  revert v. induction t; cbn; intros v H D; try discriminate.
  - subst; repeat split; reflexivity.
  - destruct H as [n ->]; repeat split; reflexivity.
  - destruct H as [_ (fr_id & _ & -> & _)]; repeat split; reflexivity.
  - destruct H as [_ (gid & ofs & _ & -> & _)]; repeat split; reflexivity.
  - destruct H as [rid ->]; repeat split; reflexivity.
  - destruct st; try discriminate.
    destruct H as (tid & rid & live & csum & -> & _ & ->);
      repeat split; reflexivity.
  - destruct H as (dstep & sent & -> & _); repeat split; reflexivity.
  - subst; repeat split; reflexivity.
  - destruct H as (w & -> & Hw). apply (IHt w Hw D).
  - destruct H as [-> | (w & -> & Hw)].
    + repeat split; reflexivity.
    + apply (IHt w Hw D).
  - destruct H as (elems & -> & _ & HF).
    assert (ZL : forall ws, Forall (fun w => val_has_type ga rho h w t) ws ->
                 (forall i, stack_pkt ws i = 0) /\
                 (forall r, stack_ring_out ws r = 0) /\
                 (forall g, stack_arena ws g = 0) /\
                 (forall r, stack_ring_own ws r = 0) /\
                 (forall g, stack_cap ws g = 0) /\
                 (forall g, stack_locked ws g = 0)).
    { intros ws Hws. induction Hws as [|w rest Hw _ IHw].
      - repeat split; reflexivity.
      - destruct (IHt w Hw D) as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
        destruct IHw as (R1 & R2 & R3 & R4 & R5 & R6).
        repeat split; intro x; cbn;
          [rewrite Z1, R1 | rewrite Z2, R2 | rewrite Z3, R3 |
           rewrite Z4, R4 | rewrite Z5, R5 | rewrite Z6, R6]; reflexivity. }
    destruct (ZL elems HF) as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    repeat split; intro x;
      [rewrite val_pkt_vec | rewrite val_ring_out_vec | rewrite val_arena_vec |
       rewrite val_ring_own_vec | rewrite val_cap_vec | rewrite val_locked_vec]; auto.
Qed.

Lemma droppable_ctx_zero ga rho h vs g :
  ctx_matches ga rho h vs g -> forallb droppable g = true ->
  (forall i, stack_pkt vs i = 0) /\
  (forall r, stack_ring_out vs r = 0) /\
  (forall x, stack_arena vs x = 0) /\
  (forall r, stack_ring_own vs r = 0) /\
  (forall x, stack_cap vs x = 0) /\
  (forall x, stack_locked vs x = 0).
Proof.
  induction 1 as [|v t vs' g' Hvt _ IH]; intros D.
  - repeat split; reflexivity.
  - cbn in D. apply andb_true_iff in D as [Dt Dg].
    destruct (droppable_zero _ _ _ _ _ Hvt Dt) as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    destruct (IH Dg) as (R1 & R2 & R3 & R4 & R5 & R6).
    repeat split; intro k; cbn;
      [rewrite Z1, R1 | rewrite Z2, R2 | rewrite Z3, R3 |
       rewrite Z4, R4 | rewrite Z5, R5 | rewrite Z6, R6]; reflexivity.
Qed.

(** Soundness of type join, widening, and call-step resolution. *)
Lemma join_ty_left ga rho h v a b c :
  val_has_type ga rho h v a -> join_ty a b = Some c -> val_has_type ga rho h v c.
Proof.
  revert v b c.
  induction a; intros v b c H J;
    try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
         [apply cty_eqb_spec in E; inversion J; subst; exact H | discriminate]).
  - (* TPkt *)
    destruct st as [c1| |];
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; exact H | discriminate]).
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; exact H | discriminate]).
    destruct st as [c2| |];
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; exact H | discriminate]).
    cbn in J. destruct (ring =? ring0); try discriminate.
    inversion J; subst; cbn in *.
    destruct H as (tid & rid & live & csum & -> & HR & HL & HC & HO).
    exists tid, rid, live, csum. repeat split; auto.
    intros C12. apply andb_true_iff in C12 as [C1 _]. auto.
  - (* TAbsent *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; exact H | discriminate]);
      cbn in J; inversion J; subst; cbn in *; auto.
  - (* TPresent *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; exact H | discriminate]);
      cbn in J.
    + inversion J; subst; cbn; right; exact H.
    + destruct (join_ty a b) as [z|] eqn:JZ; try discriminate.
      inversion J; subst; cbn in *.
      destruct H as (w & -> & Hw). exists w; split; [reflexivity | eapply IHa; eassumption].
    + destruct (join_ty a b) as [z|] eqn:JZ; try discriminate.
      inversion J; subst; cbn in *.
      destruct H as (w & -> & Hw). right; exists w; split; [reflexivity | eapply IHa; eassumption].
  - (* TOptional *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; exact H | discriminate]);
      cbn in J.
    + inversion J; subst; exact H.
    + destruct (join_ty a b) as [z|] eqn:JZ; try discriminate.
      inversion J; subst; cbn in *.
      destruct H as [-> | (w & -> & Hw)]; [left; reflexivity|].
      right; exists w; split; [reflexivity | eapply IHa; eassumption].
    + destruct (join_ty a b) as [z|] eqn:JZ; try discriminate.
      inversion J; subst; cbn in *.
      destruct H as [-> | (w & -> & Hw)]; [left; reflexivity|].
      right; exists w; split; [reflexivity | eapply IHa; eassumption].
  - (* TVec *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; exact H | discriminate]).
    cbn - [cty_eqb] in J. destruct (cty_eqb a b) eqn:E; try discriminate.
    inversion J; subst; cbn in *.
    destruct H as (elems & -> & HK & HF).
    exists elems; repeat split; auto.
    intros K12. apply andb_true_iff in K12 as [K1 _]. auto.
Qed.

Lemma join_ty_right ga rho h v a b c :
  val_has_type ga rho h v b -> join_ty a b = Some c -> val_has_type ga rho h v c.
Proof.
  revert v b c.
  induction a; intros v b c H J;
    try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
         [apply cty_eqb_spec in E; inversion J; subst; congruence | discriminate]).
  - (* TPkt *)
    destruct st as [c1| |];
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; congruence | discriminate]).
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; congruence | discriminate]).
    destruct st as [c2| |];
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; congruence | discriminate]).
    cbn in J. destruct (ring =? ring0) eqn:R; try discriminate.
    apply Nat.eqb_eq in R; subst. inversion J; subst; cbn in *.
    destruct H as (tid & rid & live & csum & -> & HR & HL & HC & HO).
    exists tid, rid, live, csum. repeat split; auto.
    intros C12. apply andb_true_iff in C12 as [_ C2]. auto.
  - (* TAbsent *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; congruence | discriminate]);
      cbn in J; inversion J; subst; cbn in *; auto.
  - (* TPresent *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; congruence | discriminate]);
      cbn in J.
    + inversion J; subst; cbn; left; exact H.
    + destruct (join_ty a b) as [z|] eqn:JZ; try discriminate.
      inversion J; subst; cbn in *.
      destruct H as (w & -> & Hw). exists w; split; [reflexivity | eapply IHa; eassumption].
    + destruct (join_ty a b) as [z|] eqn:JZ; try discriminate.
      inversion J; subst; cbn in *.
      destruct H as [-> | (w & -> & Hw)]; [left; reflexivity|].
      right; exists w; split; [reflexivity | eapply IHa; eassumption].
  - (* TOptional *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; congruence | discriminate]);
      cbn in J.
    + inversion J; subst; cbn; left; exact H.
    + destruct (join_ty a b) as [z|] eqn:JZ; try discriminate.
      inversion J; subst; cbn in *.
      destruct H as (w & -> & Hw). right; exists w; split; [reflexivity | eapply IHa; eassumption].
    + destruct (join_ty a b) as [z|] eqn:JZ; try discriminate.
      inversion J; subst; cbn in *.
      destruct H as [-> | (w & -> & Hw)]; [left; reflexivity|].
      right; exists w; split; [reflexivity | eapply IHa; eassumption].
  - (* TVec *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [apply cty_eqb_spec in E; inversion J; subst; congruence | discriminate]).
    cbn - [cty_eqb] in J. destruct (cty_eqb a b) eqn:E; try discriminate.
    apply cty_eqb_spec in E; subst. inversion J; subst; cbn in *.
    destruct H as (elems & -> & HK & HF).
    exists elems; repeat split; auto.
    intros K12. apply andb_true_iff in K12 as [_ K2]. auto.
Qed.

Lemma fits_ty_sound ga rho h v a expected :
  val_has_type ga rho h v a -> fits_ty a expected = true ->
  val_has_type ga rho h v expected.
Proof.
  unfold fits_ty. intros H F.
  destruct (join_ty a expected) as [j|] eqn:J; try discriminate.
  apply cty_eqb_spec in F; subst. eapply join_ty_left; eassumption.
Qed.

Lemma join_ctx_left ga rho h vs g1 g2 g :
  ctx_matches ga rho h vs g1 -> join_ctx g1 g2 = Some g -> ctx_matches ga rho h vs g.
Proof.
  intros M. revert g2 g. induction M; destruct g2 as [|b r2]; cbn; intros g J;
    try discriminate.
  - inversion J; constructor.
  - destruct (join_ty y b) as [c|] eqn:JC; try discriminate.
    destruct (join_ctx l' r2) as [rc|] eqn:JR; try discriminate.
    inversion J; subst. constructor; [eapply join_ty_left; eassumption | eapply IHM; exact JR].
Qed.

Lemma join_ctx_right ga rho h vs g1 g2 g :
  ctx_matches ga rho h vs g2 -> join_ctx g1 g2 = Some g -> ctx_matches ga rho h vs g.
Proof.
  intros M. revert g1 g. induction M; destruct g1 as [|a r1]; cbn; intros g J;
    try discriminate.
  - inversion J; constructor.
  - destruct (join_ty a y) as [c|] eqn:JC; try discriminate.
    destruct (join_ctx r1 l') as [rc|] eqn:JR; try discriminate.
    inversion J; subst. constructor; [eapply join_ty_right; eassumption | eapply IHM; exact JR].
Qed.

Lemma resolve_ty_sound ga rho h step dstep sent v t :
  v_step rho step = dstep ->
  nth_error (outcomes h) dstep = Some sent ->
  val_has_type ga rho h v t ->
  val_has_type ga rho h v (resolve_ty step sent t).
Proof.
  intros HS HO. revert v. induction t; cbn; intros v H; auto.
  - destruct st as [| |s_id req_c]; cbn in *; auto.
    destruct (s_id =? step) eqn:E; cbn; [|exact H].
    apply Nat.eqb_eq in E; subst s_id.
    destruct H as (tid & rid & live & csum & -> & HR & dstep0 & sent0 & HS0 & HO0 & HP).
    assert (dstep0 = dstep) by congruence; subst dstep0.
    assert (sent0 = sent) by congruence; subst sent0.
    destruct sent; cbn; exists tid, rid, live, csum; auto.
  - destruct H as (w & -> & Hw). exists w; auto.
  - destruct H as [-> | (w & -> & Hw)]; [left; reflexivity | right; exists w; auto].
  - destruct H as (elems & -> & HK & HF).
    exists elems; repeat split; auto.
    eapply Forall_impl; [|exact HF]. intros w Hw; auto.
Qed.

Lemma resolve_ctx_sound ga rho h step dstep sent vs g :
  v_step rho step = dstep ->
  nth_error (outcomes h) dstep = Some sent ->
  ctx_matches ga rho h vs g ->
  ctx_matches ga rho h vs (map (resolve_ty step sent) g).
Proof.
  intros HS HO M. induction M; cbn; constructor; auto.
  eapply resolve_ty_sound; eassumption.
Qed.

(** Heap-independence for RegionStorable types and monotonicity lemmas. *)
Lemma storable_heap_indep ga rho h1 h2 v t :
  region_storable t = true ->
  val_has_type ga rho h1 v t -> val_has_type ga rho h2 v t.
Proof.
  revert v. induction t; cbn; intros v S H; try discriminate; auto.
  - destruct H as (w & -> & Hw). exists w; split; [reflexivity | eauto].
  - destruct H as [-> | (w & -> & Hw)]; [left; reflexivity | right; exists w; eauto].
Qed.

Lemma borrowable_only_outcomes ga1 ga2 rho h1 h2 v t :
  borrowable t = true ->
  (forall gid tys, nth_error ga1 gid = Some tys -> nth_error ga2 gid = Some tys) ->
  (forall d b, nth_error (outcomes h1) d = Some b -> nth_error (outcomes h2) d = Some b) ->
  val_has_type ga1 rho h1 v t -> val_has_type ga2 rho h2 v t.
Proof.
  intros B Hga Hout. revert v. induction t; cbn in *; intros v H; try discriminate; auto.
  - destruct H as (ST & gid & ofs & tys & -> & HR & HG & HT).
    split; [exact ST|]. exists gid, ofs, tys. repeat split; auto.
  - destruct H as (d & s & -> & HS & HO).
    exists d, s; repeat split; auto.
  - destruct H as (w & -> & Hw). exists w; split; [reflexivity | auto].
  - destruct H as [-> | (w & -> & Hw)]; [left; reflexivity | right; exists w; auto].
Qed.

Definition val_agree (e : st_env) (r1 r2 : valuation) : Prop :=
  (forall r, r < st_reg e -> v_reg r1 r = v_reg r2 r) /\
  (forall r, r < st_ring e -> v_ring r1 r = v_ring r2 r) /\
  (forall f, f < st_frame e -> v_frame r1 f = v_frame r2 f) /\
  (forall s, s < st_step e -> v_step r1 s = v_step r2 s).

Lemma val_has_type_ext e ga1 ga2 r1 r2 h v t :
  wf_ty e t = true ->
  val_agree e r1 r2 ->
  (forall gid tys, nth_error ga1 gid = Some tys -> nth_error ga2 gid = Some tys) ->
  val_has_type ga1 r1 h v t -> val_has_type ga2 r2 h v t.
Proof.
  intros W [AR [ARN [AF AS]]] Hga. revert v.
  induction t; cbn in *; intros v H; auto.
  - apply andb_true_iff in W as [WF WA]. apply Nat.ltb_lt in WF.
    destruct H as (BA & fr_id & vsnap & -> & HF & HN & HV).
    split; [exact BA|]. exists fr_id, vsnap.
    rewrite <- (AF _ WF). repeat split; auto.
  - apply andb_true_iff in W as [WF WA]. apply Nat.ltb_lt in WF.
    destruct H as (BA & fr_id & orig_v & -> & HF & HN & HV).
    split; [exact BA|]. exists fr_id, orig_v.
    rewrite <- (AF _ WF). repeat split; auto.
  - apply Nat.ltb_lt in W.
    destruct H as (gid & cells & -> & HR & HN).
    exists gid, cells. rewrite <- (AR _ W). auto.
  - apply Nat.ltb_lt in W.
    destruct H as (gid & cells & -> & HR & HN).
    exists gid, cells. rewrite <- (AR _ W). auto.
  - apply andb_true_iff in W as [WR _]. apply Nat.ltb_lt in WR.
    destruct H as (ST & gid & ofs & tys & -> & HR & HG & HT).
    split; [exact ST|]. exists gid, ofs, tys.
    rewrite <- (AR _ WR). repeat split; auto.
  - apply Nat.ltb_lt in W.
    destruct H as (rid & outc & -> & HR & HN).
    exists rid, outc. rewrite <- (ARN _ W). auto.
  - destruct st as [req_c | | s_id req_c].
    + apply Nat.ltb_lt in W.
      destruct H as (tid & rid & lv & cs & -> & HR & P).
      exists tid, rid, lv, cs. rewrite <- (ARN _ W). auto.
    + apply Nat.ltb_lt in W.
      destruct H as (tid & rid & lv & cs & -> & HR & P).
      exists tid, rid, lv, cs. rewrite <- (ARN _ W). auto.
    + apply andb_true_iff in W as [WR WS].
      apply Nat.ltb_lt in WR. apply Nat.ltb_lt in WS.
      destruct H as (tid & rid & lv & cs & -> & HR & dstep & sent & HS & HO & P).
      exists tid, rid, lv, cs. rewrite <- (ARN _ WR).
      split; [reflexivity|]. split; [exact HR|].
      exists dstep, sent. rewrite <- (AS _ WS). auto.
  - apply Nat.ltb_lt in W.
    destruct H as (dstep & sent & -> & HS & HO).
    exists dstep, sent. rewrite <- (AS _ W). auto.
  - destruct H as (w & -> & Hw). exists w; auto.
  - destruct H as [-> | (w & -> & Hw)]; [left; reflexivity | right; exists w; auto].
  - destruct H as (elems & -> & HK & HF).
    exists elems; repeat split; auto.
    eapply Forall_impl; [|exact HF]. intros w Hw; auto.
Qed.

(** Generic heap growth preservation (no live arena, ring, or frame killed). *)
Definition heap_grows (ga1 ga2 : g_store) (h1 h2 : mheap) : Prop :=
  (forall gid tys, nth_error ga1 gid = Some tys ->
     exists tys', nth_error ga2 gid = Some tys' /\
       forall ofs a, nth_error tys ofs = Some a -> nth_error tys' ofs = Some a) /\
  (forall gid cells, nth_error (arenas h1) gid = Some (Some cells) ->
     exists cells', nth_error (arenas h2) gid = Some (Some cells')) /\
  (forall rid outc, nth_error (rings h1) rid = Some (RingEntry true outc) ->
     exists outc', nth_error (rings h2) rid = Some (RingEntry true outc')) /\
  (forall fid v, nth_error (frames h1) fid = Some (Some v) ->
     nth_error (frames h2) fid = Some (Some v)) /\
  (forall d b, nth_error (outcomes h1) d = Some b ->
     nth_error (outcomes h2) d = Some b).

Lemma val_has_type_grow ga1 ga2 rho h1 h2 v t :
  heap_grows ga1 ga2 h1 h2 ->
  val_has_type ga1 rho h1 v t -> val_has_type ga2 rho h2 v t.
Proof.
  intros (Hga & Har & Hrn & Hfr & Hout). revert v.
  induction t; cbn; intros v H; auto.
  - destruct H as (BA & fr_id & vsnap & -> & HF & HN & HV).
    split; [exact BA|]. exists fr_id, vsnap. repeat split; auto.
  - destruct H as (BA & fr_id & orig_v & -> & HF & HN & HV).
    split; [exact BA|]. exists fr_id, orig_v. repeat split; auto.
  - destruct H as (gid & cells & -> & HR & HN).
    destruct (Har _ _ HN) as [cells' HN'].
    exists gid, cells'; auto.
  - destruct H as (gid & cells & -> & HR & HN).
    destruct (Har _ _ HN) as [cells' HN'].
    exists gid, cells'; auto.
  - destruct H as (ST & gid & ofs & tys & -> & HR & HG & HT).
    destruct (Hga _ _ HG) as (tys' & HG' & HT').
    split; [exact ST|]. exists gid, ofs, tys'; repeat split; auto.
  - destruct H as (rid & outc & -> & HR & HN).
    destruct (Hrn _ _ HN) as [outc' HN'].
    exists rid, outc'; auto.
  - destruct st as [req_c | | s_id req_c].
    + destruct H as (tid & rid & lv & cs & -> & HR & HL & HC & outc & HN).
      destruct (Hrn _ _ HN) as [outc' HN'].
      exists tid, rid, lv, cs; repeat split; auto. exists outc'; exact HN'.
    + exact H.
    + destruct H as (tid & rid & lv & cs & -> & HR & dstep & sent & HS & HO & P).
      exists tid, rid, lv, cs; split; [reflexivity|]; split; [exact HR|].
      exists dstep, sent; split; [exact HS|]; split; [now apply Hout|].
      destruct sent; [exact P|].
      destruct P as (HL & HC & outc & HN).
      destruct (Hrn _ _ HN) as [outc' HN'].
      repeat split; auto. exists outc'; exact HN'.
  - destruct H as (dstep & sent & -> & HS & HO).
    exists dstep, sent; repeat split; auto.
  - destruct H as (w & -> & Hw). exists w; auto.
  - destruct H as [-> | (w & -> & Hw)]; [left; reflexivity | right; exists w; auto].
  - destruct H as (elems & -> & HK & HF).
    exists elems; repeat split; auto.
    eapply Forall_impl; [|exact HF]. intros w Hw; auto.
Qed.

(** Targeted retirement lemmas for ArenaReset/Destroy, RingTryDestroy, and KEndBorrow. *)
Lemma val_has_type_kill_arena ga rho h gid_dead extra_ar extra_ga v t :
  val_arena v gid_dead = 0 ->
  val_cap v gid_dead = 0 ->
  val_has_type ga rho h v t ->
  val_has_type (ga ++ extra_ga) rho
    (Heap (next_pkt h) (retired_pkts h)
          (update_nth gid_dead None (arenas h) ++ extra_ar)
          (gid_dead :: retired_arenas h) (rings h) (retired_rings h)
          (frames h) (outcomes h)) v t.
Proof.
  assert (Hga : forall g tys, nth_error ga g = Some tys ->
                nth_error (ga ++ extra_ga) g = Some tys).
  { intros g tys E. rewrite nth_error_app1; [exact E | apply nth_error_Some; congruence]. }
  revert v. induction t; cbn; intros v ZA ZC H; auto.
  - destruct H as (BA & fr_id & vsnap & -> & HF & HN & HV).
    split; [exact BA|]. exists fr_id, vsnap; repeat split; auto.
    eapply borrowable_only_outcomes; [exact BA | | | exact HV]; cbn; auto.
  - destruct H as (BA & fr_id & orig_v & -> & HF & HN & HV).
    split; [exact BA|]. exists fr_id, orig_v; repeat split; auto.
  - destruct H as (gid & cells & -> & HR & HN).
    cbn in ZA. unfold mhit in ZA. destruct (gid =? gid_dead) eqn:E; [discriminate|].
    apply Nat.eqb_neq in E.
    assert (LT : gid < length (update_nth gid_dead None (arenas h))).
    { rewrite length_update_nth. apply nth_error_Some; congruence. }
    exists gid, cells; repeat split; auto.
    rewrite nth_error_app1 by exact LT.
    rewrite nth_error_update_neq by lia. exact HN.
  - destruct H as (gid & cells & -> & HR & HN).
    cbn in ZC. unfold mhit in ZC. destruct (gid =? gid_dead) eqn:E; [discriminate|].
    apply Nat.eqb_neq in E.
    assert (LT : gid < length (update_nth gid_dead None (arenas h))).
    { rewrite length_update_nth. apply nth_error_Some; congruence. }
    exists gid, cells; repeat split; auto.
    rewrite nth_error_app1 by exact LT.
    rewrite nth_error_update_neq by lia. exact HN.
  - destruct H as (ST & gid & ofs & tys & -> & HR & HG & HT).
    split; [exact ST|]. exists gid, ofs, tys; repeat split; auto.
  - destruct H as (w & -> & Hw). cbn in ZA, ZC. exists w; split; [reflexivity | apply IHt; auto].
  - destruct H as [-> | (w & -> & Hw)]; [left; reflexivity | cbn in ZA, ZC; right; exists w; split; [reflexivity | apply IHt; auto]].
  - destruct H as (elems & -> & HK & HF).
    rewrite val_arena_vec in ZA. rewrite val_cap_vec in ZC.
    exists elems; repeat split; auto.
    clear HK. induction HF as [|w rest Hw _ IHw]; constructor.
    + cbn in ZA, ZC. apply IHt; [lia | lia | exact Hw].
    + cbn in ZA, ZC. apply IHw; lia.
Qed.

Lemma val_has_type_kill_ring ga rho h rid_dead v t :
  val_ring_own v rid_dead = 0 ->
  val_ring_out v rid_dead = 0 ->
  val_has_type ga rho h v t ->
  val_has_type ga rho
    (Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
          (update_nth rid_dead (RingEntry false 0) (rings h))
          (rid_dead :: retired_rings h) (frames h) (outcomes h)) v t.
Proof.
  revert v. induction t; cbn; intros v ZOWN ZOUT H; auto.
  - destruct H as (BA & fr_id & vsnap & -> & HF & HN & HV).
    split; [exact BA|]. exists fr_id, vsnap; repeat split; auto.
    eapply borrowable_only_outcomes; [exact BA | | | exact HV]; cbn; auto.
  - destruct H as (BA & fr_id & orig_v & -> & HF & HN & HV).
    split; [exact BA|]. exists fr_id, orig_v; repeat split; auto.
  - destruct H as (rid & outc & -> & HR & HN).
    cbn in ZOWN. unfold mhit in ZOWN.
    destruct (rid =? rid_dead) eqn:E; [discriminate|].
    apply Nat.eqb_neq in E.
    exists rid, outc; repeat split; auto.
    rewrite nth_error_update_neq by lia. exact HN.
  - destruct st as [req_c | | s_id req_c].
    + destruct H as (tid & rid & lv & cs & -> & HR & -> & HC & outc & HN).
      cbn in ZOUT. unfold mhit in ZOUT.
      destruct (rid =? rid_dead) eqn:E; [discriminate|].
      apply Nat.eqb_neq in E.
      exists tid, rid, true, cs; repeat split; auto.
      exists outc. rewrite nth_error_update_neq by lia. exact HN.
    + exact H.
    + destruct H as (tid & rid & lv & cs & -> & HR & dstep & sent & HS & HO & P).
      exists tid, rid, lv, cs; split; [reflexivity|]; split; [exact HR|].
      exists dstep, sent; split; [exact HS|]; split; [exact HO|].
      destruct sent; [exact P|].
      destruct P as (-> & HC & outc & HN).
      cbn in ZOUT. unfold mhit in ZOUT.
      destruct (rid =? rid_dead) eqn:E; [discriminate|].
      apply Nat.eqb_neq in E.
      repeat split; auto. exists outc.
      rewrite nth_error_update_neq by lia. exact HN.
  - destruct H as (w & -> & Hw). cbn in ZOWN, ZOUT. exists w; split; [reflexivity | apply IHt; auto].
  - destruct H as [-> | (w & -> & Hw)]; [left; reflexivity | cbn in ZOWN, ZOUT; right; exists w; split; [reflexivity | apply IHt; auto]].
  - destruct H as (elems & -> & HK & HF).
    rewrite val_ring_own_vec in ZOWN. rewrite val_ring_out_vec in ZOUT.
    exists elems; repeat split; auto.
    clear HK. induction HF as [|w rest Hw _ IHw]; constructor.
    + cbn in ZOWN, ZOUT. apply IHt; [lia | lia | exact Hw].
    + cbn in ZOWN, ZOUT. apply IHw; lia.
Qed.

Lemma val_has_type_kill_frame ga rho h bound fid_dead v t :
  frame_lt bound t = true ->
  (forall f, f < bound -> v_frame rho f <> fid_dead) ->
  val_has_type ga rho h v t ->
  val_has_type ga rho
    (Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
          (rings h) (retired_rings h)
          (update_nth fid_dead None (frames h)) (outcomes h)) v t.
Proof.
  intros FLT Hneq. revert v. induction t; cbn in *; intros v H; auto.
  - apply andb_true_iff in FLT as [LT FA]. apply Nat.ltb_lt in LT.
    destruct H as (BA & fr_id & vsnap & -> & HF & HN & HV).
    assert (NE : fr_id <> fid_dead) by (pose proof (Hneq _ LT); congruence).
    split; [exact BA|]. exists fr_id, vsnap; repeat split; auto.
    rewrite nth_error_update_neq by lia; exact HN.
  - apply andb_true_iff in FLT as [LT FA]. apply Nat.ltb_lt in LT.
    destruct H as (BA & fr_id & orig_v & -> & HF & HN & HV).
    assert (NE : fr_id <> fid_dead) by (pose proof (Hneq _ LT); congruence).
    split; [exact BA|]. exists fr_id, orig_v; repeat split; auto.
    rewrite nth_error_update_neq by lia; exact HN.
  - destruct H as (w & -> & Hw). exists w; auto.
  - destruct H as [-> | (w & -> & Hw)]; [left; reflexivity | right; exists w; auto].
  - destruct H as (elems & -> & HK & HF).
    exists elems; repeat split; auto.
    eapply Forall_impl; [|exact HF]. intros w Hw; auto.
Qed.

Lemma ctx_matches_ext e ga1 ga2 r1 r2 h vs g :
  forallb (wf_ty e) g = true ->
  val_agree e r1 r2 ->
  (forall gid tys, nth_error ga1 gid = Some tys -> nth_error ga2 gid = Some tys) ->
  ctx_matches ga1 r1 h vs g -> ctx_matches ga2 r2 h vs g.
Proof.
  intros W AG Hga M. revert W. induction M; intros W; [constructor|].
  cbn in W. apply andb_true_iff in W as [W1 W2].
  constructor; [eapply val_has_type_ext; eassumption | exact (IHM W2)].
Qed.

Lemma ctx_matches_grow ga1 ga2 rho h1 h2 vs g :
  heap_grows ga1 ga2 h1 h2 ->
  ctx_matches ga1 rho h1 vs g -> ctx_matches ga2 rho h2 vs g.
Proof.
  intros HG M. induction M; [constructor|].
  constructor; [eapply val_has_type_grow; eassumption | exact IHM].
Qed.

Lemma ctx_matches_kill_arena ga rho h gid_dead extra_ar extra_ga vs g :
  stack_arena vs gid_dead = 0 ->
  stack_cap vs gid_dead = 0 ->
  ctx_matches ga rho h vs g ->
  ctx_matches (ga ++ extra_ga) rho
    (Heap (next_pkt h) (retired_pkts h)
          (update_nth gid_dead None (arenas h) ++ extra_ar)
          (gid_dead :: retired_arenas h) (rings h) (retired_rings h)
          (frames h) (outcomes h)) vs g.
Proof.
  intros ZA ZC M. revert ZA ZC. induction M; intros ZA ZC; [constructor|].
  cbn in ZA, ZC. constructor.
  - apply val_has_type_kill_arena; [lia | lia | assumption].
  - apply IHM; lia.
Qed.

Lemma ctx_matches_kill_ring ga rho h rid_dead vs g :
  stack_ring_own vs rid_dead = 0 ->
  stack_ring_out vs rid_dead = 0 ->
  ctx_matches ga rho h vs g ->
  ctx_matches ga rho
    (Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
          (update_nth rid_dead (RingEntry false 0) (rings h))
          (rid_dead :: retired_rings h) (frames h) (outcomes h)) vs g.
Proof.
  intros ZOWN ZOUT M. revert ZOWN ZOUT. induction M; intros ZOWN ZOUT; [constructor|].
  cbn in ZOWN, ZOUT. constructor.
  - apply val_has_type_kill_ring; [lia | lia | assumption].
  - apply IHM; lia.
Qed.

Lemma ctx_matches_kill_frame ga rho h bound fid_dead vs g :
  forallb (frame_lt bound) g = true ->
  (forall f, f < bound -> v_frame rho f <> fid_dead) ->
  ctx_matches ga rho h vs g ->
  ctx_matches ga rho
    (Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
          (rings h) (retired_rings h)
          (update_nth fid_dead None (frames h)) (outcomes h)) vs g.
Proof.
  intros FLT Hneq M. revert FLT. induction M; intros FLT; [constructor|].
  cbn in FLT. apply andb_true_iff in FLT as [F1 F2].
  constructor; [eapply val_has_type_kill_frame; eassumption | exact (IHM F2)].
Qed.

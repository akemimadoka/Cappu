From Coq Require Import List Arith.PeanoNat Bool Lia.
From ResourceCore Require Export CoreVal.
Import ListNotations.

(** Frame-restored environment helper and storable region bound check. *)
Definition with_frame (f : nat) (e : st_env) : st_env :=
  StEnv (st_reg e) (st_ring e) f (st_step e).

Lemma with_frame_mono f e1 e2 :
  env_le e1 e2 -> env_le (with_frame f e1) (with_frame f e2).
Proof. unfold env_le, with_frame; cbn; lia. Qed.

Fixpoint storable_reg_lt (bound : nat) (t : cty) : bool :=
  match t with
  | TPtr r _ => r <? bound
  | TPresent a | TOptional a => storable_reg_lt bound a
  | _ => true
  end.

Lemma wf_ty_storable_reg_lt e t :
  wf_ty e t = true -> storable_reg_lt (st_reg e) t = true.
Proof.
  induction t; cbn; intros W; auto.
  apply andb_true_iff in W as [WR _]; exact WR.
Qed.

Lemma storable_reg_lt_mono b1 b2 t :
  b1 <= b2 -> storable_reg_lt b1 t = true -> storable_reg_lt b2 t = true.
Proof.
  intros LE. induction t; cbn; intros H; auto.
  apply Nat.ltb_lt in H. apply Nat.ltb_lt; lia.
Qed.

Lemma storable_val_transfer b ga1 ga2 r1 r2 h1 h2 v t :
  region_storable t = true ->
  storable_reg_lt b t = true ->
  (forall r, r < b -> v_reg r1 r = v_reg r2 r) ->
  (forall g ts, nth_error ga1 g = Some ts ->
     exists ts', nth_error ga2 g = Some ts' /\
       forall ofs a, nth_error ts ofs = Some a -> nth_error ts' ofs = Some a) ->
  val_has_type ga1 r1 h1 v t ->
  val_has_type ga2 r2 h2 v t.
Proof.
  intros RS RL Hreg Hga. revert v.
  induction t; cbn in *; intros v HV; try discriminate; auto.
  - apply Nat.ltb_lt in RL.
    destruct HV as (ST & gid & ofs & tys & -> & HR & HG & HT).
    destruct (Hga _ _ HG) as (tys' & HG' & Hsub).
    split; [exact ST|]. exists gid, ofs, tys'.
    rewrite <- (Hreg _ RL). repeat split; auto.
  - destruct HV as (w & -> & Hw). exists w; split; [reflexivity | eauto].
  - destruct HV as [-> | (w & -> & Hw)]; [left; reflexivity | right; exists w; split; [reflexivity | eauto]].
Qed.

(** Global heap, ledger, ghost-region, and borrow-frame invariants. *)
Record heap_wf (ga : g_store) (rho : valuation) (e : st_env)
               (vs : list mval) (k : list kframe) (h : mheap) : Prop := HeapWf {
  hwf_pkts : pkts_balanced vs k h;
  hwf_arenas : arenas_balanced vs k h;
  hwf_rings : rings_balanced vs k h;
  hwf_ring_out :
    forall rid,
      match nth_error (rings h) rid with
      | Some (RingEntry true outc) => outc = stack_ring_out vs rid + k_ring_out k rid
      | Some (RingEntry false outc) =>
          outc = 0 /\ stack_ring_out vs rid + k_ring_out k rid = 0
      | None => stack_ring_out vs rid + k_ring_out k rid = 0
      end;
  hwf_caps :
    forall gid, stack_cap vs gid + k_cap k gid = stack_locked vs gid + k_locked k gid;
  hwf_ga_len : length ga = length (arenas h);
  hwf_ga_cells :
    forall gid cells,
      nth_error (arenas h) gid = Some (Some cells) ->
      exists tys,
        nth_error ga gid = Some tys /\
        Forall2 (fun v t =>
          region_storable t = true /\
          storable_reg_lt (st_reg e) t = true /\
          val_has_type ga rho h v t) cells tys;
  hwf_b_frame :
    forall f, f < st_frame e -> v_frame rho f < length (frames h)
}.

Lemma ga_cells_preserve b1 b2 ga1 ga2 r1 r2 h1 h2 cells tys :
  b1 <= b2 ->
  (forall r, r < b1 -> v_reg r1 r = v_reg r2 r) ->
  (forall g ts, nth_error ga1 g = Some ts ->
     exists ts', nth_error ga2 g = Some ts' /\
       forall ofs a, nth_error ts ofs = Some a -> nth_error ts' ofs = Some a) ->
  Forall2 (fun v t =>
    region_storable t = true /\
    storable_reg_lt b1 t = true /\
    val_has_type ga1 r1 h1 v t) cells tys ->
  Forall2 (fun v t =>
    region_storable t = true /\
    storable_reg_lt b2 t = true /\
    val_has_type ga2 r2 h2 v t) cells tys.
Proof.
  intros LE Hreg Hga HF.
  induction HF as [|v t vs ts (RS & RL & VT) _ IH]; [constructor|].
  constructor; [|exact IH].
  split; [exact RS|].
  split; [eapply storable_reg_lt_mono; eassumption|].
  eapply storable_val_transfer; eassumption.
Qed.

Lemma heap_wf_mono_env ga rho e1 e2 vs k h :
  env_le e1 e2 ->
  st_frame e1 = st_frame e2 ->
  heap_wf ga rho e1 vs k h ->
  heap_wf ga rho e2 vs k h.
Proof.
  intros LE FE [HP HA HR HRO HC HGL HGC HBF].
  assert (RL : st_reg e1 <= st_reg e2) by (unfold env_le in LE; lia).
  constructor; auto.
  - intros gid cells HN.
    destruct (HGC _ _ HN) as (tys & HG & HF2).
    exists tys; split; [exact HG|].
    eapply ga_cells_preserve; [exact RL | auto | | exact HF2].
    intros g ts E; exists ts; split; auto.
  - intros f LF. rewrite <- FE in LF. auto.
Qed.

Lemma heap_wf_same_counters ga rho e vs1 vs2 k1 k2 h :
  (forall i, stack_pkt vs2 i + k_pkt k2 i = stack_pkt vs1 i + k_pkt k1 i) ->
  (forall r, stack_ring_out vs2 r + k_ring_out k2 r = stack_ring_out vs1 r + k_ring_out k1 r) ->
  (forall x, stack_arena vs2 x + k_arena k2 x = stack_arena vs1 x + k_arena k1 x) ->
  (forall r, stack_ring_own vs2 r + k_ring_own k2 r = stack_ring_own vs1 r + k_ring_own k1 r) ->
  (forall x, stack_cap vs2 x + k_cap k2 x = stack_cap vs1 x + k_cap k1 x) ->
  (forall x, stack_locked vs2 x + k_locked k2 x = stack_locked vs1 x + k_locked k1 x) ->
  heap_wf ga rho e vs1 k1 h ->
  heap_wf ga rho e vs2 k2 h.
Proof.
  intros E1 E2 E3 E4 E5 E6 [HP HA HR HRO HC HGL HGC HBF].
  constructor; auto.
  - intro i; specialize (HP i); specialize (E1 i); lia.
  - intro x; specialize (HA x); specialize (E3 x); lia.
  - intro r; specialize (HR r); specialize (E4 r); lia.
  - intro r; specialize (HRO r); specialize (E2 r).
    destruct (nth_error (rings h) r) as [[[] oc]|]; lia.
  - intro x; specialize (HC x); specialize (E5 x); specialize (E6 x); lia.
Qed.

Ltac same_hwf H :=
  eapply heap_wf_same_counters; [| | | | | |exact H]; intro; reflexivity.

(** Continuation typing with subsumption and lexical scope-guard invariants. *)
Inductive typed_k (ret : cty) (ga : g_store) (rho : valuation) (h : mheap)
  : st_env -> bool -> st_env -> option (list cty) -> list kframe -> Prop :=
| TK_Nil e_now e_in g' :
    valid_return e_in ret g' = true ->
    typed_k ret ga rho h e_now true e_in (Some g') []
| TK_NilNone e_now e_in :
    typed_k ret ga rho h e_now true e_in None []
| TK_None e_now ar e1 e2 o k :
    typed_k ret ga rho h e_now ar e2 o k ->
    typed_k ret ga rho h e_now ar e1 None k
| TK_Sub e_now ar e1 e2 g1 g2 k :
    env_le e1 e2 ->
    st_frame e1 = st_frame e2 ->
    (forall ga' rho' h' vs,
       ctx_matches ga' rho' h' vs g1 -> ctx_matches ga' rho' h' vs g2) ->
    typed_k ret ga rho h e_now ar e2 (Some g2) k ->
    typed_k ret ga rho h e_now ar e1 (Some g1) k
| TK_Seq e_now ar e1 g1 s2 e2 o2 k :
    forallb (wf_ty e1) g1 = true ->
    typed_stmt ar ret e1 g1 s2 e2 o2 ->
    typed_k ret ga rho h e_now ar e2 o2 k ->
    typed_k ret ga rho h e_now ar e1 (Some g1) (KSeq s2 :: k)
| TK_Unique e_now ar_outer e_out reg gid rest' k :
    reg < st_reg e_now ->
    v_reg rho reg = gid ->
    forallb (wf_ty e_out) (TArena reg false :: rest') = true ->
    typed_k ret ga rho h e_now ar_outer e_out (Some (TArena reg false :: rest')) k ->
    typed_k ret ga rho h e_now false e_out
      (Some (TRegionCap reg :: TArena reg true :: rest')) (KEndUnique gid :: k)
| TK_Borrow e_now ar_outer e_body fid_s fid_d a rest' k :
    S fid_s <= st_frame e_now ->
    v_frame rho fid_s = fid_d ->
    (forall f, f < fid_s -> v_frame rho f < fid_d) ->
    frame_lt fid_s a = true ->
    forallb (frame_lt fid_s) rest' = true ->
    forallb (wf_ty (with_frame fid_s e_body)) (a :: rest') = true ->
    typed_k ret ga rho h (with_frame fid_s e_now) ar_outer
      (with_frame fid_s e_body) (Some (a :: rest')) k ->
    typed_k ret ga rho h e_now false e_body
      (Some (TBorrowed fid_s a :: rest')) (KEndBorrow fid_d :: k)
| TK_ElemMut e_now ar_outer e_out elem ke rest' before after k :
    (ke = true -> False) ->
    wf_ty e_now elem = true ->
    forallb (wf_ty e_out) (TVec elem ke :: rest') = true ->
    Forall (fun w => val_has_type ga rho h w elem) before ->
    Forall (fun w => val_has_type ga rho h w elem) after ->
    typed_k ret ga rho h e_now ar_outer e_out (Some (TVec elem ke :: rest')) k ->
    typed_k ret ga rho h e_now false e_out (Some (elem :: rest'))
      (KEndElemMut before after :: k)
| TK_WhilePop e_now ar_outer e elem ke' rest body k :
    any_pending elem = false ->
    forallb (wf_ty e) (TVec elem false :: rest) = true ->
    typed_stmt false ret e (elem :: TVec elem false :: rest) body
               e (Some (TVec elem ke' :: rest)) ->
    typed_k ret ga rho h e_now ar_outer e (Some (TVec elem true :: rest)) k ->
    typed_k ret ga rho h e_now false e (Some (TVec elem ke' :: rest))
      (KWhilePop body :: k)
| TK_Aborted e_now e_in k :
    typed_k ret ga rho h e_now false e_in None k.

Lemma typed_k_allow_ret ret ga rho h e_now ar e_in out k :
  typed_k ret ga rho h e_now ar e_in out k ->
  ar = true -> forallb is_kseq k = true.
Proof.
  induction 1; intros AR; try discriminate; cbn; auto.
Qed.

Lemma typed_k_mono_now ret ga rho h e1 ar e_in out k :
  typed_k ret ga rho h e1 ar e_in out k ->
  forall e2, env_le e1 e2 -> typed_k ret ga rho h e2 ar e_in out k.
Proof.
  induction 1; intros en2 LE.
  - now constructor.
  - now constructor.
  - eapply TK_None; eauto.
  - eapply TK_Sub; eauto.
  - eapply TK_Seq; eauto.
  - eapply TK_Unique; eauto. unfold env_le in LE; lia.
  - eapply TK_Borrow; eauto.
    + unfold env_le in LE; lia.
    + apply IHtyped_k. exact (with_frame_mono _ _ _ LE).
  - eapply TK_ElemMut; eauto. eapply wf_ty_mono; eassumption.
  - eapply TK_WhilePop; eauto.
  - apply TK_Aborted.
Qed.

Lemma typed_k_ext ret ga1 ga2 r1 r2 h e_now ar e_in out k :
  typed_k ret ga1 r1 h e_now ar e_in out k ->
  val_agree e_now r1 r2 ->
  (forall gid tys, nth_error ga1 gid = Some tys -> nth_error ga2 gid = Some tys) ->
  typed_k ret ga2 r2 h e_now ar e_in out k.
Proof.
  intros HK.
  induction HK; intros AG Hga.
  - now constructor.
  - now constructor.
  - eapply TK_None; eauto.
  - eapply TK_Sub; eauto.
  - eapply TK_Seq; eauto.
  - pose proof AG as (AR & _).
    eapply TK_Unique; eauto. rewrite <- (AR _ H); exact H0.
  - destruct AG as (AR & ARN & AF & AS).
    assert (LT : fid_s < st_frame e_now) by lia.
    assert (AG' : val_agree (with_frame fid_s e_now) r1 r2).
    { unfold val_agree, with_frame; cbn. repeat split; auto.
      intros f LF. apply AF; lia. }
    eapply TK_Borrow; eauto.
    + rewrite <- (AF _ LT); exact H0.
    + intros f LF. rewrite <- (AF f) by lia. auto.
  - eapply TK_ElemMut; eauto.
    + eapply Forall_impl; [|exact H2]. intros w Hw.
      eapply val_has_type_ext; eassumption.
    + eapply Forall_impl; [|exact H3]. intros w Hw.
      eapply val_has_type_ext; eassumption.
  - eapply TK_WhilePop; eauto.
  - apply TK_Aborted.
Qed.

Lemma typed_k_grow ret ga1 ga2 rho h1 h2 e_now ar e_in out k :
  heap_grows ga1 ga2 h1 h2 ->
  typed_k ret ga1 rho h1 e_now ar e_in out k ->
  typed_k ret ga2 rho h2 e_now ar e_in out k.
Proof.
  intros HG HK. induction HK.
  - now constructor.
  - now constructor.
  - eapply TK_None; eauto.
  - eapply TK_Sub; eauto.
  - eapply TK_Seq; eauto.
  - eapply TK_Unique; eauto.
  - eapply TK_Borrow; eauto.
  - eapply TK_ElemMut; eauto.
    + eapply Forall_impl; [|exact H2]. intros w Hw; eapply val_has_type_grow; eassumption.
    + eapply Forall_impl; [|exact H3]. intros w Hw; eapply val_has_type_grow; eassumption.
  - eapply TK_WhilePop; eauto.
  - apply TK_Aborted.
Qed.

Lemma Forall_kill_arena ga rho h gid_dead extra_ar extra_ga elem ws :
  stack_arena ws gid_dead = 0 ->
  stack_cap ws gid_dead = 0 ->
  Forall (fun w => val_has_type ga rho h w elem) ws ->
  Forall (fun w => val_has_type (ga ++ extra_ga) rho
    (Heap (next_pkt h) (retired_pkts h)
          (update_nth gid_dead None (arenas h) ++ extra_ar)
          (gid_dead :: retired_arenas h) (rings h) (retired_rings h)
          (frames h) (outcomes h)) w elem) ws.
Proof.
  intros ZA ZC HF. induction HF as [|w rest Hw _ IH]; [constructor|].
  cbn in ZA, ZC. constructor.
  - apply val_has_type_kill_arena; [lia | lia | exact Hw].
  - apply IH; lia.
Qed.

Lemma typed_k_kill_arena ret ga rho h gid_dead extra_ar extra_ga e_now ar e_in out k :
  k_arena k gid_dead = 0 ->
  k_cap k gid_dead = 0 ->
  typed_k ret ga rho h e_now ar e_in out k ->
  typed_k ret (ga ++ extra_ga) rho
    (Heap (next_pkt h) (retired_pkts h)
          (update_nth gid_dead None (arenas h) ++ extra_ar)
          (gid_dead :: retired_arenas h) (rings h) (retired_rings h)
          (frames h) (outcomes h)) e_now ar e_in out k.
Proof.
  intros ZA ZC HK. induction HK; cbn in ZA, ZC.
  - now constructor.
  - now constructor.
  - eapply TK_None; eauto.
  - eapply TK_Sub; eauto.
  - eapply TK_Seq; eauto.
  - eapply TK_Unique; eauto.
  - eapply TK_Borrow; eauto.
  - eapply TK_ElemMut; eauto.
    + apply Forall_kill_arena; [lia | lia | exact H2].
    + apply Forall_kill_arena; [lia | lia | exact H3].
    + apply IHHK; lia.
  - eapply TK_WhilePop; eauto.
  - apply TK_Aborted.
Qed.

Lemma Forall_kill_ring ga rho h rid_dead elem ws :
  stack_ring_own ws rid_dead = 0 ->
  stack_ring_out ws rid_dead = 0 ->
  Forall (fun w => val_has_type ga rho h w elem) ws ->
  Forall (fun w => val_has_type ga rho
    (Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
          (update_nth rid_dead (RingEntry false 0) (rings h))
          (rid_dead :: retired_rings h) (frames h) (outcomes h)) w elem) ws.
Proof.
  intros ZOWN ZOUT HF. induction HF as [|w rest Hw _ IH]; [constructor|].
  cbn in ZOWN, ZOUT. constructor.
  - apply val_has_type_kill_ring; [lia | lia | exact Hw].
  - apply IH; lia.
Qed.

Lemma typed_k_kill_ring ret ga rho h rid_dead e_now ar e_in out k :
  k_ring_own k rid_dead = 0 ->
  k_ring_out k rid_dead = 0 ->
  typed_k ret ga rho h e_now ar e_in out k ->
  typed_k ret ga rho
    (Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
          (update_nth rid_dead (RingEntry false 0) (rings h))
          (rid_dead :: retired_rings h) (frames h) (outcomes h))
    e_now ar e_in out k.
Proof.
  intros ZOWN ZOUT HK. induction HK; cbn in ZOWN, ZOUT.
  - now constructor.
  - now constructor.
  - eapply TK_None; eauto.
  - eapply TK_Sub; eauto.
  - eapply TK_Seq; eauto.
  - eapply TK_Unique; eauto.
  - eapply TK_Borrow; eauto.
  - eapply TK_ElemMut; eauto.
    + apply Forall_kill_ring; [lia | lia | exact H2].
    + apply Forall_kill_ring; [lia | lia | exact H3].
    + apply IHHK; lia.
  - eapply TK_WhilePop; eauto.
  - apply TK_Aborted.
Qed.

Lemma typed_k_kill_frame ret ga rho h fid_dead e_now ar e_in out k :
  typed_k ret ga rho h e_now ar e_in out k ->
  (forall f, f < st_frame e_now -> v_frame rho f <> fid_dead) ->
  typed_k ret ga rho
    (Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
          (rings h) (retired_rings h)
          (update_nth fid_dead None (frames h)) (outcomes h))
    e_now ar e_in out k.
Proof.
  induction 1; intros Hneq.
  - now constructor.
  - now constructor.
  - eapply TK_None; eauto.
  - eapply TK_Sub; eauto.
  - eapply TK_Seq; eauto.
  - eapply TK_Unique; eauto.
  - eapply TK_Borrow; eauto.
    apply IHtyped_k. cbn. intros f LF. apply Hneq; lia.
  - pose proof (wf_ty_frame_lt _ _ H0) as FLT.
    eapply TK_ElemMut; eauto.
    + eapply Forall_impl; [|exact H2]. intros w Hw.
      eapply val_has_type_kill_frame; eassumption.
    + eapply Forall_impl; [|exact H3]. intros w Hw.
      eapply val_has_type_kill_frame; eassumption.
  - eapply TK_WhilePop; eauto.
  - apply TK_Aborted.
Qed.

Lemma typed_k_join_left ret ga rho h e_now ar e1 e2 o1 o2 o k :
  st_frame e1 = st_frame e2 ->
  join_out o1 o2 = Some o ->
  typed_k ret ga rho h e_now ar (max_env e1 e2) o k ->
  typed_k ret ga rho h e_now ar e1 o1 k.
Proof.
  intros FE J HK.
  assert (LE : env_le e1 (max_env e1 e2)) by (unfold env_le, max_env; cbn; lia).
  assert (FM : st_frame e1 = st_frame (max_env e1 e2)) by (unfold max_env; cbn; lia).
  destruct o1 as [g1|], o2 as [g2|]; cbn in J.
  - destruct (join_ctx g1 g2) as [jc|] eqn:JC; try discriminate.
    inversion J; subst.
    eapply TK_Sub; [exact LE | exact FM | | exact HK].
    intros ga' rho' h' vs M. eapply join_ctx_left; eassumption.
  - inversion J; subst.
    eapply TK_Sub; [exact LE | exact FM | | exact HK]; auto.
  - inversion J; subst. eapply TK_None; exact HK.
  - inversion J; subst. eapply TK_None; exact HK.
Qed.

Lemma typed_k_join_right ret ga rho h e_now ar e1 e2 o1 o2 o k :
  st_frame e1 = st_frame e2 ->
  join_out o1 o2 = Some o ->
  typed_k ret ga rho h e_now ar (max_env e1 e2) o k ->
  typed_k ret ga rho h e_now ar e2 o2 k.
Proof.
  intros FE J HK.
  assert (LE : env_le e2 (max_env e1 e2)) by (unfold env_le, max_env; cbn; lia).
  assert (FM : st_frame e2 = st_frame (max_env e1 e2)) by (unfold max_env; cbn; lia).
  destruct o1 as [g1|], o2 as [g2|]; cbn in J.
  - destruct (join_ctx g1 g2) as [jc|] eqn:JC; try discriminate.
    inversion J; subst.
    eapply TK_Sub; [exact LE | exact FM | | exact HK].
    intros ga' rho' h' vs M. eapply join_ctx_right; eassumption.
  - inversion J; subst. eapply TK_None; exact HK.
  - inversion J; subst.
    eapply TK_Sub; [exact LE | exact FM | | exact HK]; auto.
  - inversion J; subst. eapply TK_None; exact HK.
Qed.

(** Machine state safety invariant. *)
Definition safe_mstate (ret : cty) (st : mstate) : Prop :=
  match st with
  | MRunning s k vs h =>
      exists ga rho ar e g e' out,
        forallb (wf_ty e) g = true /\
        typed_stmt ar ret e g s e' out /\
        ctx_matches ga rho h vs g /\
        typed_k ret ga rho h e ar e' out k /\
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

(** Valuation agreement and ledger arithmetic helpers. *)
Lemma val_agree_upd_reg e rho gid :
  val_agree e rho (upd_reg rho (st_reg e) gid).
Proof.
  unfold val_agree, upd_reg; cbn; repeat split; auto.
  intros r LT. destruct (r =? st_reg e) eqn:E; [apply Nat.eqb_eq in E; lia | reflexivity].
Qed.

Lemma val_agree_upd_ring e rho rid :
  val_agree e rho (upd_ring rho (st_ring e) rid).
Proof.
  unfold val_agree, upd_ring; cbn; repeat split; auto.
  intros r LT. destruct (r =? st_ring e) eqn:E; [apply Nat.eqb_eq in E; lia | reflexivity].
Qed.

Lemma val_agree_upd_frame e rho fid :
  val_agree e rho (upd_frame rho (st_frame e) fid).
Proof.
  unfold val_agree, upd_frame; cbn; repeat split; auto.
  intros f LT. destruct (f =? st_frame e) eqn:E; [apply Nat.eqb_eq in E; lia | reflexivity].
Qed.

Lemma val_agree_upd_step e rho dstep :
  val_agree e rho (upd_step rho (st_step e) dstep).
Proof.
  unfold val_agree, upd_step; cbn; repeat split; auto.
  intros s LT. destruct (s =? st_step e) eqn:E; [apply Nat.eqb_eq in E; lia | reflexivity].
Qed.

Lemma Forall2_nth_error_r {A B} (R : A -> B -> Prop) xs ys n y :
  Forall2 R xs ys -> nth_error ys n = Some y ->
  exists x, nth_error xs n = Some x /\ R x y.
Proof.
  intros HF. revert n. induction HF; destruct n; cbn; intros E; try discriminate.
  - inversion E; subst. exists x; auto.
  - apply IHHF; exact E.
Qed.

Lemma Forall_split_nth {A} (P : A -> Prop) idx xs before e after :
  Forall P xs -> split_nth idx xs = Some (before, e, after) ->
  Forall P before /\ P e /\ Forall P after.
Proof.
  intros HF HS. apply split_nth_spec in HS; subst xs.
  apply Forall_app in HF as [HB H2]. inversion H2; subst. auto.
Qed.

Lemma ledger_issue_step (sp kp cu : nat -> nat) lim i :
  sp i + kp i + cu i = (if i <? lim then 1 else 0) ->
  mhit lim i + sp i + kp i + cu i = (if i <? S lim then 1 else 0).
Proof.
  unfold mhit.
  destruct (Nat.eqb_spec lim i);
    destruct (Nat.ltb_spec i lim);
    destruct (Nat.ltb_spec i (S lim)); lia.
Qed.

Lemma ledger_retire_step (sp kp cu : nat -> nat) lim dead i :
  mhit dead i + sp i + kp i + cu i = (if i <? lim then 1 else 0) ->
  sp i + kp i + (mhit dead i + cu i) = (if i <? lim then 1 else 0).
Proof. lia. Qed.

Lemma ga_ext_snoc {A} (ga : list A) x g ts :
  nth_error ga g = Some ts -> nth_error (ga ++ [x]) g = Some ts.
Proof.
  intros E. rewrite nth_error_app1; [exact E | apply nth_error_Some; congruence].
Qed.

(** Preservation of [step_skip] across continuation frames. *)
Lemma step_skip_safe ret ga rho h e_start ar e_cur g_cur k vs :
  typed_k ret ga rho h e_start ar e_cur (Some g_cur) k ->
  env_le e_start e_cur ->
  st_frame e_start = st_frame e_cur ->
  ctx_matches ga rho h vs g_cur ->
  heap_wf ga rho e_start vs k h ->
  safe_mstate ret (step_skip k vs h).
Proof.
  intros HK.
  remember (Some g_cur) as oc eqn:Hoc.
  revert g_cur Hoc vs.
  induction HK; intros g_cur Hoc vs LE FE M HWF; try discriminate; inversion Hoc; subst.
  - (* TK_Nil *)
    unfold valid_return in H. destruct g_cur as [|a rest]; [discriminate|].
    apply andb_true_iff in H as [H1 DR].
    apply andb_true_iff in H1 as [H2 FT].
    inversion M as [|v ? rest_vs ? HV MR]; subst.
    destruct (droppable_ctx_zero _ _ _ _ _ MR DR) as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    destruct HWF as [HP HA HR _ _ _ _ _].
    cbn [step_skip safe_mstate]. exists ga, rho.
    split; [eapply fits_ty_sound; eassumption|].
    split; [intro i; specialize (HP i); cbn in HP |- *; rewrite Z1 in HP; lia|].
    split; [intro x; specialize (HA x); cbn in HA |- *; rewrite Z3 in HA; lia|].
    intro r; specialize (HR r); cbn in HR |- *; rewrite Z4 in HR; lia.
  - (* TK_Sub *)
    apply (IHHK g2 eq_refl vs); auto.
    + exact (env_le_trans _ _ _ LE H).
    + congruence.
  - (* TK_Seq *)
    cbn [step_skip safe_mstate].
    exists ga, rho, ar, e1, g_cur, e2, o2.
    split; [exact H|]. split; [exact H0|]. split; [exact M|].
    split; [eapply typed_k_mono_now; eassumption|].
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    apply (heap_wf_mono_env _ _ e_now e1); [exact LE | exact FE | constructor; auto].
  - (* TK_Unique *)
    inversion M as [|v1 ? vs1 ? HV1 M1]; subst.
    inversion M1 as [|v2 ? rest_vs ? HV2 MR]; subst.
    destruct HV1 as (cgid & cells & -> & <- & HN).
    destruct HV2 as (agid & cells2 & -> & <- & _).
    cbn [step_skip]. rewrite !Nat.eqb_refl; cbn.
    exists ga, rho, ar_outer, e_out, (TArena reg false :: rest'), e_out,
           (Some (TArena reg false :: rest')).
    split; [exact H1|]. split; [constructor|].
    split.
    + constructor; [exists (v_reg rho reg), cells; repeat split; auto | exact MR].
    + split; [eapply typed_k_mono_now; eassumption|].
      destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
      apply (heap_wf_mono_env _ _ e_now e_out); [exact LE | exact FE|].
      constructor; auto.
      intro x; specialize (HCAP x); cbn in HCAP |- *; lia.
  - (* TK_Borrow *)
    inversion M as [|vb ? rest_vs ? HVB MR]; subst.
    destruct HVB as (BA & bfid & orig & -> & <- & HFN & HORIG).
    cbn [step_skip]. rewrite Nat.eqb_refl.
    assert (Hneq : forall f, f < fid_s -> v_frame rho f <> v_frame rho fid_s).
    { intros f LF. specialize (H1 f LF). lia. }
    assert (FLT_d : v_frame rho fid_s < length (frames h))
      by (apply nth_error_Some; congruence).
    exists ga, rho, ar_outer, (with_frame fid_s e_body), (a :: rest'),
           (with_frame fid_s e_body), (Some (a :: rest')).
    split; [exact H4|]. split; [constructor|].
    split.
    + constructor.
      * eapply val_has_type_kill_frame; eassumption.
      * eapply ctx_matches_kill_frame; eassumption.
    + split.
      * eapply typed_k_mono_now; [|exact (with_frame_mono fid_s _ _ LE)].
        eapply typed_k_kill_frame; [exact HK | exact Hneq].
      * destruct HWF as [HP HAR HRN HRO HCAP HGL HGC _].
        assert (RL : st_reg e_now <= st_reg (with_frame fid_s e_body))
          by (unfold env_le, with_frame in *; cbn; lia).
        constructor; cbn; auto.
        -- intros gid cells HAr.
           destruct (HGC _ _ HAr) as (tys & HG & HF2).
           exists tys; split; [exact HG|].
           eapply ga_cells_preserve; [exact RL | auto | | exact HF2].
           intros g ts E; exists ts; split; auto.
        -- intros f LF. specialize (H1 f LF). rewrite length_update_nth. lia.
  - (* TK_ElemMut *)
    inversion M as [|ve ? rest_vs ? HVE MR]; subst.
    cbn [step_skip safe_mstate].
    exists ga, rho, ar_outer, e_out, (TVec elem ke :: rest'),
           e_out, (Some (TVec elem ke :: rest')).
    split; [exact H1|]. split; [constructor|].
    split.
    + constructor; [|exact MR].
      exists (before ++ ve :: after); split; [reflexivity|].
      split; [intros K; exfalso; auto|].
      apply Forall_app; split; [exact H2 | constructor; [exact HVE | exact H3]].
    + split; [eapply typed_k_mono_now; eassumption|].
      apply (heap_wf_mono_env _ _ e_now e_out); [exact LE | exact FE|].
      eapply heap_wf_same_counters; [| | | | | |exact HWF]; intro x;
        cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
             k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
        [rewrite val_pkt_vec, stack_pkt_app |
         rewrite val_ring_out_vec, stack_ring_out_app |
         rewrite val_arena_vec, stack_arena_app |
         rewrite val_ring_own_vec, stack_ring_own_app |
         rewrite val_cap_vec, stack_cap_app |
         rewrite val_locked_vec, stack_locked_app]; cbn; lia.
  - (* TK_WhilePop *)
    inversion M as [|vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & HK_e & HF_e).
    cbn [step_skip safe_mstate].
    exists ga, rho, ar_outer, e, (TVec elem ke' :: rest), e, (Some (TVec elem true :: rest)).
    split; [exact H0|].
    split; [eapply CTyWhilePop; eassumption|].
    split; [constructor; [exists elems; auto | exact MR]|].
    split; [eapply typed_k_mono_now; eassumption|].
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    apply (heap_wf_mono_env _ _ e_now e); [exact LE | exact FE | constructor; auto].
Qed.

(** Preservation of [exec_op] across all 25 primitive operations. *)
Lemma exec_op_safe ret b o ga rho ar e g e' g' k vs h :
  forallb (wf_ty e) g = true ->
  transfer_op e o g = Some (e', g') ->
  ctx_matches ga rho h vs g ->
  typed_k ret ga rho h e ar e' (Some g') k ->
  heap_wf ga rho e vs k h ->
  safe_mstate ret (exec_op b o k vs h).
Proof.
  intros W T M HK HWF.
  destruct (transfer_op_wf _ _ _ _ _ W T) as (LE_op & FE_op & W').
  destruct o; cbn [transfer_op] in T.
  - (* OpUnit *)
    inversion T; subst; cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', (TUnit :: g), e', (Some (TUnit :: g)).
    split; [exact W'|]. split; [constructor|].
    split; [constructor; [reflexivity | exact M] | split; [exact HK | same_hwf HWF]].
  - (* OpInt *)
    inversion T; subst; cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', (TInt :: g), e', (Some (TInt :: g)).
    split; [exact W'|]. split; [constructor|].
    split; [constructor; [exists n; reflexivity | exact M] | split; [exact HK | same_hwf HWF]].
  - (* OpNone *)
    inversion T; subst; cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', (TAbsent :: g), e', (Some (TAbsent :: g)).
    split; [exact W'|]. split; [constructor|].
    split; [constructor; [reflexivity | exact M] | split; [exact HK | same_hwf HWF]].
  - (* OpWrap *)
    destruct g as [|a rest]; [discriminate|].
    destruct (can_move a); [|discriminate].
    inversion T; subst; inversion M as [|v ? rest_vs ? HV MR]; subst.
    cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', (TPresent a :: rest), e', (Some (TPresent a :: rest)).
    split; [exact W'|]. split; [constructor|].
    split; [constructor; [exists v; auto | exact MR] | split; [exact HK | same_hwf HWF]].
  - (* OpWiden *)
    destruct g as [|a rest]; [discriminate|].
    destruct (wf_ty e target && surface_ty target && fits_ty a target) eqn:OK; [|discriminate].
    apply andb_true_iff in OK as [_ FT].
    inversion T; subst; inversion M as [|v ? rest_vs ? HV MR]; subst.
    cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', (target :: rest), e', (Some (target :: rest)).
    split; [exact W'|]. split; [constructor|].
    split; [constructor; [eapply fits_ty_sound; eassumption | exact MR] | split; [exact HK | exact HWF]].
  - (* OpMove *)
    destruct (take_nth slot g) as [[a rest]|] eqn:TN; [|discriminate].
    destruct (can_move a); [|discriminate].
    inversion T; subst.
    destruct (take_nth_Forall2 _ _ _ _ _ _ M TN) as (v & rest_vs & TV & HV & MR).
    destruct (take_nth_mass _ _ _ _ TV) as (M1 & M2 & M3 & M4 & M5 & M6).
    cbn [exec_op]; rewrite TV; cbn [safe_mstate].
    exists ga, rho, ar, e', (a :: rest), e', (Some (a :: rest)).
    split; [exact W'|]. split; [constructor|].
    split; [constructor; [exact HV | exact MR]|].
    split; [exact HK|].
    eapply heap_wf_same_counters; [| | | | | |exact HWF];
      intro x; cbn; [rewrite M1 | rewrite M2 | rewrite M3 | rewrite M4 | rewrite M5 | rewrite M6]; reflexivity.
  - (* OpCopy *)
    destruct g as [|a rest]; [discriminate|].
    destruct (copyable a) eqn:CP; [|discriminate].
    inversion T; subst; inversion M as [|v ? rest_vs ? HV MR]; subst.
    destruct (droppable_zero _ _ _ _ _ HV (copy_implies_drop _ CP))
      as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', (a :: a :: rest), e', (Some (a :: a :: rest)).
    split; [exact W'|]. split; [constructor|].
    split; [constructor; [exact HV | constructor; [exact HV | exact MR]]|].
    split; [exact HK|].
    eapply heap_wf_same_counters; [| | | | | |exact HWF];
      intro x; cbn; [rewrite Z1 | rewrite Z2 | rewrite Z3 | rewrite Z4 | rewrite Z5 | rewrite Z6]; lia.
  - (* OpDrop *)
    destruct g as [|a rest]; [discriminate|].
    destruct (droppable a) eqn:DR; [|discriminate].
    inversion T; subst; inversion M as [|v ? rest_vs ? HV MR]; subst.
    destruct (droppable_zero _ _ _ _ _ HV DR) as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', g', e', (Some g').
    split; [exact W'|]. split; [constructor|].
    split; [exact MR|]. split; [exact HK|].
    eapply heap_wf_same_counters; [| | | | | |exact HWF];
      intro x; cbn; [rewrite Z1 | rewrite Z2 | rewrite Z3 | rewrite Z4 | rewrite Z5 | rewrite Z6]; lia.
  - (* OpReadRef *)
    destruct g as [|tr rest]; [discriminate|].
    destruct tr; try discriminate.
    destruct (copyable tr) eqn:CP; [|discriminate].
    inversion T; subst; inversion M as [|vr ? rest_vs ? HVR MR]; subst.
    destruct HVR as (BA & fr_id & vsnap & -> & HF & HN & HVS).
    destruct (droppable_zero _ _ _ _ _ HVS (copy_implies_drop _ CP))
      as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    cbn [exec_op]; rewrite HN; cbn [safe_mstate].
    exists ga, rho, ar, e', (tr :: TRef fid tr :: rest), e',
           (Some (tr :: TRef fid tr :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor; [exact HVS|].
      constructor; [split; [exact BA|]; exists fr_id, vsnap; auto | exact MR].
    + split; [exact HK|].
      eapply heap_wf_same_counters; [| | | | | |exact HWF];
        intro x; cbn; [rewrite Z1 | rewrite Z2 | rewrite Z3 | rewrite Z4 | rewrite Z5 | rewrite Z6]; lia.
  - (* OpArenaNew *)
    inversion T; subst; cbn [exec_op safe_mstate].
    set (gid := length (arenas h)).
    set (ga' := ga ++ [[]]).
    set (rho' := upd_reg rho (st_reg e) gid).
    set (h' := Heap (next_pkt h) (retired_pkts h) (arenas h ++ [Some []])
                    (retired_arenas h) (rings h) (retired_rings h)
                    (frames h) (outcomes h)).
    assert (AG : val_agree e rho rho') by apply val_agree_upd_reg.
    assert (HG : heap_grows ga' ga' h h').
    { unfold heap_grows; cbn; repeat split; auto.
      - intros g0 ts E; exists ts; split; auto.
      - intros g0 cs E; exists cs.
        rewrite nth_error_app1; [exact E | apply nth_error_Some; congruence].
      - intros r0 oc E; exists oc; exact E. }
    exists ga', rho', ar, (inc_reg e), (TArena (st_reg e) false :: g),
           (inc_reg e), (Some (TArena (st_reg e) false :: g)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor.
      * exists gid, []; repeat split; auto.
        -- unfold rho', upd_reg; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', gid; cbn; apply nth_error_snoc_eq.
      * eapply ctx_matches_grow; [exact HG|].
        eapply ctx_matches_ext; [exact W | exact AG | apply ga_ext_snoc | exact M].
    + split.
      * eapply typed_k_mono_now; [|exact LE_op].
        eapply typed_k_grow; [exact HG|].
        eapply typed_k_ext; [exact HK | exact AG | apply ga_ext_snoc].
      * destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
        constructor; cbn; auto.
        -- intro x; cbn. rewrite length_app; cbn. rewrite Nat.add_1_r.
           exact (ledger_issue_step (stack_arena vs) (k_arena k)
                    (count_uses (retired_arenas h)) (length (arenas h)) x (HAR x)).
        -- unfold ga'; rewrite !length_app; cbn; lia.
        -- intros g0 cs HN.
           destruct (Nat.lt_ge_cases g0 (length (arenas h))) as [LT | GE].
           ++ rewrite nth_error_snoc_lt in HN by exact LT.
              destruct (HGC _ _ HN) as (tys & Hgt & HF2).
              exists tys; split.
              ** unfold ga'; rewrite nth_error_snoc_lt by lia; exact Hgt.
              ** eapply ga_cells_preserve with (b1 := st_reg e); [cbn; lia | | | exact HF2].
                 --- destruct AG as (AR & _); exact AR.
                 --- intros gx ts E; exists ts; split; [apply ga_ext_snoc; exact E | auto].
           ++ assert (g0 = length (arenas h)).
              { assert (g0 < length (arenas h ++ [Some []])) by (apply nth_error_Some; congruence).
                rewrite length_app in H; cbn in H; lia. }
              subst g0. rewrite nth_error_snoc_eq in HN. inversion HN; subst cs.
              exists []; split; [unfold ga'; rewrite <- HGL; apply nth_error_snoc_eq | constructor].
  - (* OpArenaAlloc *)
    destruct g as [|a g1]; [discriminate|].
    destruct g1 as [|ar_t rest]; [discriminate|].
    destruct ar_t; try discriminate. destruct locked; try discriminate.
    destruct (region_storable a) eqn:RS; [|discriminate].
    inversion T; subst.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WA _].
    inversion M as [|v ? vs1 ? HV M1]; subst.
    inversion M1 as [|va ? rest_vs ? HVA MR]; subst.
    destruct HVA as (gid & cells & -> & HR & HN).
    destruct (droppable_zero _ _ _ _ _ HV (storable_implies_drop _ RS))
      as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    destruct (HGC _ _ HN) as (tys & HGA & HF2).
    assert (LEN_CT : length cells = length tys) by exact (Forall2_length HF2).
    assert (GLT : gid < length ga) by (apply nth_error_Some; congruence).
    set (ga' := update_nth gid (tys ++ [a]) ga).
    set (h' := Heap (next_pkt h) (retired_pkts h)
                    (update_nth gid (Some (cells ++ [v])) (arenas h))
                    (retired_arenas h) (rings h) (retired_rings h)
                    (frames h) (outcomes h)).
    assert (Hga_ext : forall g0 ts, nth_error ga g0 = Some ts ->
              exists ts', nth_error ga' g0 = Some ts' /\
                forall ofs x, nth_error ts ofs = Some x -> nth_error ts' ofs = Some x).
    { intros g0 ts E. destruct (Nat.eq_dec gid g0) as [-> | NE].
      - assert (ts = tys) by congruence; subst ts.
        exists (tys ++ [a]); split; [unfold ga'; now apply nth_error_update_eq|].
        intros ofs x Ex; rewrite nth_error_app1; [exact Ex | apply nth_error_Some; congruence].
      - exists ts; split; [unfold ga'; rewrite nth_error_update_neq by exact NE; exact E | auto]. }
    assert (HG : heap_grows ga ga' h h').
    { unfold heap_grows; cbn; repeat split; auto.
      - intros g0 cs E. destruct (Nat.eq_dec gid g0) as [-> | NE].
        + exists (cells ++ [v]); apply nth_error_update_eq; rewrite <- HGL; exact GLT.
        + exists cs; rewrite nth_error_update_neq by exact NE; exact E.
      - intros r0 oc E; exists oc; exact E. }
    cbn [exec_op]; rewrite HN; cbn [safe_mstate].
    exists ga', rho, ar, e', (TPtr reg a :: TArena reg false :: rest),
           e', (Some (TPtr reg a :: TArena reg false :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor.
      * split; [exact RS|]. exists gid, (length cells), (tys ++ [a]).
        repeat split; auto.
        -- unfold ga'; now apply nth_error_update_eq.
        -- rewrite LEN_CT; apply nth_error_snoc_eq.
      * constructor.
        -- exists gid, (cells ++ [v]); repeat split; auto.
           unfold h'; cbn; apply nth_error_update_eq; rewrite <- HGL; exact GLT.
        -- eapply ctx_matches_grow; eassumption.
    + split; [eapply typed_k_grow; eassumption|].
      constructor; cbn; auto.
      * intro i; specialize (HP i); cbn in HP |- *; rewrite Z1 in HP; exact HP.
      * intro x; specialize (HAR x); cbn in HAR |- *; rewrite Z3 in HAR; rewrite length_update_nth; exact HAR.
      * intro r; specialize (HRN r); cbn in HRN |- *; rewrite Z4 in HRN; exact HRN.
      * intro r; specialize (HRO r); cbn in HRO |- *; rewrite Z2 in HRO; exact HRO.
      * intro x; specialize (HCAP x); cbn in HCAP |- *; rewrite Z5, Z6 in HCAP; exact HCAP.
      * unfold ga'; rewrite !length_update_nth; exact HGL.
      * intros g0 cs E. destruct (Nat.eq_dec gid g0) as [-> | NE].
        -- rewrite nth_error_update_eq in E by (rewrite <- HGL; exact GLT).
           inversion E; subst cs.
           exists (tys ++ [a]); split; [unfold ga'; now apply nth_error_update_eq|].
           apply Forall2_app.
           ++ eapply ga_cells_preserve; [apply Nat.le_refl | auto | exact Hga_ext | exact HF2].
           ++ constructor; [|constructor].
              split; [exact RS|].
              split; [exact (wf_ty_storable_reg_lt _ _ WA)|].
              eapply storable_val_transfer; [exact RS | exact (wf_ty_storable_reg_lt _ _ WA) | auto | exact Hga_ext | exact HV].
        -- rewrite nth_error_update_neq in E by exact NE.
           destruct (HGC _ _ E) as (ts & Hgt & HF_other).
           exists ts; split; [unfold ga'; rewrite nth_error_update_neq by exact NE; exact Hgt|].
           eapply ga_cells_preserve; [apply Nat.le_refl | auto | exact Hga_ext | exact HF_other].
  - (* OpArenaReset *)
    destruct g as [|ar_t rest]; [discriminate|].
    destruct ar_t; try discriminate. destruct locked; try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ WR].
    inversion T; subst.
    inversion M as [|va ? rest_vs ? HVA MR]; subst.
    destruct HVA as (gid & cells & -> & HR & HN).
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    assert (GLT : gid < length (arenas h)) by (apply nth_error_Some; congruence).
    assert (ZA_all : stack_arena rest_vs gid = 0 /\ k_arena k gid = 0).
    { specialize (HAR gid). cbn [stack_arena val_arena] in HAR. unfold mhit in HAR.
      rewrite Nat.eqb_refl in HAR. destruct (Nat.ltb_spec gid (length (arenas h))); lia. }
    destruct ZA_all as [ZA_s ZA_k].
    assert (ZC_all : stack_cap rest_vs gid = 0 /\ k_cap k gid = 0).
    { specialize (HCAP gid). cbn in HCAP.
      pose proof (stack_locked_le_arena rest_vs gid).
      pose proof (k_locked_le_arena k gid). lia. }
    destruct ZC_all as [ZC_s ZC_k].
    cbn [exec_op]; rewrite HN; cbn [safe_mstate].
    set (ar1 := update_nth gid None (arenas h)).
    set (gid' := length ar1).
    set (ga' := ga ++ [[]]).
    set (rho' := upd_reg rho (st_reg e) gid').
    set (h_mid := Heap (next_pkt h) (retired_pkts h) (ar1 ++ [Some []])
                       (gid :: retired_arenas h) (rings h) (retired_rings h)
                       (frames h) (outcomes h)).
    assert (AG : val_agree e rho rho') by apply val_agree_upd_reg.
    assert (MR_mid : ctx_matches ga' rho h_mid rest_vs rest)
      by exact (ctx_matches_kill_arena ga rho h gid [Some []] [[]] rest_vs rest ZA_s ZC_s MR).
    assert (HK_mid : typed_k ret ga' rho h_mid e ar (inc_reg e)
                       (Some (TArena (st_reg e) false :: rest)) k)
      by exact (typed_k_kill_arena ret ga rho h gid [Some []] [[]] e ar (inc_reg e) _ k ZA_k ZC_k HK).
    exists ga', rho', ar, (inc_reg e), (TArena (st_reg e) false :: rest),
           (inc_reg e), (Some (TArena (st_reg e) false :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor.
      * exists gid', []; repeat split; auto.
        -- unfold rho', upd_reg; cbn; now rewrite Nat.eqb_refl.
        -- unfold h_mid, gid'; cbn; apply nth_error_snoc_eq.
      * eapply ctx_matches_ext; [exact WR | exact AG | | exact MR_mid]; auto.
    + split.
      * eapply typed_k_mono_now; [|exact LE_op].
        eapply typed_k_ext; [exact HK_mid | exact AG | auto].
      * constructor; cbn; auto.
        -- intro x; cbn. unfold gid', ar1.
           rewrite length_app, !length_update_nth; cbn; rewrite Nat.add_1_r.
           pose proof (ledger_retire_step (stack_arena rest_vs) (k_arena k)
                         (count_uses (retired_arenas h)) (length (arenas h)) gid x (HAR x)) as Hret.
           pose proof (ledger_issue_step (stack_arena rest_vs) (k_arena k)
                         (count_uses (gid :: retired_arenas h)) (length (arenas h)) x Hret) as Hiss.
           exact Hiss.
        -- unfold ga', ar1; rewrite !length_app, length_update_nth; cbn; lia.
        -- intros g0 cs E. unfold ar1 in E.
           destruct (Nat.lt_ge_cases g0 (length (arenas h))) as [LT | GE].
           ++ rewrite nth_error_snoc_lt in E by (rewrite length_update_nth; exact LT).
              destruct (Nat.eq_dec gid g0) as [-> | NE].
              ** rewrite nth_error_update_eq in E by exact GLT; discriminate.
              ** rewrite nth_error_update_neq in E by exact NE.
                 destruct (HGC _ _ E) as (tys & Hgt & HF2).
                 exists tys; split; [apply ga_ext_snoc; exact Hgt|].
                 eapply ga_cells_preserve with (b1 := st_reg e); [cbn; lia | | | exact HF2].
                 --- destruct AG as (AR & _); exact AR.
                 --- intros gx ts Ex; exists ts; split; [apply ga_ext_snoc; exact Ex | auto].
           ++ assert (g0 = length (arenas h)).
              { assert (g0 < length (update_nth gid None (arenas h) ++ [Some []]))
                  by (apply nth_error_Some; congruence).
                rewrite length_app, length_update_nth in H; cbn in H; lia. }
              subst g0.
              replace (length (arenas h)) with (length (update_nth gid None (arenas h))) in E
                by apply length_update_nth.
              rewrite nth_error_snoc_eq in E. inversion E; subst cs.
              exists []; split; [unfold ga'; rewrite <- HGL; apply nth_error_snoc_eq | constructor].
  - (* OpArenaDestroy *)
    destruct g as [|ar_t rest]; [discriminate|].
    destruct ar_t; try discriminate. destruct locked; try discriminate.
    inversion T; subst.
    inversion M as [|va ? rest_vs ? HVA MR]; subst.
    destruct HVA as (gid & cells & -> & HR & HN).
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    assert (GLT : gid < length (arenas h)) by (apply nth_error_Some; congruence).
    assert (ZA_all : stack_arena rest_vs gid = 0 /\ k_arena k gid = 0).
    { specialize (HAR gid). cbn [stack_arena val_arena] in HAR. unfold mhit in HAR.
      rewrite Nat.eqb_refl in HAR. destruct (Nat.ltb_spec gid (length (arenas h))); lia. }
    destruct ZA_all as [ZA_s ZA_k].
    assert (ZC_all : stack_cap rest_vs gid = 0 /\ k_cap k gid = 0).
    { specialize (HCAP gid). cbn in HCAP.
      pose proof (stack_locked_le_arena rest_vs gid).
      pose proof (k_locked_le_arena k gid). lia. }
    destruct ZC_all as [ZC_s ZC_k].
    cbn [exec_op]; rewrite HN; cbn [safe_mstate].
    pose proof (ctx_matches_kill_arena ga rho h gid [] [] rest_vs rest ZA_s ZC_s MR) as MR'.
    pose proof (typed_k_kill_arena ret ga rho h gid [] [] e' ar e' (Some (TUnit :: rest)) k ZA_k ZC_k HK) as HK'.
    rewrite !app_nil_r in MR', HK'.
    exists ga, rho, ar, e', (TUnit :: rest), e', (Some (TUnit :: rest)).
    split; [exact W'|]. split; [constructor|].
    split; [constructor; [reflexivity | exact MR']|].
    split; [exact HK'|].
    constructor; cbn; auto.
    + intro x; cbn. rewrite length_update_nth.
      exact (ledger_retire_step (stack_arena rest_vs) (k_arena k)
               (count_uses (retired_arenas h)) (length (arenas h)) gid x (HAR x)).
    + rewrite length_update_nth; exact HGL.
    + intros g0 cs E.
      destruct (Nat.eq_dec gid g0) as [-> | NE].
      * rewrite nth_error_update_eq in E by exact GLT; discriminate.
      * rewrite nth_error_update_neq in E by exact NE.
        destruct (HGC _ _ E) as (tys & Hgt & HF2).
        exists tys; split; [exact Hgt|].
        eapply ga_cells_preserve; [apply Nat.le_refl | auto | | exact HF2].
        intros gx ts Ex; exists ts; split; auto.
  - (* OpPtrRead *)
    destruct g as [|pt g1]; [discriminate|].
    destruct pt; try discriminate.
    destruct g1 as [|ct rest]; [discriminate|].
    destruct ct; try discriminate.
    destruct ((reg =? reg0) && copyable pt) eqn:OK; [|discriminate].
    apply andb_true_iff in OK as [RE CP]. apply Nat.eqb_eq in RE; subst reg0.
    inversion T; subst.
    inversion M as [|vp ? vs1 ? HVP M1]; subst.
    inversion M1 as [|vc ? rest_vs ? HVC MR]; subst.
    destruct HVP as (RS & gid & ofs & tys & -> & HR1 & HGA & HTO).
    destruct HVC as (cgid & cells & -> & HR2 & HN).
    assert (HEQ : cgid = gid) by congruence; rewrite HEQ in *; clear HEQ cgid.
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    destruct (HGC _ _ HN) as (tys0 & HGA0 & HF2).
    assert (tys0 = tys) by congruence; subst tys0.
    destruct (Forall2_nth_error_r _ _ _ _ _ HF2 HTO) as (vcell & HNC & _ & _ & HV_cell).
    destruct (droppable_zero _ _ _ _ _ HV_cell (copy_implies_drop _ CP))
      as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    cbn [exec_op]. rewrite Nat.eqb_refl, HN, HNC. cbn [safe_mstate].
    exists ga, rho, ar, e', (pt :: TPtr reg pt :: TRegionCap reg :: rest),
           e', (Some (pt :: TPtr reg pt :: TRegionCap reg :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor; [exact HV_cell|].
      constructor; [split; [exact RS|]; exists gid, ofs, tys; auto|].
      constructor; [exists gid, cells; auto | exact MR].
    + split; [exact HK|].
      eapply heap_wf_same_counters; [| | | | | |exact (HeapWf _ _ _ _ _ _ HP HAR HRN HRO HCAP HGL HGC HBF)];
        intro x; cbn; [rewrite Z1 | rewrite Z2 | rewrite Z3 | rewrite Z4 | rewrite Z5 | rewrite Z6]; lia.
  - (* OpPtrWrite *)
    destruct g as [|vt g1]; [discriminate|].
    destruct g1 as [|pt g2]; [discriminate|].
    destruct pt; try discriminate.
    destruct g2 as [|ct rest]; [discriminate|].
    destruct ct; try discriminate.
    destruct ((reg =? reg0) && cty_eqb vt pt && region_storable pt) eqn:OK; [|discriminate].
    apply andb_true_iff in OK as [OK1 RS].
    apply andb_true_iff in OK1 as [RE TE].
    apply Nat.eqb_eq in RE; apply cty_eqb_spec in TE; subst reg0 vt.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WPT _].
    inversion T; subst.
    inversion M as [|vv ? vs1 ? HVV M1]; subst.
    inversion M1 as [|vp ? vs2 ? HVP M2]; subst.
    inversion M2 as [|vc ? rest_vs ? HVC MR]; subst.
    destruct HVP as (_ & gid & ofs & tys & -> & HR1 & HGA & HTO).
    destruct HVC as (cgid & cells & -> & HR2 & HN).
    assert (HEQ : cgid = gid) by congruence; rewrite HEQ in *; clear HEQ cgid.
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    destruct (HGC _ _ HN) as (tys0 & HGA0 & HF2).
    assert (tys0 = tys) by congruence; subst tys0.
    destruct (Forall2_nth_error_r _ _ _ _ _ HF2 HTO) as (vold & HNC & _).
    assert (OLT : ofs <? length cells = true)
      by (apply Nat.ltb_lt, nth_error_Some; congruence).
    assert (GLT : gid < length (arenas h)) by (apply nth_error_Some; congruence).
    destruct (droppable_zero _ _ _ _ _ HVV (storable_implies_drop _ RS))
      as (Z1 & Z2 & Z3 & Z4 & Z5 & Z6).
    cbn [exec_op]. rewrite Nat.eqb_refl, HN, OLT. cbn [safe_mstate].
    set (h' := Heap (next_pkt h) (retired_pkts h)
                    (update_nth gid (Some (update_nth ofs vv cells)) (arenas h))
                    (retired_arenas h) (rings h) (retired_rings h)
                    (frames h) (outcomes h)).
    assert (HG : heap_grows ga ga h h').
    { unfold heap_grows; cbn; repeat split; auto.
      - intros g0 ts E; exists ts; split; auto.
      - intros g0 cs E. destruct (Nat.eq_dec gid g0) as [-> | NE].
        + exists (update_nth ofs vv cells); now apply nth_error_update_eq.
        + exists cs; rewrite nth_error_update_neq by exact NE; exact E.
      - intros r0 oc E; exists oc; exact E. }
    exists ga, rho, ar, e', (TPtr reg pt :: TRegionCap reg :: rest),
           e', (Some (TPtr reg pt :: TRegionCap reg :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor; [split; [exact RS|]; exists gid, ofs, tys; auto|].
      constructor.
      * exists gid, (update_nth ofs vv cells); repeat split; auto.
        unfold h'; cbn; now apply nth_error_update_eq.
      * eapply ctx_matches_grow; eassumption.
    + split; [eapply typed_k_grow; eassumption|].
      constructor; cbn; auto.
      * intro i; specialize (HP i); cbn in HP |- *; rewrite Z1 in HP; exact HP.
      * intro x; specialize (HAR x); cbn in HAR |- *; rewrite Z3 in HAR; rewrite length_update_nth; exact HAR.
      * intro r; specialize (HRN r); cbn in HRN |- *; rewrite Z4 in HRN; exact HRN.
      * intro r; specialize (HRO r); cbn in HRO |- *; rewrite Z2 in HRO; exact HRO.
      * intro x; specialize (HCAP x); cbn in HCAP |- *; rewrite Z5, Z6 in HCAP; exact HCAP.
      * rewrite length_update_nth; exact HGL.
      * intros g0 cs E.
        assert (Hga_id : forall gx ts, nth_error ga gx = Some ts ->
                  exists ts', nth_error ga gx = Some ts' /\
                    forall o0 a0, nth_error ts o0 = Some a0 -> nth_error ts' o0 = Some a0)
          by (intros gx ts Ex; exists ts; split; auto).
        destruct (Nat.eq_dec gid g0) as [-> | NE].
        -- rewrite nth_error_update_eq in E by exact GLT. inversion E; subst cs.
           exists tys; split; [exact HGA|].
           eapply Forall2_update_nth.
           ++ eapply ga_cells_preserve; [apply Nat.le_refl | auto | exact Hga_id | exact HF2].
           ++ exact HTO.
           ++ repeat split; auto; [exact (wf_ty_storable_reg_lt _ _ WPT) | eapply storable_heap_indep; eassumption].
        -- rewrite nth_error_update_neq in E by exact NE.
           destruct (HGC _ _ E) as (ts & Hgt & HF_other).
           exists ts; split; [exact Hgt|].
           eapply ga_cells_preserve; [apply Nat.le_refl | auto | exact Hga_id | exact HF_other].
  - (* OpRingCreate *)
    inversion T; subst; cbn [exec_op safe_mstate].
    set (rid := length (rings h)).
    set (rho' := upd_ring rho (st_ring e) rid).
    set (h' := Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
                    (rings h ++ [RingEntry true 0]) (retired_rings h)
                    (frames h) (outcomes h)).
    assert (AG : val_agree e rho rho') by apply val_agree_upd_ring.
    assert (HG : heap_grows ga ga h h').
    { unfold heap_grows; cbn; repeat split; auto.
      - intros g0 ts E; exists ts; split; auto.
      - intros g0 cls E; exists cls; exact E.
      - intros r0 oc E; exists oc.
        rewrite nth_error_app1; [exact E | apply nth_error_Some; congruence]. }
    exists ga, rho', ar, (inc_ring e), (TRing (st_ring e) :: g),
           (inc_ring e), (Some (TRing (st_ring e) :: g)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor.
      * exists rid, 0; repeat split; auto.
        -- unfold rho', upd_ring; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', rid; cbn; apply nth_error_snoc_eq.
      * eapply ctx_matches_grow; [exact HG|].
        eapply ctx_matches_ext; [exact W | exact AG | | exact M]; auto.
    + split.
      * eapply typed_k_mono_now; [|exact LE_op].
        eapply typed_k_grow; [exact HG|].
        eapply typed_k_ext; [exact HK | exact AG | auto].
      * destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
        constructor; cbn; auto.
        -- intro r0; cbn. rewrite length_app; cbn; rewrite Nat.add_1_r.
           exact (ledger_issue_step (stack_ring_own vs) (k_ring_own k)
                    (count_uses (retired_rings h)) (length (rings h)) r0 (HRN r0)).
        -- intro r0. destruct (Nat.lt_ge_cases r0 (length (rings h))) as [LT | GE].
           ++ rewrite nth_error_snoc_lt by exact LT. exact (HRO r0).
           ++ destruct (Nat.eq_dec r0 (length (rings h))) as [-> | NE].
              ** rewrite nth_error_snoc_eq.
                 specialize (HRO (length (rings h))).
                 destruct (nth_error (rings h) (length (rings h))) eqn:EN.
                 --- exfalso; assert (length (rings h) < length (rings h))
                       by (apply nth_error_Some; congruence); lia.
                 --- lia.
              ** assert (NONE : nth_error (rings h ++ [RingEntry true 0]) r0 = None)
                   by (apply nth_error_None; rewrite length_app; cbn; lia).
                 rewrite NONE.
                 assert (NONE0 : nth_error (rings h) r0 = None)
                   by (apply nth_error_None; lia).
                 specialize (HRO r0); rewrite NONE0 in HRO; exact HRO.
        -- intros g0 cls E.
           destruct (HGC _ _ E) as (tys & Hgt & HF2).
           exists tys; split; [exact Hgt|].
           eapply ga_cells_preserve; [apply Nat.le_refl | | | exact HF2].
           ++ destruct AG as (AR & _); exact AR.
           ++ intros gx ts Ex; exists ts; split; auto.
  - (* OpReserve *)
    destruct g as [|rt rest]; [discriminate|].
    destruct rt; try discriminate.
    inversion T; subst.
    inversion M as [|vr ? rest_vs ? HVR MR]; subst.
    destruct HVR as (rid & outc & -> & HR & HN).
    cbn [exec_op]; rewrite HN.
    destruct b; cbn [safe_mstate].
    + set (tid := next_pkt h).
      set (h' := Heap (S tid) (retired_pkts h) (arenas h) (retired_arenas h)
                      (update_nth rid (RingEntry true (S outc)) (rings h))
                      (retired_rings h) (frames h) (outcomes h)).
      assert (RLT : rid < length (rings h)) by (apply nth_error_Some; congruence).
      assert (HG : heap_grows ga ga h h').
      { unfold heap_grows; cbn; repeat split; auto.
        - intros g0 ts E; exists ts; split; auto.
        - intros g0 cls E; exists cls; exact E.
        - intros r0 oc E. destruct (Nat.eq_dec rid r0) as [-> | NE].
          + exists (S outc); now apply nth_error_update_eq.
          + exists oc; rewrite nth_error_update_neq by exact NE; exact E. }
      exists ga, rho, ar, e', (TOptional (TPkt ring (PSLive false)) :: TRing ring :: rest),
             e', (Some (TOptional (TPkt ring (PSLive false)) :: TRing ring :: rest)).
      split; [exact W'|]. split; [constructor|].
      split.
      * constructor.
        -- right; exists (VPkt tid rid true false); split; [reflexivity|].
           exists tid, rid, true, false; repeat split; auto.
           exists (S outc); unfold h'; cbn; now apply nth_error_update_eq.
        -- constructor.
           ++ exists rid, (S outc); repeat split; auto.
              unfold h'; cbn; now apply nth_error_update_eq.
           ++ eapply ctx_matches_grow; eassumption.
      * split; [eapply typed_k_grow; eassumption|].
        destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
        constructor; cbn; auto.
        -- intro i. exact (ledger_issue_step (stack_pkt (VRing rid true :: rest_vs))
                             (k_pkt k) (count_uses (retired_pkts h)) (next_pkt h) i (HP i)).
        -- intro r0; cbn; rewrite length_update_nth; exact (HRN r0).
        -- intro r0; specialize (HRO r0); cbn in HRO.
           destruct (Nat.eq_dec rid r0) as [-> | NE].
           ++ rewrite HN in HRO. rewrite nth_error_update_eq by exact RLT.
              unfold mhit; rewrite Nat.eqb_refl; lia.
           ++ rewrite nth_error_update_neq by exact NE.
              unfold mhit.
              destruct (rid =? r0) eqn:ER; [apply Nat.eqb_eq in ER; congruence|].
              destruct (nth_error (rings h) r0) as [[[] oc]|]; lia.
        -- intros g0 cls E.
           destruct (HGC _ _ E) as (tys & Hgt & HF2).
           exists tys; split; [exact Hgt|].
           eapply ga_cells_preserve; [apply Nat.le_refl | auto | | exact HF2].
           intros gx ts Ex; exists ts; split; auto.
    + exists ga, rho, ar, e', (TOptional (TPkt ring (PSLive false)) :: TRing ring :: rest),
             e', (Some (TOptional (TPkt ring (PSLive false)) :: TRing ring :: rest)).
      split; [exact W'|]. split; [constructor|].
      split.
      * constructor; [left; reflexivity | constructor; [exists rid, outc; auto | exact MR]].
      * split; [exact HK | same_hwf HWF].
  - (* OpReadHeader *)
    destruct g as [|pt rest]; [discriminate|].
    destruct pt; try discriminate. destruct st; try discriminate.
    inversion T; subst.
    inversion M as [|vp ? rest_vs ? HVP MR]; subst.
    destruct HVP as (tid & rid & lv & cs & -> & HR & -> & HC & outc & HN).
    cbn [exec_op]; rewrite HN; cbn [safe_mstate].
    exists ga, rho, ar, e', (TInt :: TPkt ring (PSLive csum) :: rest),
           e', (Some (TInt :: TPkt ring (PSLive csum) :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor; [exists 1; reflexivity|].
      constructor; [exists tid, rid, true, cs; repeat split; auto; exists outc; exact HN | exact MR].
    + split; [exact HK | same_hwf HWF].
  - (* OpWritePayload *)
    destruct g as [|pt rest]; [discriminate|].
    destruct pt; try discriminate. destruct st; try discriminate.
    inversion T; subst.
    inversion M as [|vp ? rest_vs ? HVP MR]; subst.
    destruct HVP as (tid & rid & lv & cs & -> & HR & -> & _ & outc & HN).
    cbn [exec_op]; rewrite HN; cbn [safe_mstate].
    exists ga, rho, ar, e', (TPkt ring (PSLive false) :: rest),
           e', (Some (TPkt ring (PSLive false) :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor; [exists tid, rid, true, false; repeat split; auto; exists outc; exact HN | exact MR].
    + split; [exact HK | same_hwf HWF].
  - (* OpSealChecksum *)
    destruct g as [|pt rest]; [discriminate|].
    destruct pt; try discriminate. destruct st; try discriminate.
    inversion T; subst.
    inversion M as [|vp ? rest_vs ? HVP MR]; subst.
    destruct HVP as (tid & rid & lv & cs & -> & HR & -> & _ & outc & HN).
    cbn [exec_op]; rewrite HN; cbn [safe_mstate].
    exists ga, rho, ar, e', (TPkt ring (PSLive true) :: rest),
           e', (Some (TPkt ring (PSLive true) :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor; [exists tid, rid, true, true; repeat split; auto; exists outc; exact HN | exact MR].
    + split; [exact HK | same_hwf HWF].
  - (* OpAbortPkt *)
    destruct g as [|pt g1]; [discriminate|].
    destruct pt; try discriminate. destruct st; try discriminate.
    destruct g1 as [|rt rest]; [discriminate|].
    destruct rt; try discriminate.
    destruct (ring =? ring0) eqn:RE; [|discriminate].
    apply Nat.eqb_eq in RE; subst ring0.
    inversion T; subst.
    inversion M as [|vp ? vs1 ? HVP M1]; subst.
    inversion M1 as [|vr ? rest_vs ? HVR MR]; subst.
    destruct HVP as (tid & prid & lv & cs & -> & HR1 & -> & _ & _).
    destruct HVR as (rrid & outc & -> & HR2 & HN).
    assert (HEQ : prid = rrid) by congruence; rewrite HEQ in *; clear HEQ prid.
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    assert (RLT : rrid < length (rings h)) by (apply nth_error_Some; congruence).
    assert (OUT_POS : exists outc', outc = S outc').
    { specialize (HRO rrid); rewrite HN in HRO; cbn in HRO.
      unfold mhit in HRO; rewrite Nat.eqb_refl in HRO.
      destruct outc; [lia | exists outc; reflexivity]. }
    destruct OUT_POS as [outc' ->].
    cbn [exec_op]; rewrite Nat.eqb_refl, HN; cbn [safe_mstate].
    set (h' := Heap (next_pkt h) (tid :: retired_pkts h)
                    (arenas h) (retired_arenas h)
                    (update_nth rrid (RingEntry true outc') (rings h))
                    (retired_rings h) (frames h) (outcomes h)).
    assert (HG : heap_grows ga ga h h').
    { unfold heap_grows; cbn; repeat split; auto.
      - intros g0 ts E; exists ts; split; auto.
      - intros g0 cls E; exists cls; exact E.
      - intros r0 oc E. destruct (Nat.eq_dec rrid r0) as [-> | NE].
        + exists outc'; now apply nth_error_update_eq.
        + exists oc; rewrite nth_error_update_neq by exact NE; exact E. }
    exists ga, rho, ar, e', (TPkt ring PSSpent :: TRing ring :: rest),
           e', (Some (TPkt ring PSSpent :: TRing ring :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor; [exists tid, rrid, false, false; auto|].
      constructor.
      * exists rrid, outc'; repeat split; auto.
        unfold h'; cbn; now apply nth_error_update_eq.
      * eapply ctx_matches_grow; eassumption.
    + split; [eapply typed_k_grow; eassumption|].
      constructor; cbn; auto.
      * intro i. exact (ledger_retire_step (stack_pkt (VRing rrid true :: rest_vs))
                          (k_pkt k) (count_uses (retired_pkts h)) (next_pkt h) tid i (HP i)).
      * intro r0; cbn; rewrite length_update_nth; exact (HRN r0).
      * intro r0; specialize (HRO r0); cbn in HRO.
        destruct (Nat.eq_dec rrid r0) as [-> | NE].
        -- rewrite HN in HRO; rewrite nth_error_update_eq by exact RLT.
           unfold mhit in HRO; rewrite Nat.eqb_refl in HRO; lia.
        -- rewrite nth_error_update_neq by exact NE.
           unfold mhit in HRO.
           destruct (rrid =? r0) eqn:ER; [apply Nat.eqb_eq in ER; congruence | exact HRO].
      * intros g0 cls E.
        destruct (HGC _ _ E) as (tys & Hgt & HF2).
        exists tys; split; [exact Hgt|].
        eapply ga_cells_preserve; [apply Nat.le_refl | auto | | exact HF2].
        intros gx ts Ex; exists ts; split; auto.
  - (* OpTrySubmit *)
    destruct g as [|pt g1]; [discriminate|].
    destruct pt; try discriminate. destruct st; try discriminate.
    destruct csum; try discriminate.
    destruct g1 as [|rt rest]; [discriminate|].
    destruct rt; try discriminate.
    destruct (ring =? ring0) eqn:RE; [|discriminate].
    apply Nat.eqb_eq in RE; subst ring0.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ W1].
    apply andb_true_iff in W1 as [_ WR].
    inversion T; subst.
    inversion M as [|vp ? vs1 ? HVP M1]; subst.
    inversion M1 as [|vr ? rest_vs ? HVR MR]; subst.
    destruct HVP as (tid & prid & lv & cs & -> & HR1 & -> & HC & _).
    pose proof (HC eq_refl) as ->.
    destruct HVR as (rrid & outc & -> & HR2 & HN).
    assert (HEQ : prid = rrid) by congruence; rewrite HEQ in *; clear HEQ prid.
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    assert (RLT : rrid < length (rings h)) by (apply nth_error_Some; congruence).
    assert (OUT_POS : exists outc', outc = S outc').
    { specialize (HRO rrid); rewrite HN in HRO; cbn in HRO.
      unfold mhit in HRO; rewrite Nat.eqb_refl in HRO.
      destruct outc; [lia | exists outc; reflexivity]. }
    destruct OUT_POS as [outc' ->].
    cbn [exec_op]; rewrite Nat.eqb_refl, HN.
    set (dstep := length (outcomes h)).
    set (rho' := upd_step rho (st_step e) dstep).
    assert (AG : val_agree e rho rho') by apply val_agree_upd_step.
    assert (MR_ext : ctx_matches ga rho' h rest_vs rest)
      by (eapply ctx_matches_ext; [exact WR | exact AG | | exact MR]; auto).
    assert (HK_ext : typed_k ret ga rho' h e ar (inc_step e)
                       (Some (TRes (st_step e) :: TPkt ring (PSPending (st_step e) true) :: TRing ring :: rest)) k)
      by (eapply typed_k_ext; [exact HK | exact AG | auto]).
    destruct b; cbn [safe_mstate].
    + set (h' := Heap (next_pkt h) (tid :: retired_pkts h)
                      (arenas h) (retired_arenas h)
                      (update_nth rrid (RingEntry true outc') (rings h))
                      (retired_rings h) (frames h) (outcomes h ++ [true])).
      assert (HG : heap_grows ga ga h h').
      { unfold heap_grows; cbn; repeat split; auto.
        - intros g0 ts E; exists ts; split; auto.
        - intros g0 cls E; exists cls; exact E.
        - intros r0 oc E. destruct (Nat.eq_dec rrid r0) as [-> | NE].
          + exists outc'; now apply nth_error_update_eq.
          + exists oc; rewrite nth_error_update_neq by exact NE; exact E.
        - intros d b0 E; rewrite nth_error_app1; [exact E | apply nth_error_Some; congruence]. }
      exists ga, rho', ar, (inc_step e),
             (TRes (st_step e) :: TPkt ring (PSPending (st_step e) true) :: TRing ring :: rest),
             (inc_step e),
             (Some (TRes (st_step e) :: TPkt ring (PSPending (st_step e) true) :: TRing ring :: rest)).
      split; [exact W'|]. split; [constructor|].
      split.
      * constructor.
        -- exists dstep, true; repeat split; auto.
           ++ unfold rho', upd_step; cbn; now rewrite Nat.eqb_refl.
           ++ unfold h', dstep; cbn; apply nth_error_snoc_eq.
        -- constructor.
           ++ exists tid, rrid, false, false; split; [reflexivity|]; split; [exact HR1|].
              exists dstep, true; repeat split; auto.
              ** unfold rho', upd_step; cbn; now rewrite Nat.eqb_refl.
              ** unfold h', dstep; cbn; apply nth_error_snoc_eq.
           ++ constructor.
              ** exists rrid, outc'; repeat split; auto.
                 unfold h'; cbn; now apply nth_error_update_eq.
              ** eapply ctx_matches_grow; eassumption.
      * split.
        -- eapply typed_k_mono_now; [|exact LE_op].
           eapply typed_k_grow; [exact HG | exact HK_ext].
        -- constructor; cbn; auto.
           ++ intro i. exact (ledger_retire_step (stack_pkt (VRing rrid true :: rest_vs))
                                (k_pkt k) (count_uses (retired_pkts h)) (next_pkt h) tid i (HP i)).
           ++ intro r0; cbn; rewrite length_update_nth; exact (HRN r0).
           ++ intro r0; specialize (HRO r0); cbn in HRO.
              destruct (Nat.eq_dec rrid r0) as [-> | NE].
              ** rewrite HN in HRO; rewrite nth_error_update_eq by exact RLT.
                 unfold mhit in HRO; rewrite Nat.eqb_refl in HRO; lia.
              ** rewrite nth_error_update_neq by exact NE.
                 unfold mhit in HRO.
                 destruct (rrid =? r0) eqn:ER; [apply Nat.eqb_eq in ER; congruence | exact HRO].
           ++ intros g0 cls E.
              destruct (HGC _ _ E) as (tys & Hgt & HF2).
              exists tys; split; [exact Hgt|].
              eapply ga_cells_preserve; [apply Nat.le_refl | | | exact HF2].
              ** destruct AG as (AR & _); exact AR.
              ** intros gx ts Ex; exists ts; split; auto.
    + set (h' := Heap (next_pkt h) (retired_pkts h)
                      (arenas h) (retired_arenas h)
                      (rings h) (retired_rings h)
                      (frames h) (outcomes h ++ [false])).
      assert (HG : heap_grows ga ga h h').
      { unfold heap_grows; cbn; repeat split; auto.
        - intros g0 ts E; exists ts; split; auto.
        - intros g0 cls E; exists cls; exact E.
        - intros r0 oc E; exists oc; exact E.
        - intros d b0 E; rewrite nth_error_app1; [exact E | apply nth_error_Some; congruence]. }
      exists ga, rho', ar, (inc_step e),
             (TRes (st_step e) :: TPkt ring (PSPending (st_step e) true) :: TRing ring :: rest),
             (inc_step e),
             (Some (TRes (st_step e) :: TPkt ring (PSPending (st_step e) true) :: TRing ring :: rest)).
      split; [exact W'|]. split; [constructor|].
      split.
      * constructor.
        -- exists dstep, false; repeat split; auto.
           ++ unfold rho', upd_step; cbn; now rewrite Nat.eqb_refl.
           ++ unfold h', dstep; cbn; apply nth_error_snoc_eq.
        -- constructor.
           ++ exists tid, rrid, true, true; split; [reflexivity|]; split; [exact HR1|].
              exists dstep, false; repeat split; auto.
              ** unfold rho', upd_step; cbn; now rewrite Nat.eqb_refl.
              ** unfold h', dstep; cbn; apply nth_error_snoc_eq.
              ** exists (S outc'); exact HN.
           ++ constructor; [exists rrid, (S outc'); auto | eapply ctx_matches_grow; eassumption].
      * split.
        -- eapply typed_k_mono_now; [|exact LE_op].
           eapply typed_k_grow; [exact HG | exact HK_ext].
        -- constructor; cbn; auto.
           intros g0 cls E.
           destruct (HGC _ _ E) as (tys & Hgt & HF2).
           exists tys; split; [exact Hgt|].
           eapply ga_cells_preserve; [apply Nat.le_refl | | | exact HF2].
           ++ destruct AG as (AR & _); exact AR.
           ++ intros gx ts Ex; exists ts; split; auto.
  - (* OpVecNew *)
    destruct (wf_ty e elem && surface_ty elem); [|discriminate].
    inversion T; subst; cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', (TVec elem true :: g), e', (Some (TVec elem true :: g)).
    split; [exact W'|]. split; [constructor|].
    split; [constructor; [exists []; repeat split; auto | exact M]|].
    split; [exact HK | same_hwf HWF].
  - (* OpVecPush *)
    destruct g as [|a g1]; [discriminate|].
    destruct g1 as [|vt rest]; [discriminate|].
    destruct vt; try discriminate.
    destruct (fits_ty a vt && can_move a) eqn:OK; [|discriminate].
    apply andb_true_iff in OK as [FT _].
    inversion T; subst.
    inversion M as [|vv ? vs1 ? HVV M1]; subst.
    inversion M1 as [|vvec ? rest_vs ? HVEC MR]; subst.
    destruct HVEC as (elems & -> & _ & HF).
    cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', (TVec vt false :: rest), e', (Some (TVec vt false :: rest)).
    split; [exact W'|]. split; [constructor|].
    split.
    + constructor; [|exact MR].
      exists (vv :: elems); repeat split; auto; [discriminate|].
      constructor; [eapply fits_ty_sound; eassumption | exact HF].
    + split; [exact HK|].
      eapply heap_wf_same_counters; [| | | | | |exact HWF]; intro x;
        cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
             k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
        [rewrite !val_pkt_vec | rewrite !val_ring_out_vec | rewrite !val_arena_vec |
         rewrite !val_ring_own_vec | rewrite !val_cap_vec | rewrite !val_locked_vec];
        cbn; lia.
  - (* OpVecIntoEmpty *)
    destruct g as [|vt rest]; [discriminate|].
    destruct vt; try discriminate. destruct known_empty; try discriminate.
    inversion T; subst.
    inversion M as [|vvec ? rest_vs ? HVEC MR]; subst.
    destruct HVEC as (elems & -> & HKE & _).
    pose proof (HKE eq_refl) as ->.
    cbn [exec_op safe_mstate].
    exists ga, rho, ar, e', g', e', (Some g').
    split; [exact W'|]. split; [constructor|].
    split; [exact MR | split; [exact HK | same_hwf HWF]].
Qed.

(** Main type preservation theorem across all small-step transitions. *)
Theorem core_preservation ret s1 s2 :
  safe_mstate ret s1 -> mstep s1 s2 -> safe_mstate ret s2.
Proof.
  intros SAFE STEP. destruct STEP as [b s k vs h].
  destruct SAFE as (ga & rho & ar & e & g & e' & out & W & TS & M & HK & HWF).
  destruct TS.
  - (* CTySkip *)
    cbn [madvance].
    eapply step_skip_safe; [exact HK | apply env_le_refl | reflexivity | exact M | exact HWF].
  - (* CTyOp *)
    cbn [madvance]. eapply exec_op_safe; eassumption.
  - (* CTySeq *)
    cbn [madvance safe_mstate].
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 W) as (_ & _ & W1).
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    exists ga, rho, ar, e, g, e1, (Some g1).
    split; [exact W|]. split; [exact TS1|]. split; [exact M|].
    split; [eapply TK_Seq; eassumption | constructor; auto].
  - (* CTyReturn *)
    unfold valid_return in H0. destruct g as [|a rest]; [discriminate|].
    apply andb_true_iff in H0 as [H1 DR].
    apply andb_true_iff in H1 as [_ FT].
    inversion M as [|v ? rest_vs ? HV MR]; subst.
    pose proof (typed_k_allow_ret _ _ _ _ _ _ _ _ _ HK eq_refl) as KS.
    destruct (kseq_zero _ KS) as (K1 & K2 & K3 & K4 & _).
    destruct (droppable_ctx_zero _ _ _ _ _ MR DR) as (Z1 & _ & Z3 & Z4 & _).
    destruct HWF as [HP HAR HRN _ _ _ _ _].
    cbn [madvance]. rewrite KS. cbn [safe_mstate].
    exists ga, rho.
    split; [eapply fits_ty_sound; eassumption|].
    split; [intro i; specialize (HP i); cbn in HP |- *; rewrite Z1, K1 in HP; lia|].
    split; [intro x; specialize (HAR x); cbn in HAR |- *; rewrite Z3, K3 in HAR; lia|].
    intro r; specialize (HRN r); cbn in HRN |- *; rewrite Z4, K4 in HRN; lia.
  - (* CTyTrap *)
    cbn [madvance safe_mstate]; exact I.
  - (* CTyBranchAbsent *)
    inversion M as [|v ? rest_vs ? HV MR]; subst. cbn in HV; subst v.
    cbn [forallb] in W.
    cbn [madvance safe_mstate].
    exists ga, rho, ar, e, rest, e', o.
    split; [exact W | split; [exact TS | split; [exact MR | split; [exact HK | same_hwf HWF]]]].
  - (* CTyBranchPresent *)
    inversion M as [|v ? rest_vs ? HV MR]; subst.
    destruct HV as (w & -> & Hw).
    cbn [madvance safe_mstate].
    exists ga, rho, ar, e, (a :: rest), e', o.
    split; [exact W | split; [exact TS | split; [constructor; [exact Hw | exact MR] | split; [exact HK | same_hwf HWF]]]].
  - (* CTyBranchOptional *)
    inversion M as [|v ? rest_vs ? HV MR]; subst.
    cbn [forallb wf_ty] in W.
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 W) as (_ & F1 & _).
    apply andb_true_iff in W as [WA WR].
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 WR) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    destruct HV as [-> | (w & -> & Hw)]; cbn [madvance safe_mstate].
    + exists ga, rho, ar, e, rest, e2, o2.
      split; [exact WR|]. split; [exact TS2|]. split; [exact MR|].
      split; [eapply typed_k_join_right; eassumption | same_hwf HWF].
    + exists ga, rho, ar, e, (a :: rest), e1, o1.
      split; [cbn [forallb]; apply andb_true_iff; auto|].
      split; [exact TS1|].
      split; [constructor; [exact Hw | exact MR]|].
      split; [eapply typed_k_join_left; eassumption | same_hwf HWF].
  - (* CTyMatchRes *)
    inversion M as [|vr ? rest_vs ? HVR MR]; subst.
    destruct HVR as (dstep & sent & -> & HS & HO).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ WR].
    assert (WM : forall b0, forallb (wf_ty e) (map (resolve_ty step b0) rest) = true).
    { intro b0; clear -WR. induction rest as [|x xs IH]; cbn in *; auto.
      apply andb_true_iff in WR as [WX WXS]. apply andb_true_iff; split; [now apply resolve_ty_wf | auto]. }
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 (WM true)) as (_ & F1 & _).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 (WM false)) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    destruct sent; cbn [madvance safe_mstate].
    + exists ga, rho, ar, e, (map (resolve_ty step true) rest), e1, o1.
      split; [exact (WM true)|]. split; [exact TS1|].
      split; [eapply resolve_ctx_sound; eassumption|].
      split; [eapply typed_k_join_left; eassumption | same_hwf HWF].
    + exists ga, rho, ar, e, (map (resolve_ty step false) rest), e2, o2.
      split; [exact (WM false)|]. split; [exact TS2|].
      split; [eapply resolve_ctx_sound; eassumption|].
      split; [eapply typed_k_join_right; eassumption | same_hwf HWF].
  - (* CTyPopBranch *)
    inversion M as [|vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & _ & HF).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WS1 : forallb (wf_ty e) (elem :: TVec elem false :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    assert (WS2 : forallb (wf_ty e) (TVec elem true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 WS1) as (_ & F1 & _).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 WS2) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    destruct elems as [|x rest_e]; cbn [madvance safe_mstate].
    + exists ga, rho, ar, e, (TVec elem true :: rest), e2, o2.
      split; [exact WS2|]. split; [exact TS2|].
      split; [constructor; [exists []; repeat split; auto | exact MR]|].
      split; [eapply typed_k_join_right; eassumption | exact HWF].
    + inversion HF as [|? ? Hx Hrest_e]; subst.
      exists ga, rho, ar, e, (elem :: TVec elem false :: rest), e1, o1.
      split; [exact WS1|]. split; [exact TS1|].
      split.
      * constructor; [exact Hx|].
        constructor; [exists rest_e; repeat split; auto; discriminate | exact MR].
      * split; [eapply typed_k_join_left; eassumption|].
        eapply heap_wf_same_counters; [| | | | | |exact HWF]; intro y;
          cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
               k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
          [rewrite !val_pkt_vec | rewrite !val_ring_out_vec | rewrite !val_arena_vec |
           rewrite !val_ring_own_vec | rewrite !val_cap_vec | rewrite !val_locked_vec];
          cbn; lia.
  - (* CTyWhilePop *)
    inversion M as [|vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & _ & HF).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WS1 : forallb (wf_ty e) (elem :: TVec elem false :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    assert (WS2 : forallb (wf_ty e) (TVec elem true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    destruct elems as [|x rest_e]; cbn [madvance safe_mstate].
    + exists ga, rho, ar, e, (TVec elem true :: rest), e, (Some (TVec elem true :: rest)).
      split; [exact WS2|]. split; [constructor|].
      split; [constructor; [exists []; repeat split; auto | exact MR]|].
      split; [exact HK | exact HWF].
    + inversion HF as [|? ? Hx Hrest_e]; subst.
      exists ga, rho, false, e, (elem :: TVec elem false :: rest),
             e, (Some (TVec elem ke' :: rest)).
      split; [exact WS1|]. split; [exact TS|].
      split.
      * constructor; [exact Hx|].
        constructor; [exists rest_e; repeat split; auto; discriminate | exact MR].
      * split.
        -- eapply TK_WhilePop; [exact H | | exact TS | exact HK].
           cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto.
        -- eapply heap_wf_same_counters; [| | | | | |exact HWF]; intro y;
             cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
                  k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
             [rewrite !val_pkt_vec | rewrite !val_ring_out_vec | rewrite !val_arena_vec |
              rewrite !val_ring_own_vec | rewrite !val_cap_vec | rewrite !val_locked_vec];
             cbn; lia.
  - (* CTyRetry *)
    inversion M as [|vp ? vs1 ? HVP M1]; subst.
    inversion M1 as [|vr ? rest_vs ? HVR MR]; subst.
    destruct HVP as (tid & prid & lv & cs & -> & HR1 & -> & HC & _).
    pose proof (HC eq_refl) as ->.
    destruct HVR as (rrid & outc & -> & HR2 & HN).
    assert (HEQ : prid = rrid) by congruence; rewrite HEQ in *; clear HEQ prid.
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    assert (RLT : rrid < length (rings h)) by (apply nth_error_Some; congruence).
    assert (OUT_POS : exists outc', outc = S outc').
    { specialize (HRO rrid); rewrite HN in HRO; cbn in HRO.
      unfold mhit in HRO; rewrite Nat.eqb_refl in HRO.
      destruct outc; [lia | exists outc; reflexivity]. }
    destruct OUT_POS as [outc' ->].
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 W) as (_ & F1 & _).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 W) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    destruct lim as [|lim']; cbn [madvance]; rewrite Nat.eqb_refl, HN.
    + cbn [safe_mstate].
      exists ga, rho, ar, e, (TPkt r (PSLive true) :: TRing r :: rest), e2, o2.
      split; [exact W|]. split; [exact TS2|].
      split.
      * constructor; [exists tid, rrid, true, true; repeat split; auto; exists (S outc'); exact HN|].
        constructor; [exists rrid, (S outc'); auto | exact MR].
      * split; [eapply typed_k_join_right; eassumption | exact (HeapWf _ _ _ _ _ _ HP HAR HRN HRO HCAP HGL HGC HBF)].
    + destruct b; cbn [safe_mstate].
      * set (h' := Heap (next_pkt h) (tid :: retired_pkts h)
                        (arenas h) (retired_arenas h)
                        (update_nth rrid (RingEntry true outc') (rings h))
                        (retired_rings h) (frames h) (outcomes h)).
        assert (HG : heap_grows ga ga h h').
        { unfold heap_grows; cbn; repeat split; auto.
          - intros g0 ts E; exists ts; split; auto.
          - intros g0 cls E; exists cls; exact E.
          - intros r0 oc E. destruct (Nat.eq_dec rrid r0) as [-> | NE].
            + exists outc'; now apply nth_error_update_eq.
            + exists oc; rewrite nth_error_update_neq by exact NE; exact E. }
        exists ga, rho, ar, e, (TPkt r PSSpent :: TRing r :: rest), e1, o1.
        split; [exact W|]. split; [exact TS1|].
        split.
        -- constructor; [exists tid, rrid, false, false; auto|].
           constructor.
           ++ exists rrid, outc'; repeat split; auto.
              unfold h'; cbn; now apply nth_error_update_eq.
           ++ eapply ctx_matches_grow; eassumption.
        -- split.
           ++ eapply typed_k_grow; [exact HG | eapply typed_k_join_left; eassumption].
           ++ constructor; cbn; auto.
              ** intro i. exact (ledger_retire_step (stack_pkt (VRing rrid true :: rest_vs))
                                   (k_pkt k) (count_uses (retired_pkts h)) (next_pkt h) tid i (HP i)).
              ** intro r0; cbn; rewrite length_update_nth; exact (HRN r0).
              ** intro r0; specialize (HRO r0); cbn in HRO.
                 destruct (Nat.eq_dec rrid r0) as [-> | NE].
                 --- rewrite HN in HRO; rewrite nth_error_update_eq by exact RLT.
                     unfold mhit in HRO; rewrite Nat.eqb_refl in HRO; lia.
                 --- rewrite nth_error_update_neq by exact NE.
                     unfold mhit in HRO.
                     destruct (rrid =? r0) eqn:ER; [apply Nat.eqb_eq in ER; congruence | exact HRO].
              ** intros g0 cls E.
                 destruct (HGC _ _ E) as (tys & Hgt & HF2).
                 exists tys; split; [exact Hgt|].
                 eapply ga_cells_preserve; [apply Nat.le_refl | auto | | exact HF2].
                 intros gx ts Ex; exists ts; split; auto.
      * exists ga, rho, ar, e, (TPkt r (PSLive true) :: TRing r :: rest),
               (max_env e1 e2), o.
        split; [exact W|].
        split; [eapply CTyRetry; eassumption|].
        split.
        -- constructor; [exists tid, rrid, true, true; repeat split; auto; exists (S outc'); exact HN|].
           constructor; [exists rrid, (S outc'); auto | exact MR].
        -- split; [exact HK | exact (HeapWf _ _ _ _ _ _ HP HAR HRN HRO HCAP HGL HGC HBF)].
  - (* CTyWithUnique *)
    inversion M as [|va ? rest_vs ? HVA MR]; subst.
    destruct HVA as (gid & cells & -> & HR & HN).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WREG WR].
    assert (WB : forallb (wf_ty e) (TRegionCap reg :: TArena reg true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS WB) as (_ & _ & W_out).
    cbn [forallb wf_ty] in W_out. apply andb_true_iff in W_out as [_ W_out2].
    apply Nat.ltb_lt in WREG.
    cbn [madvance]; rewrite HN; cbn [safe_mstate].
    exists ga, rho, false, e, (TRegionCap reg :: TArena reg true :: rest),
           e', (Some (TRegionCap reg :: TArena reg true :: rest')).
    split; [exact WB|]. split; [exact TS|].
    split.
    + constructor; [exists gid, cells; auto|].
      constructor; [exists gid, cells; auto | exact MR].
    + split.
      * eapply TK_Unique; eassumption.
      * destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
        constructor; auto.
        intro x; specialize (HCAP x); cbn in HCAP |- *; lia.
  - (* CTyWithBorrow *)
    inversion M as [|v ? rest_vs ? HV MR]; subst.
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
    assert (W_outer : forallb (wf_ty (restore_frame e e')) (a :: rest') = true).
    { pose proof (CTyWithBorrow false ret e e' a rest rest' body H TS H0) as T_full.
      assert (W_in : forallb (wf_ty e) (a :: rest) = true)
        by (cbn [forallb]; apply andb_true_iff; auto).
      destruct (typed_stmt_wf _ _ _ _ _ _ _ T_full W_in) as (_ & _ & WO); exact WO. }
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    cbn [madvance safe_mstate].
    exists ga, rho', false, (inc_frame e),
           (TRef fid_s a :: TBorrowed fid_s a :: rest),
           e', (Some (TBorrowed fid_s a :: rest')).
    split; [exact WB|]. split; [exact TS|].
    split.
    + constructor.
      * split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
      * constructor; [|exact MR'].
        split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
    + split.
      * eapply TK_Borrow with (ar_outer := ar).
        -- cbn; lia.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- intros f LF. unfold rho', upd_frame; cbn.
           destruct (f =? fid_s) eqn:EF; [apply Nat.eqb_eq in EF; lia | exact (HBF f LF)].
        -- exact (wf_ty_frame_lt _ _ WA).
        -- exact H0.
        -- exact W_outer.
        -- unfold fid_s.
           replace (with_frame (st_frame e) (inc_frame e)) with e
             by (destruct e; reflexivity).
           eapply typed_k_grow; [exact HG|].
           eapply typed_k_ext; [exact HK | exact AG | auto].
      * constructor; cbn; auto.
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
              pose proof (HBF f H1); lia.
  - (* CTyWithElemMut *)
    inversion M as [|vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & HKE & HF).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WB : forallb (wf_ty e) (elem :: rest) = true)
      by (cbn [forallb]; apply andb_true_iff; auto).
    pose proof (CTyWithElemMut false ret e e' idx elem ke rest rest' body H TS) as T_full.
    assert (W_in : forallb (wf_ty e) (TVec elem ke :: rest) = true)
      by (cbn [forallb wf_ty]; apply andb_true_iff; auto).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ T_full W_in) as (_ & _ & W_out).
    cbn [madvance].
    destruct (split_nth idx elems) as [[[before ev] after]|] eqn:SP; [|exact I].
    pose proof (split_nth_spec _ _ _ _ _ SP) as HEQ.
    destruct (Forall_split_nth _ _ _ _ _ _ HF SP) as (Hbef & Hev & Haft).
    assert (NK : ke = true -> False).
    { intros K; specialize (HKE K); subst elems.
      destruct before; discriminate. }
    cbn [safe_mstate].
    exists ga, rho, false, e, (elem :: rest), e', (Some (elem :: rest')).
    split; [exact WB|]. split; [exact TS|].
    split; [constructor; [exact Hev | exact MR]|].
    split.
    + eapply TK_ElemMut; eassumption.
    + eapply heap_wf_same_counters; [| | | | | |exact HWF]; intro x; subst elems;
        cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
             k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
        [rewrite val_pkt_vec, stack_pkt_app |
         rewrite val_ring_out_vec, stack_ring_out_app |
         rewrite val_arena_vec, stack_arena_app |
         rewrite val_ring_own_vec, stack_ring_own_app |
         rewrite val_cap_vec, stack_cap_app |
         rewrite val_locked_vec, stack_locked_app]; cbn; lia.
  - (* CTyWithUniqueTrap *)
    inversion M as [|va ? rest_vs ? HVA MR]; subst.
    destruct HVA as (gid & cells & -> & HR & HN).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WREG WR].
    assert (WB : forallb (wf_ty e) (TRegionCap reg :: TArena reg true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    apply Nat.ltb_lt in WREG.
    cbn [madvance]; rewrite HN; cbn [safe_mstate].
    exists ga, rho, false, e, (TRegionCap reg :: TArena reg true :: rest),
           e', None.
    split; [exact WB|]. split; [exact TS|].
    split.
    + constructor; [exists gid, cells; auto|].
      constructor; [exists gid, cells; auto | exact MR].
    + split.
      * apply TK_Aborted.
      * destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
        constructor; auto.
        intro x; specialize (HCAP x); cbn in HCAP |- *; lia.
  - (* CTyWithBorrowTrap *)
    inversion M as [|v ? rest_vs ? HV MR]; subst.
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
    destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
    cbn [madvance safe_mstate].
    exists ga, rho', false, (inc_frame e),
           (TRef fid_s a :: TBorrowed fid_s a :: rest),
           e', None.
    split; [exact WB|]. split; [exact TS|].
    split.
    + constructor.
      * split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
      * constructor; [|exact MR'].
        split; [exact H|]. exists fid_d, v; repeat split; auto.
        -- unfold rho', upd_frame; cbn; now rewrite Nat.eqb_refl.
        -- unfold h', fid_d; cbn; apply nth_error_snoc_eq.
    + split.
      * apply TK_Aborted.
      * constructor; cbn; auto.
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
              assert (LF0 : f < st_frame e) by (unfold fid_s in *; lia).
              pose proof (HBF f LF0); lia.
  - (* CTyWithElemMutTrap *)
    inversion M as [|vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & HKE & HF).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WB : forallb (wf_ty e) (elem :: rest) = true)
      by (cbn [forallb]; apply andb_true_iff; auto).
    cbn [madvance].
    destruct (split_nth idx elems) as [[[before ev] after]|] eqn:SP; [|exact I].
    pose proof (split_nth_spec _ _ _ _ _ SP) as HEQ.
    destruct (Forall_split_nth _ _ _ _ _ _ HF SP) as (Hbef & Hev & Haft).
    cbn [safe_mstate].
    exists ga, rho, false, e, (elem :: rest), e', None.
    split; [exact WB|]. split; [exact TS|].
    split; [constructor; [exact Hev | exact MR]|].
    split.
    + apply TK_Aborted.
    + eapply heap_wf_same_counters; [| | | | | |exact HWF]; intro x; subst elems;
        cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
             k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
        [rewrite val_pkt_vec, stack_pkt_app |
         rewrite val_ring_out_vec, stack_ring_out_app |
         rewrite val_arena_vec, stack_arena_app |
         rewrite val_ring_own_vec, stack_ring_own_app |
         rewrite val_cap_vec, stack_cap_app |
         rewrite val_locked_vec, stack_locked_app]; cbn; lia.
  - (* CTyWhilePopTrap *)
    inversion M as [|vv ? rest_vs ? HVV MR]; subst.
    destruct HVV as (elems & -> & _ & HF).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WS1 : forallb (wf_ty e) (elem :: TVec elem false :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    assert (WS2 : forallb (wf_ty e) (TVec elem true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    destruct elems as [|x rest_e]; cbn [madvance safe_mstate].
    + exists ga, rho, ar, e, (TVec elem true :: rest), e, (Some (TVec elem true :: rest)).
      split; [exact WS2|]. split; [constructor|].
      split; [constructor; [exists []; repeat split; auto | exact MR]|].
      split; [exact HK | exact HWF].
    + inversion HF as [|? ? Hx Hrest_e]; subst.
      exists ga, rho, false, e, (elem :: TVec elem false :: rest),
             eb, None.
      split; [exact WS1|]. split; [exact TS|].
      split.
      * constructor; [exact Hx|].
        constructor; [exists rest_e; repeat split; auto; discriminate | exact MR].
      * split.
        -- apply TK_Aborted.
        -- eapply heap_wf_same_counters; [| | | | | |exact HWF]; intro y;
             cbn [stack_pkt stack_ring_out stack_arena stack_ring_own stack_cap stack_locked
                  k_pkt k_ring_out k_arena k_ring_own k_cap k_locked];
             [rewrite !val_pkt_vec | rewrite !val_ring_out_vec | rewrite !val_arena_vec |
              rewrite !val_ring_own_vec | rewrite !val_cap_vec | rewrite !val_locked_vec];
             cbn; lia.
  - (* CTyRingTryDestroy *)
    inversion M as [|vr ? rest_vs ? HVR MR]; subst.
    destruct HVR as (rid & outc & -> & HR & HN).
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WRN WR].
    assert (WS1 : forallb (wf_ty e) (TRingSpent :: rest) = true) by exact WR.
    assert (WS2 : forallb (wf_ty e) (TRing r :: rest) = true)
      by (cbn [forallb wf_ty]; apply andb_true_iff; auto).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS1 WS1) as (_ & F1 & _).
    destruct (typed_stmt_wf _ _ _ _ _ _ _ TS2 WS2) as (_ & F2 & _).
    assert (FE : st_frame e1 = st_frame e2) by congruence.
    cbn [madvance]; rewrite HN.
    destruct outc as [|outc']; cbn [safe_mstate].
    + destruct HWF as [HP HAR HRN HRO HCAP HGL HGC HBF].
      assert (RLT : rid < length (rings h)) by (apply nth_error_Some; congruence).
      assert (ZOWN : stack_ring_own rest_vs rid = 0 /\ k_ring_own k rid = 0).
      { specialize (HRN rid); cbn [stack_ring_own val_ring_own] in HRN; unfold mhit in HRN.
        rewrite Nat.eqb_refl in HRN. destruct (Nat.ltb_spec rid (length (rings h))); lia. }
      destruct ZOWN as [ZO_s ZO_k].
      assert (ZOUT : stack_ring_out rest_vs rid = 0 /\ k_ring_out k rid = 0).
      { specialize (HRO rid); rewrite HN in HRO; cbn in HRO; lia. }
      destruct ZOUT as [ZRO_s ZRO_k].
      set (h' := Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
                      (update_nth rid (RingEntry false 0) (rings h))
                      (rid :: retired_rings h) (frames h) (outcomes h)).
      exists ga, rho, ar, e, (TRingSpent :: rest), e1, o1.
      split; [exact WS1|]. split; [exact TS1|].
      split.
      * constructor; [exists rid; reflexivity | eapply ctx_matches_kill_ring; eassumption].
      * split.
        -- eapply typed_k_kill_ring; [exact ZO_k | exact ZRO_k | eapply typed_k_join_left; eassumption].
        -- constructor; cbn; auto.
           ++ intro r0; cbn; rewrite length_update_nth.
              exact (ledger_retire_step (stack_ring_own rest_vs) (k_ring_own k)
                       (count_uses (retired_rings h)) (length (rings h)) rid r0 (HRN r0)).
           ++ intro r0. destruct (Nat.eq_dec rid r0) as [-> | NE].
              ** rewrite nth_error_update_eq by exact RLT; lia.
              ** rewrite nth_error_update_neq by exact NE. exact (HRO r0).
           ++ intros g0 cls E.
              destruct (HGC _ _ E) as (tys & Hgt & HF2).
              exists tys; split; [exact Hgt|].
              eapply ga_cells_preserve; [apply Nat.le_refl | auto | | exact HF2].
              intros gx ts Ex; exists ts; split; auto.
    + exists ga, rho, ar, e, (TRing r :: rest), e2, o2.
      split; [exact WS2|]. split; [exact TS2|].
      split; [constructor; [exists rid, (S outc'); auto | exact MR]|].
      split; [eapply typed_k_join_right; eassumption | exact HWF].
Qed.

(** Initial state safety and end-to-end soundness corollaries. *)
Lemma initial_heap_wf : heap_wf [] empty_val empty_env [] [] empty_heap.
Proof.
  constructor; cbn.
  - intro i; destruct i; reflexivity.
  - intro g; destruct g; reflexivity.
  - intro r; destruct r; reflexivity.
  - intro r; destruct r; reflexivity.
  - intro g; reflexivity.
  - reflexivity.
  - intros gid cells E; destruct gid; discriminate.
  - intros f LF; lia.
Qed.

Theorem core_checked_reachable p st :
  check_prog p = true ->
  mreaches (minitial p) st ->
  safe_mstate (ret_ty p) st.
Proof.
  intros CP R. induction R as [|x y _ IH STEP]; [|eapply core_preservation; eassumption].
  apply check_prog_spec in CP as [CP _]. inversion CP as [e' TS _ | e' g' TS VR];
    cbn [minitial safe_mstate].
  - exists [], empty_val, true, empty_env, [], e', None.
    split; [reflexivity|]. split; [exact TS|]. split; [constructor|].
    split; [constructor | exact initial_heap_wf].
  - exists [], empty_val, true, empty_env, [], e', (Some g').
    split; [reflexivity|]. split; [exact TS|]. split; [constructor|].
    split; [now constructor | exact initial_heap_wf].
Qed.

Corollary core_no_fault p :
  check_prog p = true -> ~ mreaches (minitial p) MFault.
Proof.
  intros CP R. exact (core_checked_reachable p MFault CP R).
Qed.

Corollary core_progress p s k vs h :
  check_prog p = true ->
  mreaches (minitial p) (MRunning s k vs h) ->
  forall b,
    mstep (MRunning s k vs h) (madvance b s k vs h) /\
    madvance b s k vs h <> MFault.
Proof.
  intros CP R b. split; [constructor|].
  pose proof (core_checked_reachable p _ CP R) as SAFE.
  pose proof (core_preservation _ _ _ SAFE (MStep b s k vs h)) as NEXT.
  intros E; rewrite E in NEXT; exact NEXT.
Qed.

Corollary core_ticket_conservation p s k vs h :
  check_prog p = true ->
  mreaches (minitial p) (MRunning s k vs h) ->
  pkts_balanced vs k h.
Proof.
  intros CP R.
  destruct (core_checked_reachable p _ CP R)
    as (? & ? & ? & ? & ? & ? & ? & _ & _ & _ & _ & HWF).
  exact (hwf_pkts _ _ _ _ _ _ HWF).
Qed.

Corollary core_arena_conservation p s k vs h :
  check_prog p = true ->
  mreaches (minitial p) (MRunning s k vs h) ->
  arenas_balanced vs k h.
Proof.
  intros CP R.
  destruct (core_checked_reachable p _ CP R)
    as (? & ? & ? & ? & ? & ? & ? & _ & _ & _ & _ & HWF).
  exact (hwf_arenas _ _ _ _ _ _ HWF).
Qed.

Corollary core_ring_conservation p s k vs h :
  check_prog p = true ->
  mreaches (minitial p) (MRunning s k vs h) ->
  rings_balanced vs k h.
Proof.
  intros CP R.
  destruct (core_checked_reachable p _ CP R)
    as (? & ? & ? & ? & ? & ? & ? & _ & _ & _ & _ & HWF).
  exact (hwf_rings _ _ _ _ _ _ HWF).
Qed.

Corollary core_ring_quiescence p s k vs h rid :
  check_prog p = true ->
  mreaches (minitial p) (MRunning s k vs h) ->
  stack_ring_out vs rid + k_ring_out k rid > 0 ->
  exists outc, outc > 0 /\ nth_error (rings h) rid = Some (RingEntry true outc).
Proof.
  intros CP R POS.
  destruct (core_checked_reachable p _ CP R)
    as (? & ? & ? & ? & ? & ? & ? & _ & _ & _ & _ & HWF).
  pose proof (hwf_ring_out _ _ _ _ _ _ HWF rid) as HRO.
  destruct (nth_error (rings h) rid) as [[[] oc]|]; try lia.
  exists oc; split; [lia | reflexivity].
Qed.

Corollary core_return_accounting p v h :
  check_prog p = true ->
  mreaches (minitial p) (MReturned v h) ->
  (exists ga rho, val_has_type ga rho h v (ret_ty p)) /\
  pkts_balanced [v] [] h /\
  arenas_balanced [v] [] h /\
  rings_balanced [v] [] h.
Proof.
  intros CP R.
  destruct (core_checked_reachable p _ CP R) as (ga & rho & HV & HP & HA & HR).
  split; [exists ga, rho; exact HV | auto].
Qed.

Corollary core_issued_once vs k h i :
  pkts_balanced vs k h ->
  i < next_pkt h ->
  (stack_pkt vs i + k_pkt k i = 1 /\ count_uses (retired_pkts h) i = 0) \/
  (stack_pkt vs i + k_pkt k i = 0 /\ count_uses (retired_pkts h) i = 1).
Proof.
  intros B LT. specialize (B i). apply Nat.ltb_lt in LT; rewrite LT in B; lia.
Qed.

Print Assumptions core_checked_reachable.
Print Assumptions core_no_fault.
Print Assumptions core_progress.
Print Assumptions core_ticket_conservation.
Print Assumptions core_arena_conservation.
Print Assumptions core_ring_quiescence.
Print Assumptions core_return_accounting.
Print Assumptions core_issued_once.

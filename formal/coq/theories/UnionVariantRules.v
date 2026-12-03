From Coq Require Import List Arith.PeanoNat Bool Lia.
From ResourceCore Require Export OptionRepresentation.
Import ListNotations.

(** R09 Untagged Union and Explicit Tagged Variant Rules (C4):
    Mechanizes SS2.5-SS2.6 rules and acceptance scenarios L35-L40 and L84-L87
    on top of Core-Cap and OptionRepresentation (C2):
      - L35: Active-member read check on untagged unions (same size != access proof)
      - L36: Switching a union holding a linear ticket vs move-out + discharge + rebuild
      - L37: Overlapping-storage borrow lock preventing member switch until borrow ends
      - L38: Versioned finite tag invariants, tag narrowing, and stale-tag invalidation
      - L39: Named/indexed selection vs ambiguous type-based selection on duplicate types
      - L40: General n-member union and tagged-variant layout invariants
      - L84: Tag-driven deterministic cleanup, partial move, inactive skip, and Trap halt
      - L85: Conditional ownership routing across finite tagged branches
      - L86: Public named by-value match table, exhaustiveness, wildcard linear rejection
      - L87: Return-case postcondition contract (ensures case C) and wrapper propagation

    All theorems are proved without axioms or Admitted and audited by coqchk. *)

(** * 1. General n-Member Untagged Union State and Active-Member Rules (L35-L37) *)

Record union_member_spec := UMember {
  um_name : nat;
  um_ty : cty;
  um_layout : mem_layout
}.

Definition union_shape := list union_member_spec.

Inductive gen_union_val :=
| GUUninit
| GUActive (idx : nat) (payload : mval).

(** Static state tracked for an untagged union location:
    - [us_active]: known active member index (Some idx) or uninitialized/unknown (None)
    - [us_borrows]: count of live derived references locking the entire union storage *)
Record union_static := UStatic {
  us_active : option nat;
  us_borrows : nat
}.

Definition member_ty (shape : union_shape) (idx : nat) : option cty :=
  option_map um_ty (nth_error shape idx).

(** Runtime/static correspondence for an untagged union cell. *)
Definition gen_union_wf (ga : g_store) (rho : valuation) (h : mheap)
                        (shape : union_shape) (st : union_static)
                        (u : gen_union_val) : Prop :=
  match us_active st with
  | None => u = GUUninit
  | Some idx =>
      exists ty w,
        member_ty shape idx = Some ty /\
        u = GUActive idx w /\
        val_has_type ga rho h w ty
  end.

(** L35: Reading member [req] requires static proof that [us_active = Some req]. *)
Definition check_union_read (shape : union_shape) (st : union_static)
                            (req : nat) : option cty :=
  match us_active st with
  | Some idx =>
      if idx =? req then member_ty shape req else None
  | None => None
  end.

Definition exec_union_read (u : gen_union_val) (req : nat) : option mval :=
  match u with
  | GUActive idx w => if idx =? req then Some w else None
  | GUUninit => None
  end.

Theorem union_read_sound ga rho h shape st u req ty :
  gen_union_wf ga rho h shape st u ->
  check_union_read shape st req = Some ty ->
  exists w, exec_union_read u req = Some w /\ val_has_type ga rho h w ty.
Proof.
  unfold gen_union_wf, check_union_read, exec_union_read.
  destruct (us_active st) as [idx |]; [| intro; discriminate].
  intros [ty0 [w [Hty0 [-> Hw]]]] Hchk.
  destruct (Nat.eqb_spec idx req) as [-> | Hneq]; [| discriminate].
  rewrite Hchk in Hty0; inversion Hty0; subst.
  exists w; split; [reflexivity | exact Hw].
Qed.

Theorem union_read_wrong_member_rejected shape st idx req :
  us_active st = Some idx ->
  idx <> req ->
  check_union_read shape st req = None.
Proof.
  unfold check_union_read.
  intros -> Hneq.
  destruct (Nat.eqb_spec idx req); [contradiction | reflexivity].
Qed.

(** Moving out the active member transfers ownership and leaves [us_active = None]
    (uninitialized) and requires zero active borrows. *)
Definition check_union_take (shape : union_shape) (st : union_static)
                            (req : nat) : option (cty * union_static) :=
  if negb (us_borrows st =? 0) then None
  else
    match check_union_read shape st req with
    | Some ty => Some (ty, UStatic None 0)
    | None => None
    end.

Definition exec_union_take (u : gen_union_val) (req : nat)
  : option (mval * gen_union_val) :=
  match exec_union_read u req with
  | Some w => Some (w, GUUninit)
  | None => None
  end.

Theorem union_take_sound ga rho h shape st u req ty st' :
  gen_union_wf ga rho h shape st u ->
  check_union_take shape st req = Some (ty, st') ->
  exists w u',
    exec_union_take u req = Some (w, u') /\
    val_has_type ga rho h w ty /\
    gen_union_wf ga rho h shape st' u'.
Proof.
  unfold check_union_take, exec_union_take.
  intros Hwf Hchk.
  destruct (us_borrows st =? 0) eqn:Hb; [| discriminate].
  cbn in Hchk.
  destruct (check_union_read shape st req) as [ty0 |] eqn:Hrd; [| discriminate].
  inversion Hchk; subst.
  destruct (union_read_sound ga rho h shape st u req ty Hwf Hrd) as [w [Hexec Hw]].
  rewrite Hexec.
  exists w, GUUninit.
  split; [reflexivity | split; [exact Hw |]].
  unfold gen_union_wf; cbn; reflexivity.
Qed.

(** L36 & L37: Overwriting / switching to member [dst] requires:
    1. Zero active borrows locking the overlapping storage (L37).
    2. Old active member (if initialized) must be [droppable] (L36: linear
       payloads cannot be silently overwritten; they must be moved out first).
    3. New value has the declared type of member [dst]. *)
Definition check_union_switch (shape : union_shape) (st : union_static)
                              (dst : nat) (new_ty : cty) : option union_static :=
  if negb (us_borrows st =? 0) then None
  else
    let old_ok :=
      match us_active st with
      | None => true
      | Some old_idx =>
          match member_ty shape old_idx with
          | Some old_ty => droppable old_ty
          | None => false
          end
      end in
    if negb old_ok then None
    else
      match member_ty shape dst with
      | Some expected_ty =>
          if cty_eqb new_ty expected_ty then Some (UStatic (Some dst) 0) else None
      | None => None
      end.

Theorem union_switch_rejects_live_borrow shape st dst new_ty :
  0 < us_borrows st ->
  check_union_switch shape st dst new_ty = None.
Proof.
  unfold check_union_switch.
  intro Hpos.
  destruct (Nat.eqb_spec (us_borrows st) 0); [lia | reflexivity].
Qed.

Theorem union_switch_rejects_linear_active_member shape st old_idx old_ty dst new_ty :
  us_active st = Some old_idx ->
  member_ty shape old_idx = Some old_ty ->
  droppable old_ty = false ->
  check_union_switch shape st dst new_ty = None.
Proof.
  unfold check_union_switch.
  intros Hact Hty Hnd.
  destruct (us_borrows st =? 0); [| reflexivity].
  rewrite Hact, Hty, Hnd; reflexivity.
Qed.

Theorem union_switch_sound ga rho h shape st u dst new_ty w st' :
  gen_union_wf ga rho h shape st u ->
  val_has_type ga rho h w new_ty ->
  check_union_switch shape st dst new_ty = Some st' ->
  gen_union_wf ga rho h shape st' (GUActive dst w) /\
  (match u with
   | GUUninit => True
   | GUActive _ old_v =>
       (forall i, val_pkt old_v i = 0) /\
       (forall r, val_ring_out old_v r = 0) /\
       (forall g, val_arena old_v g = 0) /\
       (forall r, val_ring_own old_v r = 0) /\
       (forall g, val_cap old_v g = 0) /\
       (forall g, val_locked old_v g = 0)
   end).
Proof.
  unfold check_union_switch.
  intros Hwf Hw Hchk.
  destruct (us_borrows st =? 0) eqn:Hb; [| discriminate].
  cbn in Hchk.
  destruct (us_active st) as [old_idx |] eqn:Hact.
  - destruct (member_ty shape old_idx) as [old_ty |] eqn:Hold; [| discriminate].
    destruct (droppable old_ty) eqn:Hdrop; [| discriminate].
    cbn in Hchk.
    destruct (member_ty shape dst) as [exp_ty |] eqn:Hdst; [| discriminate].
    destruct (cty_eqb new_ty exp_ty) eqn:Heq; [| discriminate].
    apply cty_eqb_spec in Heq; subst.
    inversion Hchk; subst.
    split.
    + unfold gen_union_wf; cbn. exists exp_ty, w; auto.
    + unfold gen_union_wf in Hwf. rewrite Hact in Hwf.
      destruct Hwf as [ty0 [old_v [Hty0 [-> Hold_v]]]].
      rewrite Hold in Hty0; inversion Hty0; subst.
      eapply droppable_zero; eauto.
  - cbn in Hchk.
    destruct (member_ty shape dst) as [exp_ty |] eqn:Hdst; [| discriminate].
    destruct (cty_eqb new_ty exp_ty) eqn:Heq; [| discriminate].
    apply cty_eqb_spec in Heq; subst.
    inversion Hchk; subst.
    split.
    + unfold gen_union_wf; cbn. exists exp_ty, w; auto.
    + unfold gen_union_wf in Hwf. rewrite Hact in Hwf. subst; exact I.
Qed.

(** * 2. Versioned Finite Tag Invariants and Stale-Tag Invalidation (L38) *)

(** A finite tag map associates each union member index [0 .. n-1] with a
    distinct concrete tag constant (bijection on [0 .. n-1]). *)
Definition tag_map := list nat.

Fixpoint nat_mem (x : nat) (xs : list nat) : bool :=
  match xs with
  | [] => false
  | y :: rest => (x =? y) || nat_mem x rest
  end.

Fixpoint nodup_nats (xs : list nat) : bool :=
  match xs with
  | [] => true
  | x :: rest => negb (nat_mem x rest) && nodup_nats rest
  end.

Definition tag_map_valid (shape : union_shape) (tm : tag_map) : bool :=
  (length tm =? length shape) && nodup_nats tm.

(** A versioned tagged variant object carries its object identity, current
    storage version, runtime tag, and union storage cell. *)
Record tagged_obj := TaggedObj {
  tobj_id : nat;
  tobj_ver : nat;
  tobj_tag : nat;
  tobj_cell : gen_union_val
}.

(** Closed finite-tag invariant: runtime tag equals the tag assigned to the
    active member [idx], and the payload has [member_ty shape idx]. *)
Definition finite_tag_invariant (ga : g_store) (rho : valuation) (h : mheap)
                                (shape : union_shape) (tm : tag_map)
                                (obj : tagged_obj) : Prop :=
  tag_map_valid shape tm = true /\
  exists idx ty w,
    nth_error tm idx = Some (tobj_tag obj) /\
    member_ty shape idx = Some ty /\
    tobj_cell obj = GUActive idx w /\
    val_has_type ga rho h w ty.

(** A recorded tag observation pins both the observed object identity and its
    exact storage version (SS2.6, SS4.2-SS4.3, L38). *)
Record tag_obs := TagObs {
  obs_obj_id : nat;
  obs_ver : nat;
  obs_tag : nat
}.

Definition obs_valid_for (obs : tag_obs) (obj : tagged_obj) : bool :=
  (obs_obj_id obs =? tobj_id obj) && (obs_ver obs =? tobj_ver obj).

Lemma nodup_nats_nth_injective tm i j t :
  nodup_nats tm = true ->
  nth_error tm i = Some t ->
  nth_error tm j = Some t ->
  i = j.
Proof.
  revert i j. induction tm as [| x rest IH]; intros i j Hnd Hi Hj.
  - destruct i; discriminate.
  - cbn in Hnd. apply andb_true_iff in Hnd as [Hnotin Hnd'].
    apply negb_true_iff in Hnotin.
    assert (Hmem : forall k, nth_error rest k = Some x -> False).
    { clear IH Hj Hi Hnd'.
      induction rest as [| y ys IHr]; intros k Hk.
      - destruct k; discriminate.
      - cbn in Hnotin. apply orb_false_iff in Hnotin as [Hxy Hys].
        destruct k as [| k']; cbn in Hk.
        + inversion Hk; subst. rewrite Nat.eqb_refl in Hxy; discriminate.
        + exact (IHr Hys k' Hk). }
    destruct i as [| i'], j as [| j']; cbn in Hi, Hj.
    + reflexivity.
    + inversion Hi; subst. exfalso; eapply Hmem; eauto.
    + inversion Hj; subst. exfalso; eapply Hmem; eauto.
    + f_equal; eapply IH; eauto.
Qed.

(** L38(2): A valid tag observation matching [nth_error tm req = Some (obs_tag obs)]
    uniquely proves that member [req] is active and authorizes safe projection. *)
Theorem valid_tag_obs_proves_active_member ga rho h shape tm obj obs req :
  finite_tag_invariant ga rho h shape tm obj ->
  obs_valid_for obs obj = true ->
  obs_tag obs = tobj_tag obj ->
  nth_error tm req = Some (obs_tag obs) ->
  exists ty w,
    member_ty shape req = Some ty /\
    exec_union_read (tobj_cell obj) req = Some w /\
    val_has_type ga rho h w ty.
Proof.
  intros [Hvalid [idx [ty [w [Htm [Hty [Hcell Hw]]]]]]] _ Htag Hreq.
  unfold tag_map_valid in Hvalid.
  apply andb_true_iff in Hvalid as [_ Hnd].
  rewrite Htag in Hreq.
  assert (Heq : idx = req) by (eapply nodup_nats_nth_injective; eauto).
  subst.
  exists ty, w; repeat split; [exact Hty | | exact Hw].
  unfold exec_union_read. rewrite Hcell, Nat.eqb_refl; reflexivity.
Qed.

(** Whole-object replacement increments the version, invalidating any stale tag
    observation from before the replacement (L38(3)). *)
Definition replace_obj (obj : tagged_obj) (new_tag : nat) (new_cell : gen_union_val)
  : tagged_obj :=
  TaggedObj (tobj_id obj) (S (tobj_ver obj)) new_tag new_cell.

Theorem replace_invalidates_stale_tag_obs obj obs new_tag new_cell :
  obs_ver obs = tobj_ver obj ->
  obs_valid_for obs (replace_obj obj new_tag new_cell) = false.
Proof.
  unfold obs_valid_for, replace_obj; cbn.
  intro Hver. rewrite Hver.
  destruct (obs_obj_id obs =? tobj_id obj); cbn; [| reflexivity].
  destruct (Nat.eqb_spec (tobj_ver obj) (S (tobj_ver obj))); [lia | reflexivity].
Qed.

Theorem foreign_obj_tag_obs_rejected obj1 obj2 obs :
  obs_obj_id obs = tobj_id obj1 ->
  tobj_id obj1 <> tobj_id obj2 ->
  obs_valid_for obs obj2 = false.
Proof.
  unfold obs_valid_for.
  intros -> Hneq.
  destruct (Nat.eqb_spec (tobj_id obj1) (tobj_id obj2)); [contradiction | reflexivity].
Qed.

(** * 3. Named / Indexed vs Type-Based Member Selection (L39) *)

Fixpoint find_member_by_name (shape : union_shape) (name : nat) (base : nat)
  : option nat :=
  match shape with
  | [] => None
  | m :: rest =>
      if um_name m =? name then Some base
      else find_member_by_name rest name (S base)
  end.

Definition select_by_name (shape : union_shape) (name : nat) : option nat :=
  find_member_by_name shape name 0.

Definition select_by_index (shape : union_shape) (idx : nat) : option nat :=
  if idx <? length shape then Some idx else None.

Fixpoint indices_with_ty (shape : union_shape) (ty : cty) (base : nat) : list nat :=
  match shape with
  | [] => []
  | m :: rest =>
      if cty_eqb (um_ty m) ty then base :: indices_with_ty rest ty (S base)
      else indices_with_ty rest ty (S base)
  end.

Definition select_by_type (shape : union_shape) (ty : cty) : option nat :=
  match indices_with_ty shape ty 0 with
  | [idx] => Some idx
  | _ => None
  end.

Lemma select_by_index_in_bounds shape idx :
  idx < length shape ->
  select_by_index shape idx = Some idx.
Proof.
  unfold select_by_index.
  intro Hlt.
  destruct (Nat.ltb_spec idx (length shape)); [reflexivity | lia].
Qed.

Lemma select_by_index_oob shape idx :
  length shape <= idx ->
  select_by_index shape idx = None.
Proof.
  unfold select_by_index.
  intro Hge.
  destruct (Nat.ltb_spec idx (length shape)); [lia | reflexivity].
Qed.

Theorem duplicate_type_selection_ambiguous shape ty i1 i2 rest :
  indices_with_ty shape ty 0 = i1 :: i2 :: rest ->
  select_by_type shape ty = None.
Proof.
  unfold select_by_type. intro H; rewrite H; reflexivity.
Qed.

(** * 4. General n-Member Union and Tagged-Variant Layout (L40) *)

Definition union_n_align (shape : union_shape) : nat :=
  fold_right (fun m acc => Nat.max (ml_align (um_layout m)) acc) 1 shape.

Definition union_n_raw_size (shape : union_shape) : nat :=
  fold_right (fun m acc => Nat.max (ml_size (um_layout m)) acc) 0 shape.

Definition union_n_layout (shape : union_shape) : mem_layout :=
  let a := union_n_align shape in
  MemLayout (align_up (union_n_raw_size shape) a) a.

Definition tagged_variant_layout (tag_lo : mem_layout) (shape : union_shape)
  : field2_layout :=
  struct2_layout tag_lo (union_n_layout shape).

Lemma union_n_align_pos shape :
  1 <= union_n_align shape.
Proof.
  unfold union_n_align. induction shape as [| m rest IH]; cbn; lia.
Qed.

Lemma union_n_layout_invariants shape :
  let lo := union_n_layout shape in
  1 <= ml_align lo /\
  union_n_raw_size shape <= ml_size lo /\
  ml_size lo mod ml_align lo = 0.
Proof.
  unfold union_n_layout; cbn.
  pose proof (union_n_align_pos shape) as Hpos.
  repeat split.
  - exact Hpos.
  - apply align_up_ge.
  - apply align_up_aligned; lia.
Qed.

Theorem tagged_variant_layout_invariants tag_lo shape :
  0 < ml_align tag_lo ->
  let lo := tagged_variant_layout tag_lo shape in
  f0_offset lo = 0 /\
  ml_size tag_lo <= f1_offset lo /\
  f1_offset lo mod ml_align (union_n_layout shape) = 0 /\
  ml_size (total_layout lo) mod ml_align (total_layout lo) = 0.
Proof.
  intro Htag.
  unfold tagged_variant_layout, struct2_layout; cbn [f0_offset f1_offset total_layout ml_size ml_align].
  pose proof (union_n_align_pos shape) as Hpos.
  repeat split.
  - apply align_up_ge.
  - apply align_up_aligned; unfold union_n_layout; cbn [ml_align]; lia.
  - apply align_up_aligned; unfold union_n_layout; cbn [ml_align]; lia.
Qed.

(** * 5. Deterministic Tag-Driven Cleanup and Trap Boundary (L84) *)

Inductive cleanup_step_result :=
| CRDone (log : list nat)
| CRTrapped (log : list nat).

(** Run a list of cleanup actions in order; if any action traps, abort remaining
    cleanup immediately and preserve the prefix log (SS2.3.1, L84). *)
Fixpoint run_cleanups (actions : list (nat * bool)) : cleanup_step_result :=
  match actions with
  | [] => CRDone []
  | (id, traps) :: rest =>
      if traps then CRTrapped [id]
      else
        match run_cleanups rest with
        | CRDone log => CRDone (id :: log)
        | CRTrapped log => CRTrapped (id :: log)
        end
  end.

(** Active member cleanup for a tagged object:
    - If [tobj_cell] is [GUActive idx _] and [idx] is initialized, schedule ONLY
      [idx]'s destructor (inactive members never run).
    - If [tobj_cell] is [GUUninit] (e.g. payload was moved out), schedule nothing. *)
Definition active_cleanup_action (dtors : list (nat * bool)) (obj : tagged_obj)
  : list (nat * bool) :=
  match tobj_cell obj with
  | GUUninit => []
  | GUActive idx _ =>
      match nth_error dtors idx with
      | Some act => [act]
      | None => []
      end
  end.

(** Checked entry point: absence of an active member's action is an error,
    distinct from the empty schedule for moved-out storage. The legacy
    selector above is only an observation under a known-present table item. *)
Definition checked_active_cleanup (dtors : list (nat * bool)) (obj : tagged_obj)
  : option (list (nat * bool)) :=
  match tobj_cell obj with
  | GUUninit => Some []
  | GUActive idx _ => option_map (fun act => [act]) (nth_error dtors idx)
  end.

Theorem checked_moved_out_skips_cleanup dtors id ver tag :
  checked_active_cleanup dtors (TaggedObj id ver tag GUUninit) = Some [].
Proof. reflexivity. Qed.

Theorem checked_cleanup_missing_item_rejected dtors obj idx w :
  tobj_cell obj = GUActive idx w ->
  nth_error dtors idx = None ->
  checked_active_cleanup dtors obj = None.
Proof.
  unfold checked_active_cleanup. intros -> ->; reflexivity.
Qed.

Theorem checked_cleanup_active_has_action dtors obj idx w actions :
  tobj_cell obj = GUActive idx w ->
  checked_active_cleanup dtors obj = Some actions ->
  exists act, nth_error dtors idx = Some act /\ actions = [act].
Proof.
  unfold checked_active_cleanup. intros -> H.
  destruct (nth_error dtors idx) as [act |] eqn:Hact; cbn in H;
    [inversion H; subst; exists act; auto | discriminate].
Qed.

Theorem checked_cleanup_agrees_with_selector dtors obj actions :
  checked_active_cleanup dtors obj = Some actions ->
  active_cleanup_action dtors obj = actions.
Proof.
  unfold checked_active_cleanup, active_cleanup_action.
  destruct (tobj_cell obj) as [| idx w]; cbn.
  - intro H; inversion H; reflexivity.
  - destruct (nth_error dtors idx); cbn; intro H;
      [inversion H; reflexivity | discriminate].
Qed.

Theorem moved_out_member_skips_cleanup dtors id ver tag :
  active_cleanup_action dtors (TaggedObj id ver tag GUUninit) = [].
Proof. reflexivity. Qed.

Theorem inactive_member_never_cleaned dtors obj idx w act :
  tobj_cell obj = GUActive idx w ->
  nth_error dtors idx = Some act ->
  active_cleanup_action dtors obj = [act].
Proof.
  unfold active_cleanup_action.
  intros -> ->; reflexivity.
Qed.

Theorem cleanup_trap_aborts_remaining id rest :
  run_cleanups ((id, true) :: rest) = CRTrapped [id].
Proof. reflexivity. Qed.

Theorem cleanup_replace_runs_old_then_new old_act new_act :
  snd old_act = false ->
  snd new_act = false ->
  run_cleanups [old_act; new_act] = CRDone [fst old_act; fst new_act].
Proof.
  destruct old_act as [id1 t1], new_act as [id2 t2]; cbn.
  intros -> ->; reflexivity.
Qed.

(** * 6. Conditional Ownership Routing Across Tagged Branches (L85) *)

(** Each branch of a tagged return carries an explicit list of returned linear
    leaf identities (e.g. ticket IDs). L85 requires every reachable branch to
    account for the exact same input linear identity exactly once. *)
Definition branch_returns_exact (input_id : nat) (returned_ids : list nat) : bool :=
  match returned_ids with
  | [r] => r =? input_id
  | _ => false
  end.

Definition cond_routes_valid (input_id : nat) (branch_routes : list (list nat)) : bool :=
  negb (length branch_routes =? 0) &&
  forallb (branch_returns_exact input_id) branch_routes.

Theorem cond_routes_valid_spec input_id branch_routes :
  cond_routes_valid input_id branch_routes = true ->
  branch_routes <> [] /\
  Forall (fun r => r = [input_id]) branch_routes.
Proof.
  unfold cond_routes_valid.
  intro H. apply andb_true_iff in H as [Hne Hall].
  split.
  - intro Heq; subst; discriminate.
  - rewrite forallb_forall in Hall.
    apply Forall_forall.
    intros r Hin.
    specialize (Hall r Hin).
    unfold branch_returns_exact in Hall.
    destruct r as [| x [| y ys]]; try discriminate.
    apply Nat.eqb_eq in Hall; subst; reflexivity.
Qed.

(** * 7. Public Named By-Value Match (L86) and Return-Case Contract (L87) *)

(** A [pub match] table maps each public case name to a union member index.
    Valid iff: same length as shape, distinct public names, and every member
    index [0 .. n-1] appears exactly once (permutation / bijection). *)
Definition pub_match_table := list (nat * nat).

Definition pub_match_table_valid (shape : union_shape) (tbl : pub_match_table) : bool :=
  let n := length shape in
  let names := map fst tbl in
  let idxs := map snd tbl in
  (length tbl =? n) &&
  nodup_nats names &&
  nodup_nats idxs &&
  forallb (fun i => i <? n) idxs.

(** Arm specification: either a named case arm (member index) or a wildcard arm
    that discards the remaining reachable members. *)
Record match_arms := MatchArms {
  ma_covered : list nat;
  ma_has_wildcard : bool
}.

(** L86 exhaustiveness + linear wildcard soundness:
    - Every statically reachable candidate member must be covered by an explicit
      arm, OR there must be a wildcard arm AND that uncovered member must be
      [droppable] (wildcard cannot discard a linear payload!). *)
Definition check_match_arms (shape : union_shape) (candidates : list nat)
                            (arms : match_arms) : bool :=
  forallb
    (fun idx =>
       (idx <? length shape) &&
       if nat_mem idx (ma_covered arms) then true
       else
         ma_has_wildcard arms &&
         match member_ty shape idx with
         | Some ty => droppable ty
         | None => false
         end)
    candidates.

Theorem checked_match_candidates_in_bounds shape candidates arms :
  check_match_arms shape candidates arms = true ->
  Forall (fun idx => idx < length shape) candidates.
Proof.
  unfold check_match_arms. rewrite forallb_forall.
  intro H. apply Forall_forall. intros idx Hin.
  specialize (H idx Hin). apply andb_true_iff in H as [Hbound _].
  apply Nat.ltb_lt; exact Hbound.
Qed.

Theorem match_out_of_bounds_candidate_rejected shape candidates arms idx :
  In idx candidates ->
  length shape <= idx ->
  check_match_arms shape candidates arms = false.
Proof.
  intros Hin Hbound.
  destruct (check_match_arms shape candidates arms) eqn:Hcheck; [| reflexivity].
  apply checked_match_candidates_in_bounds in Hcheck.
  rewrite Forall_forall in Hcheck. specialize (Hcheck idx Hin). lia.
Qed.

Theorem match_missing_candidate_rejected shape candidates arms idx :
  In idx candidates ->
  nat_mem idx (ma_covered arms) = false ->
  ma_has_wildcard arms = false ->
  check_match_arms shape candidates arms = false.
Proof.
  intros Hin Hnot Hnowild.
  unfold check_match_arms.
  destruct (forallb _ candidates) eqn:Hfa; [| reflexivity].
  rewrite forallb_forall in Hfa.
  specialize (Hfa idx Hin).
  apply andb_true_iff in Hfa as [_ Hfa].
  rewrite Hnot, Hnowild in Hfa; discriminate.
Qed.

Theorem match_wildcard_rejects_linear_payload shape candidates arms idx ty :
  In idx candidates ->
  nat_mem idx (ma_covered arms) = false ->
  member_ty shape idx = Some ty ->
  droppable ty = false ->
  check_match_arms shape candidates arms = false.
Proof.
  intros Hin Hnot Hty Hnd.
  unfold check_match_arms.
  destruct (forallb _ candidates) eqn:Hfa; [| reflexivity].
  rewrite forallb_forall in Hfa.
  specialize (Hfa idx Hin).
  apply andb_true_iff in Hfa as [_ Hfa].
  rewrite Hnot, Hty, Hnd, Bool.andb_false_r in Hfa; discriminate.
Qed.

(** L87: [ensures case C] contract checking across all reachable normal exits.
    Every reachable exit must statically prove singleton candidate set [[C]],
    where [C < length shape]. *)
Definition check_ensures_case (shape : union_shape) (promised : nat)
                              (exit_candidates : list (list nat)) : bool :=
  (promised <? length shape) &&
  forallb (fun cands =>
             match cands with
             | [c] => c =? promised
             | _ => false
             end)
          exit_candidates.

Theorem ensures_case_sound shape promised exits :
  check_ensures_case shape promised exits = true ->
  promised < length shape /\
  Forall (fun cands => cands = [promised]) exits.
Proof.
  unfold check_ensures_case.
  intro H. apply andb_true_iff in H as [Hlt Hall].
  split.
  - apply Nat.ltb_lt; exact Hlt.
  - rewrite forallb_forall in Hall.
    apply Forall_forall; intros cands Hin.
    specialize (Hall cands Hin).
    destruct cands as [| c [| c2 cs]]; try discriminate.
    apply Nat.eqb_eq in Hall; subst; reflexivity.
Qed.

(** L87 corollary: if a function guarantees [ensures case 0] (None) on
    [Option<Ticket +Live>], the caller's candidate set is [[0]] and dropping or
    matching only arm 0 is accepted without touching any linear ticket! *)
Corollary l87_ensures_none_droppable_and_single_arm ring_id :
  let shape := [UMember 0 TUnit layout_void;
                UMember 1 (TPkt ring_id (PSLive false)) (MemLayout 8 8)] in
  check_ensures_case shape 0 [[0]] = true /\
  check_match_arms shape [0] (MatchArms [0] false) = true /\
  tagged_droppable CandNone (TPkt ring_id (PSLive false)) = true.
Proof.
  repeat split; reflexivity.
Qed.

(** * 8. Concrete Computable Regressions Covering L35-L40 and L84-L87 *)

Definition word_shape : union_shape :=
  [UMember 0 TInt (MemLayout 4 4);
   UMember 1 TInt (MemLayout 4 1)].

Definition pkt_int_shape (r : nat) : union_shape :=
  [UMember 0 (TPkt r (PSLive false)) (MemLayout 8 8);
   UMember 1 TInt (MemLayout 4 4)].

Definition either_u32_u32_shape : union_shape :=
  [UMember 0 TInt (MemLayout 4 4);
   UMember 1 TInt (MemLayout 4 4)].

(** L35: Word constructed with integer (0): reading 0 succeeds, reading 1 fails. *)
Example reg_l35_word_read :
  check_union_read word_shape (UStatic (Some 0) 0) 0 = Some TInt /\
  check_union_read word_shape (UStatic (Some 0) 0) 1 = None.
Proof. split; reflexivity. Qed.

(** L36: Switching union holding live ticket fails; take then rebuild succeeds. *)
Example reg_l36_linear_switch :
  check_union_switch (pkt_int_shape 0) (UStatic (Some 0) 0) 1 TInt = None /\
  check_union_take (pkt_int_shape 0) (UStatic (Some 0) 0) 0
    = Some (TPkt 0 (PSLive false), UStatic None 0) /\
  check_union_switch (pkt_int_shape 0) (UStatic None 0) 1 TInt
    = Some (UStatic (Some 1) 0).
Proof. repeat split; reflexivity. Qed.

(** L37: Switching Word while derived borrow is active fails; after borrow ends succeeds. *)
Example reg_l37_borrow_lock :
  check_union_switch word_shape (UStatic (Some 0) 1) 1 TInt = None /\
  check_union_switch word_shape (UStatic (Some 0) 0) 1 TInt = Some (UStatic (Some 1) 0).
Proof. split; reflexivity. Qed.

(** L39: Either<u32, u32> allows selection by name/index, rejects ambiguous type selection. *)
Example reg_l39_either_u32_u32 :
  select_by_name either_u32_u32_shape 0 = Some 0 /\
  select_by_name either_u32_u32_shape 1 = Some 1 /\
  select_by_index either_u32_u32_shape 0 = Some 0 /\
  select_by_index either_u32_u32_shape 1 = Some 1 /\
  select_by_index either_u32_u32_shape 2 = None /\
  select_by_type either_u32_u32_shape TInt = None.
Proof. repeat split; reflexivity. Qed.

(** L40: General n-member Word union and tagged Option<u32> layout match SS2.5-SS2.6. *)
Example reg_l40_layouts :
  union_n_layout word_shape = MemLayout 4 4 /\
  tagged_variant_layout layout_u8 [UMember 0 TUnit layout_void; UMember 1 TInt (MemLayout 4 4)]
    = Field2Layout 0 4 (MemLayout 8 4).
Proof. split; reflexivity. Qed.

(** L84: Replace cleans old then new; trap aborts remaining cleanup. *)
Example reg_l84_cleanup :
  run_cleanups [(10, false); (20, false)] = CRDone [10; 20] /\
  run_cleanups [(10, true); (20, false)] = CRTrapped [10].
Proof. split; reflexivity. Qed.

(** L85: Conditional ownership routing accepts matching both branches, rejects
    missing route, duplicate leaf, and foreign ticket substitution. *)
Example reg_l85_cond_routes :
  cond_routes_valid 7 [[7]; [7]] = true /\
  cond_routes_valid 7 [[7]; []] = false /\
  cond_routes_valid 7 [[7; 7]; [7]] = false /\
  cond_routes_valid 7 [[7]; [8]] = false.
Proof. repeat split; reflexivity. Qed.

(** L86: Public match table bijection, exhaustiveness, and linear wildcard rejection. *)
Example reg_l86_pub_match :
  pub_match_table_valid either_u32_u32_shape [(100, 0); (101, 1)] = true /\
  pub_match_table_valid either_u32_u32_shape [(100, 0); (100, 1)] = false /\
  pub_match_table_valid either_u32_u32_shape [(100, 0)] = false /\
  check_match_arms (pkt_int_shape 0) [0; 1] (MatchArms [0; 1] false) = true /\
  check_match_arms (pkt_int_shape 0) [0; 1] (MatchArms [1] false) = false /\
  check_match_arms (pkt_int_shape 0) [0; 1] (MatchArms [1] true) = false /\
  check_match_arms (pkt_int_shape 0) [0; 1] (MatchArms [0] true) = true.
Proof. repeat split; reflexivity. Qed.

(** L87: Return-case contract rejects wrong exit or unknown case index. *)
Example reg_l87_ensures_case :
  check_ensures_case (pkt_int_shape 0) 0 [[0]; [0]] = true /\
  check_ensures_case (pkt_int_shape 0) 0 [[0]; [1]] = false /\
  check_ensures_case (pkt_int_shape 0) 0 [[0; 1]] = false /\
  check_ensures_case (pkt_int_shape 0) 2 [[2]] = false.
Proof. repeat split; reflexivity. Qed.

Print Assumptions union_read_sound.
Example reg_invalid_covered_candidate_rejected :
  check_match_arms [] [0] (MatchArms [0] false) = false.
Proof. reflexivity. Qed.

Example reg_active_missing_cleanup_rejected :
  checked_active_cleanup [] (TaggedObj 0 0 0 (GUActive 0 VUnit)) = None.
Proof. reflexivity. Qed.

Example reg_checked_active_cleanup_selected :
  checked_active_cleanup [(7, false)] (TaggedObj 0 0 0 (GUActive 0 VUnit)) =
    Some [(7, false)].
Proof. reflexivity. Qed.

Print Assumptions checked_match_candidates_in_bounds.
Print Assumptions match_out_of_bounds_candidate_rejected.
Print Assumptions checked_cleanup_missing_item_rejected.
Print Assumptions checked_cleanup_active_has_action.
Print Assumptions checked_cleanup_agrees_with_selector.
Print Assumptions union_take_sound.
Print Assumptions union_switch_sound.
Print Assumptions valid_tag_obs_proves_active_member.
Print Assumptions replace_invalidates_stale_tag_obs.
Print Assumptions foreign_obj_tag_obs_rejected.
Print Assumptions duplicate_type_selection_ambiguous.
Print Assumptions tagged_variant_layout_invariants.
Print Assumptions cond_routes_valid_spec.
Print Assumptions match_wildcard_rejects_linear_payload.
Print Assumptions ensures_case_sound.

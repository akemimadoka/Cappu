From Coq Require Import List Arith.PeanoNat Bool Lia.
From ResourceCore Require Export CoreMachine CoreTyping.
Import ListNotations.

(** Auxiliary counters for RegionCap tokens and locked Arena handles. *)
Fixpoint val_cap (v : mval) (gid : nat) : nat :=
  let fix list_c (vs : list mval) : nat :=
    match vs with [] => 0 | w :: rest => val_cap w gid + list_c rest end in
  match v with
  | VRegionCap cgid => mhit cgid gid
  | VSome w | VBorrowed _ w => val_cap w gid
  | VVec elems => list_c elems
  | _ => 0
  end.

Fixpoint stack_cap (vs : list mval) (gid : nat) : nat :=
  match vs with [] => 0 | v :: rest => val_cap v gid + stack_cap rest gid end.

Fixpoint k_cap (k : list kframe) (gid : nat) : nat :=
  match k with
  | [] => 0
  | KEndElemMut before after :: rest =>
      stack_cap before gid + stack_cap after gid + k_cap rest gid
  | _ :: rest => k_cap rest gid
  end.

Fixpoint val_locked (v : mval) (gid : nat) : nat :=
  let fix list_lk (vs : list mval) : nat :=
    match vs with [] => 0 | w :: rest => val_locked w gid + list_lk rest end in
  match v with
  | VArena agid false => mhit agid gid
  | VSome w | VBorrowed _ w => val_locked w gid
  | VVec elems => list_lk elems
  | _ => 0
  end.

Fixpoint stack_locked (vs : list mval) (gid : nat) : nat :=
  match vs with [] => 0 | v :: rest => val_locked v gid + stack_locked rest gid end.

Fixpoint k_locked (k : list kframe) (gid : nat) : nat :=
  match k with
  | [] => 0
  | KEndElemMut before after :: rest =>
      stack_locked before gid + stack_locked after gid + k_locked rest gid
  | _ :: rest => k_locked rest gid
  end.

Lemma val_pkt_vec elems i : val_pkt (VVec elems) i = stack_pkt elems i.
Proof. induction elems; [reflexivity | cbn in *; f_equal; exact IHelems]. Qed.

Lemma val_ring_out_vec elems r : val_ring_out (VVec elems) r = stack_ring_out elems r.
Proof. induction elems; [reflexivity | cbn in *; f_equal; exact IHelems]. Qed.

Lemma val_arena_vec elems g : val_arena (VVec elems) g = stack_arena elems g.
Proof. induction elems; [reflexivity | cbn in *; f_equal; exact IHelems]. Qed.

Lemma val_ring_own_vec elems r : val_ring_own (VVec elems) r = stack_ring_own elems r.
Proof. induction elems; [reflexivity | cbn in *; f_equal; exact IHelems]. Qed.

Lemma val_cap_vec elems g : val_cap (VVec elems) g = stack_cap elems g.
Proof. induction elems; [reflexivity | cbn in *; f_equal; exact IHelems]. Qed.

Lemma val_locked_vec elems g : val_locked (VVec elems) g = stack_locked elems g.
Proof. induction elems; [reflexivity | cbn in *; f_equal; exact IHelems]. Qed.

Lemma val_locked_le_arena v g : val_locked v g <= val_arena v g.
Proof.
  revert g.
  refine ((fix IH v g {struct v} : val_locked v g <= val_arena v g :=
    match v with
    | VArena agid lk => _
    | VSome w | VBorrowed _ w => IH w g
    | VVec elems => _
    | _ => Nat.le_refl 0
    end) v); clear v.
  - destruct lk; cbn; lia.
  - induction elems as [|w rest IHe]; [cbn; lia|].
    rewrite !val_locked_vec, !val_arena_vec in *.
    cbn [stack_locked stack_arena]. specialize (IH w g). lia.
Qed.

Lemma stack_locked_le_arena vs g : stack_locked vs g <= stack_arena vs g.
Proof.
  induction vs as [|v rest IH]; [cbn; lia|].
  cbn. pose proof (val_locked_le_arena v g). lia.
Qed.

Lemma k_locked_le_arena k g : k_locked k g <= k_arena k g.
Proof.
  induction k as [|f rest IH]; [cbn; lia|].
  destruct f; cbn; auto.
  pose proof (stack_locked_le_arena before g).
  pose proof (stack_locked_le_arena after g). lia.
Qed.

Lemma stack_pkt_app a b i : stack_pkt (a ++ b) i = stack_pkt a i + stack_pkt b i.
Proof. induction a; cbn; lia. Qed.

Lemma stack_ring_out_app a b r :
  stack_ring_out (a ++ b) r = stack_ring_out a r + stack_ring_out b r.
Proof. induction a; cbn; lia. Qed.

Lemma stack_arena_app a b g : stack_arena (a ++ b) g = stack_arena a g + stack_arena b g.
Proof. induction a; cbn; lia. Qed.

Lemma stack_ring_own_app a b r :
  stack_ring_own (a ++ b) r = stack_ring_own a r + stack_ring_own b r.
Proof. induction a; cbn; lia. Qed.

Lemma stack_cap_app a b g : stack_cap (a ++ b) g = stack_cap a g + stack_cap b g.
Proof. induction a; cbn; lia. Qed.

Lemma stack_locked_app a b g :
  stack_locked (a ++ b) g = stack_locked a g + stack_locked b g.
Proof. induction a; cbn; lia. Qed.

Lemma kseq_zero k :
  forallb is_kseq k = true ->
  (forall i, k_pkt k i = 0) /\
  (forall r, k_ring_out k r = 0) /\
  (forall g, k_arena k g = 0) /\
  (forall r, k_ring_own k r = 0) /\
  (forall g, k_cap k g = 0) /\
  (forall g, k_locked k g = 0).
Proof.
  induction k as [|f rest IH]; intros H.
  - repeat split; reflexivity.
  - cbn in H. apply andb_true_iff in H as [F R].
    destruct f; try discriminate. apply IH; exact R.
Qed.

(** List indexing and update lemmas. *)
Lemma length_update_nth {A} n (x : A) xs : length (update_nth n x xs) = length xs.
Proof. revert n. induction xs; destruct n; cbn; auto. Qed.

Lemma nth_error_update_eq {A} n (x : A) xs :
  n < length xs -> nth_error (update_nth n x xs) n = Some x.
Proof.
  revert n. induction xs; destruct n; cbn; intros H; try lia; auto.
  apply IHxs; lia.
Qed.

Lemma nth_error_update_neq {A} n m (x : A) xs :
  n <> m -> nth_error (update_nth n x xs) m = nth_error xs m.
Proof.
  revert n m. induction xs; destruct n, m; cbn; intros H; try congruence; auto.
Qed.

Lemma nth_error_snoc_eq {A} (x : A) xs :
  nth_error (xs ++ [x]) (length xs) = Some x.
Proof. induction xs; cbn; auto. Qed.

Lemma nth_error_snoc_lt {A} n (x : A) xs :
  n < length xs -> nth_error (xs ++ [x]) n = nth_error xs n.
Proof.
  revert n. induction xs; destruct n; cbn; intros H; try lia; auto.
  apply IHxs; lia.
Qed.

Lemma Forall2_update_nth {A B} (R : A -> B -> Prop) n x y xs ys :
  Forall2 R xs ys -> nth_error ys n = Some y -> R x y ->
  Forall2 R (update_nth n x xs) ys.
Proof.
  intros H. revert n. induction H; destruct n; cbn; intros E Rx; try discriminate.
  - inversion E; subst. now constructor.
  - constructor; [assumption | eapply IHForall2; eassumption].
Qed.

Lemma split_nth_spec {A} idx (xs before after : list A) e :
  split_nth idx xs = Some (before, e, after) -> xs = before ++ e :: after.
Proof.
  revert idx before after e.
  induction xs as [|x rest IH]; destruct idx; cbn; intros before after e H;
    try discriminate.
  - inversion H; subst; reflexivity.
  - destruct (split_nth idx rest) as [[[b y] a]|] eqn:S; try discriminate.
    inversion H; subst; cbn. f_equal. now apply IH with (idx := idx).
Qed.

Lemma take_nth_mass n vs v rest :
  take_nth n vs = Some (v, rest) ->
  (forall i, val_pkt v i + stack_pkt rest i = stack_pkt vs i) /\
  (forall r, val_ring_out v r + stack_ring_out rest r = stack_ring_out vs r) /\
  (forall g, val_arena v g + stack_arena rest g = stack_arena vs g) /\
  (forall r, val_ring_own v r + stack_ring_own rest r = stack_ring_own vs r) /\
  (forall g, val_cap v g + stack_cap rest g = stack_cap vs g) /\
  (forall g, val_locked v g + stack_locked rest g = stack_locked vs g).
Proof.
  revert vs v rest. induction n; destruct vs as [|x xs]; cbn; intros v rest H;
    try discriminate.
  - inversion H; subst. repeat split; intros; reflexivity.
  - destruct (take_nth n xs) as [[y ys]|] eqn:T; try discriminate.
    inversion H; subst.
    destruct (IHn _ _ _ T) as (P1 & P2 & P3 & P4 & P5 & P6).
    repeat split; intro k; cbn;
      [pose proof (P1 k) | pose proof (P2 k) | pose proof (P3 k) |
       pose proof (P4 k) | pose proof (P5 k) | pose proof (P6 k)]; lia.
Qed.

Lemma take_nth_Forall2 {A B} (R : A -> B -> Prop) n vs g a d :
  Forall2 R vs g -> take_nth n g = Some (a, d) ->
  exists v rest, take_nth n vs = Some (v, rest) /\ R v a /\ Forall2 R rest d.
Proof.
  intros W. revert n a d. induction W; destruct n; cbn; intros a d E;
    try discriminate.
  - inversion E; subst. exists x, l. repeat split; assumption.
  - destruct (take_nth n l') as [[b ds]|] eqn:T; try discriminate.
    inversion E; subst.
    destruct (IHW _ _ _ T) as (v & rest & TV & Rv & F2).
    exists v, (x :: rest). rewrite TV. repeat split; auto.
Qed.

(** Static predicate implications and environment monotonicity. *)
Lemma copy_implies_drop t : copyable t = true -> droppable t = true.
Proof. induction t; cbn; intros H; try discriminate; auto. Qed.

Lemma storable_implies_drop t : region_storable t = true -> droppable t = true.
Proof. induction t; cbn; intros H; try discriminate; auto. Qed.

Lemma borrowable_implies_copy t : borrowable t = true -> copyable t = true.
Proof. induction t; cbn; intros H; try discriminate; auto. Qed.

Definition env_le (a b : st_env) : Prop :=
  st_reg a <= st_reg b /\ st_ring a <= st_ring b /\
  st_frame a <= st_frame b /\ st_step a <= st_step b.

Lemma env_le_refl e : env_le e e.
Proof. unfold env_le; lia. Qed.

Lemma env_le_trans a b c : env_le a b -> env_le b c -> env_le a c.
Proof. unfold env_le; lia. Qed.

Lemma wf_ty_mono e1 e2 t :
  env_le e1 e2 -> wf_ty e1 t = true -> wf_ty e2 t = true.
Proof.
  intros [L1 [L2 [L3 L4]]]. induction t; cbn; intros H; auto.
  - apply andb_true_iff in H as [A B]. apply Nat.ltb_lt in A.
    apply andb_true_iff; split; [apply Nat.ltb_lt; lia | auto].
  - apply andb_true_iff in H as [A B]. apply Nat.ltb_lt in A.
    apply andb_true_iff; split; [apply Nat.ltb_lt; lia | auto].
  - apply Nat.ltb_lt in H. apply Nat.ltb_lt; lia.
  - apply Nat.ltb_lt in H. apply Nat.ltb_lt; lia.
  - apply andb_true_iff in H as [A B]. apply Nat.ltb_lt in A.
    apply andb_true_iff; split; [apply Nat.ltb_lt; lia | auto].
  - apply Nat.ltb_lt in H. apply Nat.ltb_lt; lia.
  - destruct st.
    + apply Nat.ltb_lt in H. apply Nat.ltb_lt; lia.
    + apply Nat.ltb_lt in H. apply Nat.ltb_lt; lia.
    + apply andb_true_iff in H as [A B]. apply Nat.ltb_lt in A. apply Nat.ltb_lt in B.
      apply andb_true_iff; split; apply Nat.ltb_lt; lia.
  - apply Nat.ltb_lt in H. apply Nat.ltb_lt; lia.
Qed.

Lemma wf_ctx_mono e1 e2 g :
  env_le e1 e2 -> forallb (wf_ty e1) g = true -> forallb (wf_ty e2) g = true.
Proof.
  intros L. induction g as [|a rest IH]; cbn; intros H; auto.
  apply andb_true_iff in H as [A B]. apply andb_true_iff.
  split; [eapply wf_ty_mono; eassumption | auto].
Qed.

Lemma wf_ty_restore_frame orig e' t :
  wf_ty e' t = true -> frame_lt (st_frame orig) t = true ->
  wf_ty (restore_frame orig e') t = true.
Proof.
  induction t; cbn; intros W F; auto.
  - apply andb_true_iff in W as [_ W2]. apply andb_true_iff in F as [F1 F2].
    apply andb_true_iff; split; auto.
  - apply andb_true_iff in W as [_ W2]. apply andb_true_iff in F as [F1 F2].
    apply andb_true_iff; split; auto.
  - apply andb_true_iff in W as [W1 W2].
    apply andb_true_iff; split; auto.
Qed.

Lemma wf_ty_frame_lt e t : wf_ty e t = true -> frame_lt (st_frame e) t = true.
Proof.
  induction t; cbn; intros H; auto.
  - apply andb_true_iff in H as [A B]. apply andb_true_iff; split; auto.
  - apply andb_true_iff in H as [A B]. apply andb_true_iff; split; auto.
  - apply andb_true_iff in H as [_ B]. auto.
Qed.

Lemma resolve_ty_wf e step sent t :
  wf_ty e t = true -> wf_ty e (resolve_ty step sent t) = true.
Proof.
  induction t; cbn; intros H; auto.
  destruct st; cbn in *; auto.
  destruct (step_id =? step); cbn; [|exact H].
  apply andb_true_iff in H as [R _]. destruct sent; exact R.
Qed.

Lemma join_ty_wf e a b c :
  wf_ty e a = true -> wf_ty e b = true -> join_ty a b = Some c -> wf_ty e c = true.
Proof.
  revert b c.
  induction a; intros b c WA WB J;
    try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
         [inversion J; subst; exact WA | discriminate]).
  - (* TPkt *)
    destruct st as [c1| |];
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [inversion J; subst; exact WA | discriminate]).
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [inversion J; subst; exact WA | discriminate]).
    destruct st as [c2| |];
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [inversion J; subst; exact WA | discriminate]).
    cbn in J. destruct (ring =? ring0); [inversion J; subst; exact WA | discriminate].
  - (* TAbsent *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [inversion J; subst; exact WA | discriminate]);
      cbn in J; inversion J; subst; cbn in *; assumption.
  - (* TPresent *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [inversion J; subst; exact WA | discriminate]);
      cbn in J.
    + inversion J; subst; cbn in *; exact WA.
    + destruct (join_ty a b) as [z|] eqn:JZ; [inversion J; subst; cbn in *; eapply IHa; eassumption | discriminate].
    + destruct (join_ty a b) as [z|] eqn:JZ; [inversion J; subst; cbn in *; eapply IHa; eassumption | discriminate].
  - (* TOptional *)
    destruct b;
      try (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
           [inversion J; subst; exact WA | discriminate]);
      cbn in J.
    + inversion J; subst; cbn in *; exact WA.
    + destruct (join_ty a b) as [z|] eqn:JZ; [inversion J; subst; cbn in *; eapply IHa; eassumption | discriminate].
    + destruct (join_ty a b) as [z|] eqn:JZ; [inversion J; subst; cbn in *; eapply IHa; eassumption | discriminate].
  - (* TVec *)
    destruct b;
      (cbn - [cty_eqb] in J; destruct (cty_eqb _ _) eqn:E;
       [inversion J; subst; exact WA | discriminate]).
Qed.

Lemma join_ctx_wf e g1 g2 g :
  forallb (wf_ty e) g1 = true -> forallb (wf_ty e) g2 = true ->
  join_ctx g1 g2 = Some g -> forallb (wf_ty e) g = true.
Proof.
  revert g2 g. induction g1 as [|a r1 IH]; destruct g2 as [|b r2];
    cbn; intros g W1 W2 J; try discriminate.
  - inversion J; reflexivity.
  - apply andb_true_iff in W1 as [WA WR1].
    apply andb_true_iff in W2 as [WB WR2].
    destruct (join_ty a b) as [c|] eqn:JC; try discriminate.
    destruct (join_ctx r1 r2) as [rc|] eqn:JR; try discriminate.
    inversion J; subst; cbn. apply andb_true_iff.
    split; [exact (join_ty_wf e a b c WA WB JC) | exact (IH r2 rc WR1 WR2 JR)].
Qed.

Lemma take_nth_wf e n g a rest :
  forallb (wf_ty e) g = true -> take_nth n g = Some (a, rest) ->
  wf_ty e a = true /\ forallb (wf_ty e) rest = true.
Proof.
  revert g a rest. induction n; destruct g as [|x xs]; cbn; intros a rest W T;
    try discriminate.
  - apply andb_true_iff in W as [WX WXS]. inversion T; subst; auto.
  - apply andb_true_iff in W as [WX WXS].
    destruct (take_nth n xs) as [[y ys]|] eqn:TN; try discriminate.
    inversion T; subst; cbn.
    destruct (IHn _ _ _ WXS TN) as [WY WYS].
    split; [exact WY | apply andb_true_iff; auto].
Qed.

Lemma transfer_op_wf e o g e' g' :
  forallb (wf_ty e) g = true -> transfer_op e o g = Some (e', g') ->
  env_le e e' /\ st_frame e' = st_frame e /\ forallb (wf_ty e') g' = true.
Proof.
  intros W T. destruct o; cbn in T.
  - inversion T; subst; cbn. split; [apply env_le_refl|]. split; auto.
  - inversion T; subst; cbn. split; [apply env_le_refl|]. split; auto.
  - inversion T; subst; cbn. split; [apply env_le_refl|]. split; auto.
  - destruct g as [|a rest]; try discriminate.
    destruct (can_move a); try discriminate. inversion T; subst; cbn in *.
    split; [apply env_le_refl|]. split; auto.
  - destruct g as [|a rest]; try discriminate.
    destruct (wf_ty e target && surface_ty target && fits_ty a target) eqn:OK;
      try discriminate.
    apply andb_true_iff in OK as [WS _]. apply andb_true_iff in WS as [WT _].
    apply andb_true_iff in W as [_ WR]. inversion T; subst; cbn.
    split; [apply env_le_refl|]. split; [reflexivity | apply andb_true_iff; auto].
  - destruct (take_nth slot g) as [[a rest]|] eqn:TN; try discriminate.
    destruct (can_move a); try discriminate.
    destruct (take_nth_wf _ _ _ _ _ W TN) as [WA WR].
    inversion T; subst; cbn.
    split; [apply env_le_refl|]. split; [reflexivity | apply andb_true_iff; auto].
  - destruct g as [|a rest]; try discriminate.
    destruct (copyable a); try discriminate.
    cbn [forallb] in W. apply andb_true_iff in W as [WA WR].
    inversion T; subst; cbn [forallb].
    split; [apply env_le_refl|]. split; [reflexivity|].
    repeat (apply andb_true_iff; split); auto.
  - destruct g as [|a rest]; try discriminate.
    destruct (droppable a); try discriminate.
    cbn [forallb] in W. apply andb_true_iff in W as [_ WR]. inversion T; subst.
    split; [apply env_le_refl|]. split; auto.
  - destruct g as [|t rest]; try discriminate.
    destruct t; try discriminate. destruct (copyable t); try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WT WR].
    apply andb_true_iff in WT as [FT WA]. inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; [reflexivity|].
    repeat (apply andb_true_iff; split); auto.
  - inversion T; subst; cbn [forallb wf_ty inc_reg st_reg].
    assert (L : env_le e (inc_reg e)) by (unfold env_le, inc_reg; cbn; lia).
    split; [exact L|]. split; [reflexivity|].
    apply andb_true_iff; split; [apply Nat.ltb_lt; lia | exact (wf_ctx_mono _ _ _ L W)].
  - destruct g as [|a g1]; [discriminate|].
    destruct g1 as [|ar rest]; [discriminate|].
    destruct ar; try discriminate. destruct locked; try discriminate.
    destruct (region_storable a); try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WA W2].
    apply andb_true_iff in W2 as [WAR WR]. inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; [reflexivity|].
    repeat (apply andb_true_iff; split); auto.
  - destruct g as [|ar rest]; try discriminate.
    destruct ar; try discriminate. destruct locked; try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ WR].
    inversion T; subst; cbn [forallb wf_ty inc_reg st_reg].
    assert (L : env_le e (inc_reg e)) by (unfold env_le, inc_reg; cbn; lia).
    split; [exact L|]. split; [reflexivity|].
    apply andb_true_iff; split; [apply Nat.ltb_lt; lia | exact (wf_ctx_mono _ _ _ L WR)].
  - destruct g as [|ar rest]; try discriminate.
    destruct ar; try discriminate. destruct locked; try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ WR].
    inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; auto.
  - destruct g as [|p g1]; [discriminate|].
    destruct p; try discriminate.
    destruct g1 as [|c rest]; [discriminate|].
    destruct c; try discriminate.
    destruct ((reg =? reg0) && copyable p); try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WP W2].
    apply andb_true_iff in WP as [WRG WA].
    apply andb_true_iff in W2 as [WC WR].
    inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; [reflexivity|].
    repeat (apply andb_true_iff; split); auto.
  - destruct g as [|vt g1]; [discriminate|].
    destruct g1 as [|p g2]; [discriminate|].
    destruct p; try discriminate.
    destruct g2 as [|c rest]; [discriminate|].
    destruct c; try discriminate.
    destruct ((reg =? reg0) && cty_eqb vt p && region_storable p); try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ W2].
    inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; auto.
  - inversion T; subst; cbn [forallb wf_ty inc_ring st_ring].
    assert (L : env_le e (inc_ring e)) by (unfold env_le, inc_ring; cbn; lia).
    split; [exact L|]. split; [reflexivity|].
    apply andb_true_iff; split; [apply Nat.ltb_lt; lia | exact (wf_ctx_mono _ _ _ L W)].
  - destruct g as [|rn rest]; try discriminate.
    destruct rn; try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WRN WR].
    inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; [reflexivity|].
    repeat (apply andb_true_iff; split); auto.
  - destruct g as [|pk rest]; try discriminate.
    destruct pk; try discriminate. destruct st; try discriminate.
    inversion T; subst; cbn [forallb wf_ty] in *.
    split; [apply env_le_refl|]. split; auto.
  - destruct g as [|pk rest]; try discriminate.
    destruct pk; try discriminate. destruct st; try discriminate.
    cbn [forallb wf_ty] in W. inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; auto.
  - destruct g as [|pk rest]; try discriminate.
    destruct pk; try discriminate. destruct st; try discriminate.
    cbn [forallb wf_ty] in W. inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; auto.
  - destruct g as [|pk g1]; [discriminate|].
    destruct pk; try discriminate. destruct st; try discriminate.
    destruct g1 as [|rn rest]; [discriminate|].
    destruct rn; try discriminate. destruct (ring =? ring0); try discriminate.
    cbn [forallb wf_ty] in W. inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; auto.
  - destruct g as [|pk g1]; [discriminate|].
    destruct pk; try discriminate. destruct st; try discriminate.
    destruct csum; try discriminate.
    destruct g1 as [|rn rest]; [discriminate|].
    destruct rn; try discriminate.
    destruct (ring =? ring0); try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WPK W2].
    apply andb_true_iff in W2 as [WRN WR].
    inversion T; subst; cbn [forallb wf_ty inc_step st_step st_ring].
    assert (L : env_le e (inc_step e)) by (unfold env_le, inc_step; cbn; lia).
    split; [exact L|]. split; [reflexivity|].
    assert (WS : st_step e <? S (st_step e) = true) by (apply Nat.ltb_lt; lia).
    assert (WR' : forallb (wf_ty (inc_step e)) rest = true)
      by exact (wf_ctx_mono _ _ _ L WR).
    repeat (apply andb_true_iff; split); auto.
  - destruct (wf_ty e elem && surface_ty elem) eqn:WE; try discriminate.
    apply andb_true_iff in WE as [W1 _]. inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; [reflexivity|].
    apply andb_true_iff; auto.
  - destruct g as [|a g1]; [discriminate|].
    destruct g1 as [|vc rest]; [discriminate|].
    destruct vc; try discriminate.
    destruct (fits_ty a vc && can_move a); try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ W2].
    inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; auto.
  - destruct g as [|vc rest]; try discriminate.
    destruct vc; try discriminate. destruct known_empty; try discriminate.
    cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ WR].
    inversion T; subst; cbn [forallb wf_ty].
    split; [apply env_le_refl|]. split; auto.
Qed.

Lemma join_out_wf e1 e2 o1 o2 o :
  (match o1 with Some g1 => forallb (wf_ty e1) g1 = true | None => True end) ->
  (match o2 with Some g2 => forallb (wf_ty e2) g2 = true | None => True end) ->
  join_out o1 o2 = Some o ->
  match o with Some g => forallb (wf_ty (max_env e1 e2)) g = true | None => True end.
Proof.
  assert (L1 : env_le e1 (max_env e1 e2)) by (unfold env_le, max_env; cbn; lia).
  assert (L2 : env_le e2 (max_env e1 e2)) by (unfold env_le, max_env; cbn; lia).
  destruct o1 as [g1|], o2 as [g2|]; cbn; intros W1 W2 J.
  - destruct (join_ctx g1 g2) as [jc|] eqn:JC; try discriminate.
    inversion J; subst.
    exact (join_ctx_wf _ _ _ _ (wf_ctx_mono _ _ _ L1 W1) (wf_ctx_mono _ _ _ L2 W2) JC).
  - inversion J; subst. exact (wf_ctx_mono _ _ _ L1 W1).
  - inversion J; subst. exact (wf_ctx_mono _ _ _ L2 W2).
  - inversion J; subst; exact I.
Qed.

Lemma typed_stmt_wf allow_ret ret e g s e' out :
  typed_stmt allow_ret ret e g s e' out ->
  forallb (wf_ty e) g = true ->
  env_le e e' /\ st_frame e' = st_frame e /\
  match out with Some g' => forallb (wf_ty e') g' = true | None => True end.
Proof.
  induction 1; intros W.
  - split; [apply env_le_refl | split; [reflexivity | exact W]].
  - destruct (transfer_op_wf _ _ _ _ _ W H) as (L & F & W').
    split; [exact L | split; [exact F | exact W']].
  - destruct (IHtyped_stmt1 W) as (L1 & F1 & W1).
    destruct (IHtyped_stmt2 W1) as (L2 & F2 & W2).
    split; [exact (env_le_trans _ _ _ L1 L2) | split; [congruence | exact W2]].
  - split; [apply env_le_refl | split; [reflexivity | exact I]].
  - split; [apply env_le_refl | split; [reflexivity | exact I]].
  - cbn in W. apply IHtyped_stmt; exact W.
  - cbn in W. apply IHtyped_stmt; exact W.
  - cbn in W.
    destruct (IHtyped_stmt1 W) as (L1 & F1 & W1).
    apply andb_true_iff in W as [_ WR].
    destruct (IHtyped_stmt2 WR) as (L2 & F2 & W2).
    split; [unfold env_le in *; unfold max_env; cbn; lia|].
    split; [unfold max_env; cbn; lia|].
    exact (join_out_wf _ _ _ _ _ W1 W2 H1).
  - cbn in W. apply andb_true_iff in W as [_ WR].
    assert (WM : forall b, forallb (wf_ty e) (map (resolve_ty step b) rest) = true).
    { intro b. clear -WR. induction rest as [|x xs IH]; cbn in *; auto.
      apply andb_true_iff in WR as [WX WXS]. apply andb_true_iff.
      split; [now apply resolve_ty_wf | auto]. }
    destruct (IHtyped_stmt1 (WM true)) as (L1 & F1 & W1).
    destruct (IHtyped_stmt2 (WM false)) as (L2 & F2 & W2).
    split; [unfold env_le in *; unfold max_env; cbn; lia|].
    split; [unfold max_env; cbn; lia|].
    exact (join_out_wf _ _ _ _ _ W1 W2 H1).
  - cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WS1 : forallb (wf_ty e) (elem :: TVec elem false :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    assert (WS2 : forallb (wf_ty e) (TVec elem true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    destruct (IHtyped_stmt1 WS1) as (L1 & F1 & W1).
    destruct (IHtyped_stmt2 WS2) as (L2 & F2 & W2).
    split; [unfold env_le in *; unfold max_env; cbn; lia|].
    split; [unfold max_env; cbn; lia|].
    exact (join_out_wf _ _ _ _ _ W1 W2 H1).
  - split; [apply env_le_refl | split; [reflexivity | exact W]].
  - assert (WS1 : forallb (wf_ty e) (TPkt r PSSpent :: TRing r :: rest) = true)
      by exact W.
    assert (WS2 : forallb (wf_ty e) (TPkt r (PSLive true) :: TRing r :: rest) = true)
      by exact W.
    destruct (IHtyped_stmt1 WS1) as (L1 & F1 & W1).
    destruct (IHtyped_stmt2 WS2) as (L2 & F2 & W2).
    split; [unfold env_le in *; unfold max_env; cbn; lia|].
    split; [unfold max_env; cbn; lia|].
    exact (join_out_wf _ _ _ _ _ W1 W2 H1).
  - cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WAR WR].
    assert (WB : forallb (wf_ty e) (TRegionCap reg :: TArena reg true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    destruct (IHtyped_stmt WB) as (L1 & F1 & W1).
    cbn [forallb wf_ty] in W1. apply andb_true_iff in W1 as [_ W2].
    split; [exact L1 | split; [exact F1 | exact W2]].
  - cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WA WR].
    assert (LI : env_le e (inc_frame e)) by (unfold env_le, inc_frame; cbn; lia).
    assert (WA' : wf_ty (inc_frame e) a = true) by exact (wf_ty_mono _ _ _ LI WA).
    assert (WR' : forallb (wf_ty (inc_frame e)) rest = true) by exact (wf_ctx_mono _ _ _ LI WR).
    assert (FS : st_frame e <? S (st_frame e) = true) by (apply Nat.ltb_lt; lia).
    assert (WB : forallb (wf_ty (inc_frame e))
                   (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest) = true)
      by (cbn [forallb wf_ty inc_frame st_frame]; repeat (apply andb_true_iff; split); auto).
    destruct (IHtyped_stmt WB) as (L1 & F1 & W1).
    cbn [forallb wf_ty] in W1. apply andb_true_iff in W1 as [_ WR1].
    assert (LR : env_le e (restore_frame e e'))
      by (unfold env_le, restore_frame, inc_frame in *; cbn in *; lia).
    split; [exact LR|]. split; [reflexivity|]. cbn [forallb].
    apply andb_true_iff; split; [exact (wf_ty_mono _ _ _ LR WA)|].
    clear -WR1 H1. induction rest' as [|t ts IH]; cbn in *; auto.
    apply andb_true_iff in WR1 as [WT WTS].
    apply andb_true_iff in H1 as [FT FTS].
    apply andb_true_iff; split; [now apply wf_ty_restore_frame | auto].
  - cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WB : forallb (wf_ty e) (elem :: rest) = true)
      by (cbn [forallb wf_ty]; apply andb_true_iff; auto).
    destruct (IHtyped_stmt WB) as (L1 & F1 & W1).
    split; [exact L1 | split; [exact F1 | exact W1]].
  - cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WAR WR].
    assert (WB : forallb (wf_ty e) (TRegionCap reg :: TArena reg true :: rest) = true)
      by (cbn [forallb wf_ty]; repeat (apply andb_true_iff; split); auto).
    destruct (IHtyped_stmt WB) as (L & F & _). auto.
  - cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WA WR].
    assert (LI : env_le e (inc_frame e)) by (unfold env_le, inc_frame; cbn; lia).
    assert (FS : st_frame e <? S (st_frame e) = true) by (apply Nat.ltb_lt; lia).
    assert (WB : forallb (wf_ty (inc_frame e))
      (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest) = true)
      by (cbn [forallb wf_ty inc_frame st_frame]; repeat (apply andb_true_iff; split);
          eauto using wf_ty_mono, wf_ctx_mono).
    destruct (IHtyped_stmt WB) as (L & F & _).
    split; [unfold env_le, restore_frame, inc_frame in *; cbn in *; lia |].
    split; [reflexivity | exact I].
  - cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WE WR].
    assert (WB : forallb (wf_ty e) (elem :: rest) = true)
      by (cbn [forallb wf_ty]; apply andb_true_iff; auto).
    destruct (IHtyped_stmt WB) as (L & F & _). auto.
  - split; [apply env_le_refl | split; [reflexivity | exact W]].
  - cbn [forallb wf_ty] in W. apply andb_true_iff in W as [WRN WR].
    assert (WS1 : forallb (wf_ty e) (TRingSpent :: rest) = true)
      by (cbn [forallb wf_ty]; exact WR).
    assert (WS2 : forallb (wf_ty e) (TRing r :: rest) = true)
      by (cbn [forallb wf_ty]; apply andb_true_iff; auto).
    destruct (IHtyped_stmt1 WS1) as (L1 & F1 & W1).
    destruct (IHtyped_stmt2 WS2) as (L2 & F2 & W2).
    split; [unfold env_le in *; unfold max_env; cbn; lia|].
    split; [unfold max_env; cbn; lia|].
    exact (join_out_wf _ _ _ _ _ W1 W2 H1).
Qed.

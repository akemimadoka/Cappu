From Coq Require Import List Arith.PeanoNat Bool.
Import ListNotations.

(** Nameless Core-Cap calculus covering v0.4.3 P1/P2/P3 and L1/L6/L8/L10/
    L14/L16/L17/L21/L22/L28/L29/L30. Brands and call-step markers are natural
    numbers allocated monotonically by the static checker. *)

Inductive pkt_state :=
| PSLive (csum : bool)
| PSSpent
| PSPending (step_id : nat) (csum : bool).

Definition pkt_state_eqb (a b : pkt_state) : bool :=
  match a, b with
  | PSLive c1, PSLive c2 => Bool.eqb c1 c2
  | PSSpent, PSSpent => true
  | PSPending s1 c1, PSPending s2 c2 => (s1 =? s2) && Bool.eqb c1 c2
  | _, _ => false
  end.

Inductive cty :=
| TUnit
| TInt
| TRef (fid : nat) (target : cty)
| TBorrowed (fid : nat) (orig : cty)
| TArena (reg : nat) (locked : bool)
| TRegionCap (reg : nat)
| TPtr (reg : nat) (target : cty)
| TRing (ring : nat)
| TRingSpent
| TPkt (ring : nat) (st : pkt_state)
| TRes (step_id : nat)
| TAbsent
| TPresent (payload : cty)
| TOptional (payload : cty)
| TVec (elem : cty) (known_empty : bool).

Fixpoint cty_eqb (a b : cty) : bool :=
  match a, b with
  | TUnit, TUnit | TInt, TInt | TRingSpent, TRingSpent | TAbsent, TAbsent => true
  | TRef f1 x, TRef f2 y | TBorrowed f1 x, TBorrowed f2 y =>
      (f1 =? f2) && cty_eqb x y
  | TArena r1 l1, TArena r2 l2 => (r1 =? r2) && Bool.eqb l1 l2
  | TRegionCap r1, TRegionCap r2 | TRing r1, TRing r2 => r1 =? r2
  | TPtr r1 x, TPtr r2 y => (r1 =? r2) && cty_eqb x y
  | TPkt r1 s1, TPkt r2 s2 => (r1 =? r2) && pkt_state_eqb s1 s2
  | TRes s1, TRes s2 => s1 =? s2
  | TPresent x, TPresent y | TOptional x, TOptional y => cty_eqb x y
  | TVec x k1, TVec y k2 => cty_eqb x y && Bool.eqb k1 k2
  | _, _ => false
  end.

Lemma pkt_state_eqb_spec a b : pkt_state_eqb a b = true <-> a = b.
Proof.
  destruct a, b; cbn; split; intros H; try discriminate; try reflexivity.
  - apply Bool.eqb_prop in H. congruence.
  - inversion H; subst. apply Bool.eqb_reflx.
  - apply andb_true_iff in H as [S C]. apply Nat.eqb_eq in S.
    apply Bool.eqb_prop in C. congruence.
  - inversion H; subst. apply andb_true_iff.
    split; [apply Nat.eqb_refl | apply Bool.eqb_reflx].
Qed.

Lemma cty_eqb_spec a b : cty_eqb a b = true <-> a = b.
Proof.
  revert b. induction a; destruct b; cbn; split; intros H;
    try discriminate; try reflexivity;
    try (apply Nat.eqb_eq in H; congruence);
    try (inversion H; subst; apply Nat.eqb_refl);
    try (apply IH in H || apply IHa in H; congruence);
    try (inversion H; subst; now apply IHa).
  - apply andb_true_iff in H as [F E]. apply Nat.eqb_eq in F.
    apply IHa in E. congruence.
  - inversion H; subst. apply andb_true_iff.
    split; [apply Nat.eqb_refl | now apply IHa].
  - apply andb_true_iff in H as [F E]. apply Nat.eqb_eq in F.
    apply IHa in E. congruence.
  - inversion H; subst. apply andb_true_iff.
    split; [apply Nat.eqb_refl | now apply IHa].
  - apply andb_true_iff in H as [R L]. apply Nat.eqb_eq in R.
    apply Bool.eqb_prop in L. congruence.
  - inversion H; subst. apply andb_true_iff.
    split; [apply Nat.eqb_refl | apply Bool.eqb_reflx].
  - apply andb_true_iff in H as [R E]. apply Nat.eqb_eq in R.
    apply IHa in E. congruence.
  - inversion H; subst. apply andb_true_iff.
    split; [apply Nat.eqb_refl | now apply IHa].
  - apply andb_true_iff in H as [R S]. apply Nat.eqb_eq in R.
    apply pkt_state_eqb_spec in S. congruence.
  - inversion H; subst. apply andb_true_iff.
    split; [apply Nat.eqb_refl | now apply pkt_state_eqb_spec].
  - apply andb_true_iff in H as [E K]. apply IHa in E.
    apply Bool.eqb_prop in K. congruence.
  - inversion H; subst. apply andb_true_iff.
    split; [now apply IHa | apply Bool.eqb_reflx].
Qed.

(** Variant-sensitive safe drop (v0.4.3 SS2.3): Live packets, active rings,
    active arenas, locked borrows and unresolved pending packets cannot drop.
    Vec<T> is implicitly droppable iff T satisfies allow drop. *)
Fixpoint droppable (t : cty) : bool :=
  match t with
  | TUnit | TInt | TRef _ _ | TPtr _ _
  | TRingSpent | TPkt _ PSSpent | TRes _ | TAbsent => true
  | TPresent a | TOptional a | TVec a _ => droppable a
  | TBorrowed _ _ | TArena _ _ | TRegionCap _ | TRing _
  | TPkt _ (PSLive _) | TPkt _ (PSPending _ _) => false
  end.

(** Copy soundness (v0.4.3 SS2.3): scalars, shared refs, raw Ptr, SubmitRes,
    and aggregates of Copy members. SlotMem shells, Vec, Arena, RegionCap, Ring
    and any live/pending obligations are non-Copy. *)
Fixpoint copyable (t : cty) : bool :=
  match t with
  | TUnit | TInt | TRef _ _ | TPtr _ _ | TRes _ | TAbsent => true
  | TPresent a | TOptional a => copyable a
  | _ => false
  end.

(** RegionStorable (v0.4.3 SS3.2.2, L17, L30): no linear obligations, no Owned
    destructors (Vec), no SlotMem handles, no mutable state stamps, and
    recursively borrow-free (no TRef / TRegionCap). Ptr<@r, U> does not unfold U. *)
Fixpoint region_storable (t : cty) : bool :=
  match t with
  | TUnit | TInt | TPtr _ _ | TRingSpent | TAbsent => true
  | TPresent a | TOptional a => region_storable a
  | _ => false
  end.

(** Locked lexical borrow slots and unresolved conditional transitions cannot
    be moved/packed; stack reordering of Arena and RegionCap is allowed. *)
Fixpoint can_move (t : cty) : bool :=
  match t with
  | TBorrowed _ _ | TPkt _ (PSPending _ _) => false
  | TPresent a | TOptional a | TVec a _ => can_move a
  | _ => true
  end.

(** Copyable value types eligible for lexical shared borrowing (&local, L30). *)
Fixpoint borrowable (t : cty) : bool :=
  match t with
  | TUnit | TInt | TPtr _ _ | TRes _ | TAbsent => true
  | TPresent a | TOptional a => borrowable a
  | _ => false
  end.

(** Branch context join / widening (v0.4.3 SS5.1, L22):
    - Nonlinear stamps (ChecksumValid, Vec emptiness) take intersection (&&);
    - Option variants take union (Absent + Present => Optional);
    - Linear obligations and brand/pointer types must match exactly. *)
Fixpoint join_ty (a b : cty) : option cty :=
  match a, b with
  | TAbsent, TAbsent => Some TAbsent
  | TAbsent, TPresent y | TAbsent, TOptional y => Some (TOptional y)
  | TPresent x, TAbsent | TOptional x, TAbsent => Some (TOptional x)
  | TPresent x, TPresent y => option_map TPresent (join_ty x y)
  | TPresent x, TOptional y | TOptional x, TPresent y | TOptional x, TOptional y =>
      option_map TOptional (join_ty x y)
  | TPkt r1 (PSLive c1), TPkt r2 (PSLive c2) =>
      if r1 =? r2 then Some (TPkt r1 (PSLive (c1 && c2))) else None
  | TVec x k1, TVec y k2 =>
      if cty_eqb x y then Some (TVec x (k1 && k2)) else None
  | _, _ => if cty_eqb a b then Some a else None
  end.

Definition fits_ty (actual expected : cty) : bool :=
  match join_ty actual expected with
  | Some j => cty_eqb j expected
  | None => false
  end.

Fixpoint join_ctx (g1 g2 : list cty) : option (list cty) :=
  match g1, g2 with
  | [], [] => Some []
  | a :: r1, b :: r2 =>
      match join_ty a b, join_ctx r1 r2 with
      | Some c, Some rest => Some (c :: rest)
      | _, _ => None
      end
  | _, _ => None
  end.

(** Resolve a call-step marker across a type when matching SubmitRes (SS4.3.2). *)
Fixpoint resolve_ty (step : nat) (sent : bool) (t : cty) : cty :=
  match t with
  | TPkt r (PSPending s csum) =>
      if s =? step then TPkt r (if sent then PSSpent else PSLive csum) else t
  | TPresent a => TPresent (resolve_ty step sent a)
  | TOptional a => TOptional (resolve_ty step sent a)
  | TVec a k => TVec (resolve_ty step sent a) k
  | _ => t
  end.

Fixpoint has_pending (step : nat) (t : cty) : bool :=
  match t with
  | TPkt _ (PSPending s _) => s =? step
  | TPresent a | TOptional a | TVec a _ | TRef _ a | TBorrowed _ a => has_pending step a
  | _ => false
  end.

Fixpoint any_pending (t : cty) : bool :=
  match t with
  | TPkt _ (PSPending _ _) => true
  | TPresent a | TOptional a | TVec a _ | TRef _ a | TBorrowed _ a => any_pending a
  | _ => false
  end.

Fixpoint frame_lt (bound : nat) (t : cty) : bool :=
  match t with
  | TRef f a | TBorrowed f a => (f <? bound) && frame_lt bound a
  | TPresent a | TOptional a | TVec a _ | TPtr _ a => frame_lt bound a
  | _ => true
  end.

Fixpoint reg_cap_free (reg : nat) (t : cty) : bool :=
  match t with
  | TRegionCap r => negb (r =? reg)
  | TPresent a | TOptional a | TVec a _ | TRef _ a | TBorrowed _ a | TPtr _ a =>
      reg_cap_free reg a
  | _ => true
  end.

(** Remove slot n while preserving the order of all other bindings. *)
Fixpoint take_nth {A} (n : nat) (xs : list A) : option (A * list A) :=
  match n, xs with
  | 0, x :: rest => Some (x, rest)
  | S n', x :: rest =>
      match take_nth n' rest with
      | Some (y, ys) => Some (y, x :: ys)
      | None => None
      end
  | _, [] => None
  end.

Fixpoint split_nth {A} (n : nat) (xs : list A) : option (list A * A * list A) :=
  match n, xs with
  | 0, x :: rest => Some ([], x, rest)
  | S n', x :: rest =>
      match split_nth n' rest with
      | Some (before, y, after) => Some (x :: before, y, after)
      | None => None
      end
  | _, [] => None
  end.

(** Atomic stack-top operations and structured Core-Cap statements. *)
Inductive cop :=
| OpUnit
| OpInt (n : nat)
| OpNone
| OpWrap
| OpWiden (target : cty)
| OpMove (slot : nat)
| OpCopy
| OpDrop
| OpReadRef
| OpArenaNew
| OpArenaAlloc
| OpArenaReset
| OpArenaDestroy
| OpPtrRead
| OpPtrWrite
| OpRingCreate
| OpReserve
| OpReadHeader
| OpWritePayload
| OpSealChecksum
| OpAbortPkt
| OpTrySubmit
| OpVecNew (elem : cty)
| OpVecPush
| OpVecIntoEmpty.

Inductive stmt :=
| SSkip
| SOp (o : cop)
| SSeq (s1 s2 : stmt)
| SReturn
| STrap
| SBranchOpt (s_some s_none : stmt)
| SMatchRes (s_sent s_busy : stmt)
| SPopBranch (s_some s_none : stmt)
| SWhilePop (body : stmt)
| SRetry (limit : nat) (s_sent s_exhausted : stmt)
| SWithUnique (body : stmt)
| SWithBorrow (body : stmt)
| SWithElemMut (idx : nat) (body : stmt)
| SRingTryDestroy (s_ok s_busy : stmt).

Record prog := Prog { ret_ty : cty; body : stmt }.

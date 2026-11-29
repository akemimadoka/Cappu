From Coq Require Import List Arith.PeanoNat Bool Lia.
From ResourceCore Require Export CoreSyntax.
Import ListNotations.

Record st_env := StEnv {
  st_reg : nat;
  st_ring : nat;
  st_frame : nat;
  st_step : nat
}.

Definition empty_env : st_env := StEnv 0 0 0 0.

Definition inc_reg (e : st_env) :=
  StEnv (S (st_reg e)) (st_ring e) (st_frame e) (st_step e).
Definition inc_ring (e : st_env) :=
  StEnv (st_reg e) (S (st_ring e)) (st_frame e) (st_step e).
Definition inc_frame (e : st_env) :=
  StEnv (st_reg e) (st_ring e) (S (st_frame e)) (st_step e).
Definition restore_frame (orig e' : st_env) :=
  StEnv (st_reg e') (st_ring e') (st_frame orig) (st_step e').
Definition inc_step (e : st_env) :=
  StEnv (st_reg e) (st_ring e) (st_frame e) (S (st_step e)).

Definition env_eqb (a b : st_env) : bool :=
  (st_reg a =? st_reg b) && (st_ring a =? st_ring b) &&
  (st_frame a =? st_frame b) && (st_step a =? st_step b).

Lemma env_eqb_spec a b : env_eqb a b = true <-> a = b.
Proof.
  destruct a, b; unfold env_eqb; cbn. split; intros H.
  - apply andb_true_iff in H as [H1 S4].
    apply andb_true_iff in H1 as [H2 S3].
    apply andb_true_iff in H2 as [S1 S2].
    apply Nat.eqb_eq in S1. apply Nat.eqb_eq in S2.
    apply Nat.eqb_eq in S3. apply Nat.eqb_eq in S4. congruence.
  - inversion H; subst. rewrite !Nat.eqb_refl; reflexivity.
Qed.

Definition max_env (a b : st_env) : st_env :=
  StEnv (Nat.max (st_reg a) (st_reg b))
        (Nat.max (st_ring a) (st_ring b))
        (Nat.max (st_frame a) (st_frame b))
        (Nat.max (st_step a) (st_step b)).

Fixpoint wf_ty (e : st_env) (t : cty) : bool :=
  match t with
  | TUnit | TInt | TRingSpent | TAbsent => true
  | TRef f a | TBorrowed f a => (f <? st_frame e) && wf_ty e a
  | TArena r _ | TRegionCap r => r <? st_reg e
  | TPtr r a => (r <? st_reg e) && wf_ty e a
  | TRing r => r <? st_ring e
  | TPkt r (PSPending s _) => (r <? st_ring e) && (s <? st_step e)
  | TPkt r _ => r <? st_ring e
  | TRes s => s <? st_step e
  | TPresent a | TOptional a | TVec a _ => wf_ty e a
  end.

Fixpoint surface_ty (t : cty) : bool :=
  match t with
  | TBorrowed _ _ | TArena _ true | TRegionCap _ | TPkt _ (PSPending _ _) => false
  | TRef _ a | TPtr _ a | TPresent a | TOptional a | TVec a _ => surface_ty a
  | _ => true
  end.

Fixpoint returnable_ty (t : cty) : bool :=
  match t with
  | TRef _ _ | TBorrowed _ _ | TRegionCap _
  | TArena _ true | TPkt _ (PSPending _ _) => false
  | TPtr _ a | TPresent a | TOptional a | TVec a _ => returnable_ty a
  | _ => true
  end.

Fixpoint ctx_eqb (g1 g2 : list cty) : bool :=
  match g1, g2 with
  | [], [] => true
  | a :: r1, b :: r2 => cty_eqb a b && ctx_eqb r1 r2
  | _, _ => false
  end.

Lemma ctx_eqb_spec g1 g2 : ctx_eqb g1 g2 = true <-> g1 = g2.
Proof.
  revert g2. induction g1; destruct g2; cbn; split; intros H;
    try discriminate; try reflexivity.
  - apply andb_true_iff in H as [A B]. apply cty_eqb_spec in A.
    apply IHg1 in B. congruence.
  - inversion H; subst. apply andb_true_iff.
    split; [now apply cty_eqb_spec | now apply IHg1].
Qed.

Definition join_out (o1 o2 : option (list cty)) : option (option (list cty)) :=
  match o1, o2 with
  | None, None => Some None
  | Some g1, None => Some (Some g1)
  | None, Some g2 => Some (Some g2)
  | Some g1, Some g2 => option_map Some (join_ctx g1 g2)
  end.

Definition transfer_op (e : st_env) (o : cop) (g : list cty)
  : option (st_env * list cty) :=
  match o, g with
  | OpUnit, _ => Some (e, TUnit :: g)
  | OpInt _, _ => Some (e, TInt :: g)
  | OpNone, _ => Some (e, TAbsent :: g)
  | OpWrap, a :: rest =>
      if can_move a then Some (e, TPresent a :: rest) else None
  | OpWiden target, a :: rest =>
      if wf_ty e target && surface_ty target && fits_ty a target
      then Some (e, target :: rest) else None
  | OpMove slot, _ =>
      match take_nth slot g with
      | Some (a, rest) => if can_move a then Some (e, a :: rest) else None
      | None => None
      end
  | OpCopy, a :: rest =>
      if copyable a then Some (e, a :: a :: rest) else None
  | OpDrop, a :: rest =>
      if droppable a then Some (e, rest) else None
  | OpReadRef, TRef f a :: rest =>
      if copyable a then Some (e, a :: TRef f a :: rest) else None
  | OpArenaNew, _ =>
      Some (inc_reg e, TArena (st_reg e) false :: g)
  | OpArenaAlloc, a :: TArena r false :: rest =>
      if region_storable a then Some (e, TPtr r a :: TArena r false :: rest)
      else None
  | OpArenaReset, TArena _ false :: rest =>
      Some (inc_reg e, TArena (st_reg e) false :: rest)
  | OpArenaDestroy, TArena _ false :: rest =>
      Some (e, TUnit :: rest)
  | OpPtrRead, TPtr r1 a :: TRegionCap r2 :: rest =>
      if (r1 =? r2) && copyable a
      then Some (e, a :: TPtr r1 a :: TRegionCap r2 :: rest) else None
  | OpPtrWrite, v_ty :: TPtr r1 a :: TRegionCap r2 :: rest =>
      if (r1 =? r2) && cty_eqb v_ty a && region_storable a
      then Some (e, TPtr r1 a :: TRegionCap r2 :: rest) else None
  | OpRingCreate, _ =>
      Some (inc_ring e, TRing (st_ring e) :: g)
  | OpReserve, TRing r :: rest =>
      Some (e, TOptional (TPkt r (PSLive false)) :: TRing r :: rest)
  | OpReadHeader, TPkt r (PSLive csum) :: rest =>
      Some (e, TInt :: TPkt r (PSLive csum) :: rest)
  | OpWritePayload, TPkt r (PSLive _) :: rest =>
      Some (e, TPkt r (PSLive false) :: rest)
  | OpSealChecksum, TPkt r (PSLive _) :: rest =>
      Some (e, TPkt r (PSLive true) :: rest)
  | OpAbortPkt, TPkt r1 (PSLive _) :: TRing r2 :: rest =>
      if r1 =? r2 then Some (e, TPkt r1 PSSpent :: TRing r2 :: rest) else None
  | OpTrySubmit, TPkt r1 (PSLive true) :: TRing r2 :: rest =>
      if r1 =? r2 then
        let s := st_step e in
        Some (inc_step e, TRes s :: TPkt r1 (PSPending s true) :: TRing r2 :: rest)
      else None
  | OpVecNew elem, _ =>
      if wf_ty e elem && surface_ty elem
      then Some (e, TVec elem true :: g) else None
  | OpVecPush, a :: TVec elem _ :: rest =>
      if fits_ty a elem && can_move a
      then Some (e, TVec elem false :: rest) else None
  | OpVecIntoEmpty, TVec _ true :: rest =>
      Some (e, rest)
  | _, _ => None
  end.

Definition valid_return (e : st_env) (ret : cty) (g : list cty) : bool :=
  match g with
  | a :: rest =>
      wf_ty e ret && returnable_ty ret && fits_ty a ret && forallb droppable rest
  | [] => false
  end.

Fixpoint check_stmt (allow_ret : bool) (ret : cty) (e : st_env)
                    (g : list cty) (s : stmt)
  : option (st_env * option (list cty)) :=
  match s with
  | SSkip => Some (e, Some g)
  | SOp o =>
      match transfer_op e o g with
      | Some (e', g') => Some (e', Some g')
      | None => None
      end
  | SSeq s1 s2 =>
      match check_stmt allow_ret ret e g s1 with
      | Some (e1, Some g1) => check_stmt allow_ret ret e1 g1 s2
      | _ => None
      end
  | SReturn =>
      if allow_ret && valid_return e ret g then Some (e, None) else None
  | STrap => Some (e, None)
  | SBranchOpt s_some s_none =>
      match g with
      | TAbsent :: rest => check_stmt allow_ret ret e rest s_none
      | TPresent a :: rest => check_stmt allow_ret ret e (a :: rest) s_some
      | TOptional a :: rest =>
          match check_stmt allow_ret ret e (a :: rest) s_some,
                check_stmt allow_ret ret e rest s_none with
          | Some (e1, o1), Some (e2, o2) =>
              match join_out o1 o2 with
              | Some o => Some (max_env e1 e2, o)
              | None => None
              end
          | _, _ => None
          end
      | _ => None
      end
  | SMatchRes s_sent s_busy =>
      match g with
      | TRes step :: rest =>
          match check_stmt allow_ret ret e (map (resolve_ty step true) rest) s_sent,
                check_stmt allow_ret ret e (map (resolve_ty step false) rest) s_busy with
          | Some (e1, o1), Some (e2, o2) =>
              match join_out o1 o2 with
              | Some o => Some (max_env e1 e2, o)
              | None => None
              end
          | _, _ => None
          end
      | _ => None
      end
  | SPopBranch s_some s_none =>
      match g with
      | TVec elem _ :: rest =>
          match check_stmt allow_ret ret e (elem :: TVec elem false :: rest) s_some,
                check_stmt allow_ret ret e (TVec elem true :: rest) s_none with
          | Some (e1, o1), Some (e2, o2) =>
              match join_out o1 o2 with
              | Some o => Some (max_env e1 e2, o)
              | None => None
              end
          | _, _ => None
          end
      | _ => None
      end
  | SWhilePop body =>
      match g with
      | TVec elem _ :: rest =>
          if negb (any_pending elem) then
            match check_stmt false ret e (elem :: TVec elem false :: rest) body with
            | Some (eb, None) =>
                Some (e, Some (TVec elem true :: rest))
            | Some (eb, Some (TVec elem' _ :: rest')) =>
                if env_eqb eb e && cty_eqb elem' elem && ctx_eqb rest' rest
                then Some (e, Some (TVec elem true :: rest))
                else None
            | _ => None
            end
          else None
      | _ => None
      end
  | SRetry _ s_sent s_ex =>
      match g with
      | TPkt r1 (PSLive true) :: TRing r2 :: rest =>
          if r1 =? r2 then
            match check_stmt allow_ret ret e (TPkt r1 PSSpent :: TRing r2 :: rest) s_sent,
                  check_stmt allow_ret ret e (TPkt r1 (PSLive true) :: TRing r2 :: rest) s_ex with
            | Some (e1, o1), Some (e2, o2) =>
                match join_out o1 o2 with
                | Some o => Some (max_env e1 e2, o)
                | None => None
                end
            | _, _ => None
            end
          else None
      | _ => None
      end
  | SWithUnique body =>
      match g with
      | TArena reg false :: rest =>
          match check_stmt false ret e (TRegionCap reg :: TArena reg true :: rest) body with
          | Some (e', None) => Some (e', None)
          | Some (e', Some (TRegionCap reg1 :: TArena reg2 true :: rest')) =>
              if (reg =? reg1) && (reg =? reg2) && forallb (reg_cap_free reg) rest'
              then Some (e', Some (TArena reg false :: rest'))
              else None
          | _ => None
          end
      | _ => None
      end
  | SWithBorrow body =>
      match g with
      | a :: rest =>
          if borrowable a then
            let fid := st_frame e in
            match check_stmt false ret (inc_frame e)
                    (TRef fid a :: TBorrowed fid a :: rest) body with
            | Some (e', None) => Some (restore_frame e e', None)
            | Some (e', Some (TBorrowed fid' a' :: rest')) =>
                if (fid =? fid') && cty_eqb a' a && forallb (frame_lt fid) rest'
                then Some (restore_frame e e', Some (a :: rest'))
                else None
            | _ => None
            end
          else None
      | [] => None
      end
  | SWithElemMut _ body =>
      match g with
      | TVec elem ke :: rest =>
          if negb (any_pending elem) then
            match check_stmt false ret e (elem :: rest) body with
            | Some (e', None) => Some (e', None)
            | Some (e', Some (elem' :: rest')) =>
                if cty_eqb elem' elem
                then Some (e', Some (TVec elem ke :: rest'))
                else None
            | _ => None
            end
          else None
      | _ => None
      end
  | SRingTryDestroy s_ok s_busy =>
      match g with
      | TRing r :: rest =>
          match check_stmt allow_ret ret e (TRingSpent :: rest) s_ok,
                check_stmt allow_ret ret e (TRing r :: rest) s_busy with
          | Some (e1, o1), Some (e2, o2) =>
              match join_out o1 o2 with
              | Some o => Some (max_env e1 e2, o)
              | None => None
              end
          | _, _ => None
          end
      | _ => None
      end
  end.


(** Track the fixed storage type of an indirectly borrowed element through
    stack rearrangement. None denotes an owned temporary. *)
Definition storage_guards := list (option cty).

Fixpoint guards_fit (g : list cty) (guards : storage_guards) : bool :=
  match g, guards with
  | [], [] => true
  | t :: ts, None :: gs => guards_fit ts gs
  | t :: ts, Some required :: gs => fits_ty t required && guards_fit ts gs
  | _, _ => false
  end.

Fixpoint guards_eqb (a b : storage_guards) : bool :=
  match a, b with
  | [], [] => true
  | None :: xs, None :: ys => guards_eqb xs ys
  | Some x :: xs, Some y :: ys => cty_eqb x y && guards_eqb xs ys
  | _, _ => false
  end.

Definition guard_op (o : cop) (gs : storage_guards) : option storage_guards :=
  match o, gs with
  | OpUnit, _ | OpInt _, _ | OpNone, _ | OpArenaNew, _
  | OpRingCreate, _ | OpVecNew _, _ => Some (None :: gs)
  | OpMove n, _ =>
      match take_nth n gs with
      | Some (a, rest) => Some (a :: rest)
      | None => None
      end
  | OpCopy, a :: rest => Some (None :: a :: rest)
  | OpWrap, None :: rest => Some (None :: rest)
  | OpDrop, None :: rest | OpVecIntoEmpty, None :: rest => Some rest
  | OpArenaDestroy, None :: rest => Some (None :: rest)
  | OpArenaAlloc, None :: a :: rest => Some (None :: a :: rest)
  | OpPtrWrite, None :: p :: c :: rest => Some (p :: c :: rest)
  | OpVecPush, None :: v :: rest => Some (v :: rest)
  | OpReadRef, _ | OpPtrRead, _ | OpReadHeader, _ | OpReserve, _
  | OpTrySubmit, _ => Some (None :: gs)
  | OpWiden _, _ | OpArenaReset, _ | OpWritePayload, _
  | OpSealChecksum, _ | OpAbortPkt, _ => Some gs
  | _, _ => None
  end.

Definition join_guards (a b : option (option storage_guards))
  : option (option storage_guards) :=
  match a, b with
  | Some None, Some x | Some x, Some None => Some x
  | Some (Some x), Some (Some y) =>
      if guards_eqb x y then Some (Some x) else None
  | _, _ => None
  end.

Fixpoint guard_flow (ar : bool) (ret : cty) (e : st_env)
  (g : list cty) (gs : storage_guards) (s : stmt)
  : option (option storage_guards) :=
  match s with
  | SSkip => if guards_fit g gs then Some (Some gs) else None
  | SReturn | STrap => Some None
  | SOp o =>
      match transfer_op e o g, guard_op o gs with
      | Some (_, g'), Some gs' =>
          if guards_fit g' gs' then Some (Some gs') else None
      | _, _ => None
      end
  | SSeq s1 s2 =>
      match check_stmt ar ret e g s1, guard_flow ar ret e g gs s1 with
      | Some (e1, Some g1), Some (Some gs1) => guard_flow ar ret e1 g1 gs1 s2
      | _, _ => None
      end
  | SBranchOpt yes no =>
      match g, gs with
      | TAbsent :: rest, None :: guards => guard_flow ar ret e rest guards no
      | TPresent a :: rest, None :: guards =>
          guard_flow ar ret e (a :: rest) (None :: guards) yes
      | TOptional a :: rest, None :: guards =>
          join_guards (guard_flow ar ret e (a :: rest) (None :: guards) yes)
                      (guard_flow ar ret e rest guards no)
      | _, _ => None
      end
  | SMatchRes yes no =>
      match g, gs with
      | TRes step :: rest, None :: guards =>
          join_guards
            (guard_flow ar ret e (map (resolve_ty step true) rest) guards yes)
            (guard_flow ar ret e (map (resolve_ty step false) rest) guards no)
      | _, _ => None
      end
  | SPopBranch yes no =>
      match g, gs with
      | TVec elem _ :: rest, v :: guards =>
          join_guards
            (guard_flow ar ret e (elem :: TVec elem false :: rest) (None :: v :: guards) yes)
            (guard_flow ar ret e (TVec elem true :: rest) (v :: guards) no)
      | _, _ => None
      end
  | SWhilePop body =>
      match g, gs with
      | TVec elem _ :: rest, v :: guards =>
          match guard_flow false ret e (elem :: TVec elem false :: rest)
                           (None :: v :: guards) body with
          | Some None => Some (Some gs)
          | Some (Some gs') => if guards_eqb gs' gs then Some (Some gs) else None
          | None => None
          end
      | _, _ => None
      end
  | SRetry _ yes no =>
      match g, gs with
      | TPkt r _ :: TRing _ :: rest, None :: ring_guard :: guards =>
          join_guards
            (guard_flow ar ret e (TPkt r PSSpent :: TRing r :: rest) gs yes)
            (guard_flow ar ret e (TPkt r (PSLive true) :: TRing r :: rest) gs no)
      | _, _ => None
      end
  | SWithUnique body =>
      match g, gs with
      | TArena reg false :: rest, a :: guards =>
          let locked_guard := option_map (fun _ => TArena reg true) a in
          match guard_flow false ret e (TRegionCap reg :: TArena reg true :: rest)
                           (None :: locked_guard :: guards) body with
          | Some None => Some None
          | Some (Some (None :: locked :: guards')) =>
              if guards_eqb [locked] [locked_guard]
              then Some (Some (a :: guards')) else None
          | _ => None
          end
      | _, _ => None
      end
  | SWithBorrow body =>
      match g, gs with
      | a :: rest, original :: guards =>
          let f := st_frame e in
          let locked := Some (TBorrowed f a) in
          match guard_flow false ret (inc_frame e) (TRef f a :: TBorrowed f a :: rest)
                           (None :: locked :: guards) body with
          | Some None => Some None
          | Some (Some (borrowed :: guards')) =>
              if guards_eqb [borrowed] [locked]
              then Some (Some (original :: guards')) else None
          | _ => None
          end
      | _, _ => None
      end
  | SWithElemMut _ body =>
      match g, gs with
      | TVec elem _ :: rest, original :: guards =>
          match guard_flow false ret e (elem :: rest) (Some elem :: guards) body with
          | Some None => Some None
          | Some (Some (element :: guards')) =>
              if guards_eqb [element] [Some elem]
              then Some (Some (original :: guards')) else None
          | _ => None
          end
      | _, _ => None
      end
  | SRingTryDestroy yes no =>
      match g, gs with
      | TRing r :: rest, None :: guards =>
          join_guards (guard_flow ar ret e (TRingSpent :: rest) gs yes)
                      (guard_flow ar ret e (TRing r :: rest) gs no)
      | _, _ => None
      end
  end.

Definition storage_checked (p : prog) : bool :=
  match guard_flow true (ret_ty p) empty_env [] [] (body p) with
  | Some _ => true
  | None => false
  end.

Definition ownership_check_prog (p : prog) : bool :=
  match check_stmt true (ret_ty p) empty_env [] (body p) with
  | Some (_, None) => returnable_ty (ret_ty p)
  | Some (e', Some g') => valid_return e' (ret_ty p) g'
  | None => false
  end.

(** Inductive derivation system corresponding to [check_stmt] and [check_prog]. *)
Inductive typed_stmt (allow_ret : bool) (ret : cty)
  : st_env -> list cty -> stmt -> st_env -> option (list cty) -> Prop :=
| CTySkip e g :
    typed_stmt allow_ret ret e g SSkip e (Some g)
| CTyOp e e' g g' o :
    transfer_op e o g = Some (e', g') ->
    typed_stmt allow_ret ret e g (SOp o) e' (Some g')
| CTySeq e e1 e2 g g1 o2 s1 s2 :
    typed_stmt allow_ret ret e g s1 e1 (Some g1) ->
    typed_stmt allow_ret ret e1 g1 s2 e2 o2 ->
    typed_stmt allow_ret ret e g (SSeq s1 s2) e2 o2
| CTyReturn e g :
    allow_ret = true ->
    valid_return e ret g = true ->
    typed_stmt allow_ret ret e g SReturn e None
| CTyTrap e g :
    typed_stmt allow_ret ret e g STrap e None
| CTyBranchAbsent e e' rest o s_some s_none :
    typed_stmt allow_ret ret e rest s_none e' o ->
    typed_stmt allow_ret ret e (TAbsent :: rest) (SBranchOpt s_some s_none) e' o
| CTyBranchPresent e e' a rest o s_some s_none :
    typed_stmt allow_ret ret e (a :: rest) s_some e' o ->
    typed_stmt allow_ret ret e (TPresent a :: rest) (SBranchOpt s_some s_none) e' o
| CTyBranchOptional e e1 e2 a rest o1 o2 o s_some s_none :
    typed_stmt allow_ret ret e (a :: rest) s_some e1 o1 ->
    typed_stmt allow_ret ret e rest s_none e2 o2 ->
    join_out o1 o2 = Some o ->
    typed_stmt allow_ret ret e (TOptional a :: rest) (SBranchOpt s_some s_none)
               (max_env e1 e2) o
| CTyMatchRes e e1 e2 step rest o1 o2 o s_sent s_busy :
    typed_stmt allow_ret ret e (map (resolve_ty step true) rest) s_sent e1 o1 ->
    typed_stmt allow_ret ret e (map (resolve_ty step false) rest) s_busy e2 o2 ->
    join_out o1 o2 = Some o ->
    typed_stmt allow_ret ret e (TRes step :: rest) (SMatchRes s_sent s_busy)
               (max_env e1 e2) o
| CTyPopBranch e e1 e2 elem ke rest o1 o2 o s_some s_none :
    typed_stmt allow_ret ret e (elem :: TVec elem false :: rest) s_some e1 o1 ->
    typed_stmt allow_ret ret e (TVec elem true :: rest) s_none e2 o2 ->
    join_out o1 o2 = Some o ->
    typed_stmt allow_ret ret e (TVec elem ke :: rest) (SPopBranch s_some s_none)
               (max_env e1 e2) o
| CTyWhilePop e elem ke ke' rest body :
    any_pending elem = false ->
    typed_stmt false ret e (elem :: TVec elem false :: rest) body
               e (Some (TVec elem ke' :: rest)) ->
    typed_stmt allow_ret ret e (TVec elem ke :: rest) (SWhilePop body)
               e (Some (TVec elem true :: rest))
| CTyRetry e e1 e2 lim r rest o1 o2 o s_sent s_ex :
    typed_stmt allow_ret ret e (TPkt r PSSpent :: TRing r :: rest) s_sent e1 o1 ->
    typed_stmt allow_ret ret e (TPkt r (PSLive true) :: TRing r :: rest) s_ex e2 o2 ->
    join_out o1 o2 = Some o ->
    typed_stmt allow_ret ret e (TPkt r (PSLive true) :: TRing r :: rest)
               (SRetry lim s_sent s_ex) (max_env e1 e2) o
| CTyWithUnique e e' reg rest rest' body :
    typed_stmt false ret e (TRegionCap reg :: TArena reg true :: rest) body
               e' (Some (TRegionCap reg :: TArena reg true :: rest')) ->
    forallb (reg_cap_free reg) rest' = true ->
    typed_stmt allow_ret ret e (TArena reg false :: rest) (SWithUnique body)
               e' (Some (TArena reg false :: rest'))
| CTyWithBorrow e e' a rest rest' body :
    borrowable a = true ->
    typed_stmt false ret (inc_frame e)
               (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest) body
               e' (Some (TBorrowed (st_frame e) a :: rest')) ->
    forallb (frame_lt (st_frame e)) rest' = true ->
    typed_stmt allow_ret ret e (a :: rest) (SWithBorrow body)
               (restore_frame e e') (Some (a :: rest'))
| CTyWithElemMut e e' idx elem ke rest rest' body :
    any_pending elem = false ->
    typed_stmt false ret e (elem :: rest) body e' (Some (elem :: rest')) ->
    typed_stmt allow_ret ret e (TVec elem ke :: rest) (SWithElemMut idx body)
               e' (Some (TVec elem ke :: rest'))
| CTyWithUniqueTrap e e' reg rest body :
    typed_stmt false ret e (TRegionCap reg :: TArena reg true :: rest) body e' None ->
    typed_stmt allow_ret ret e (TArena reg false :: rest) (SWithUnique body) e' None
| CTyWithBorrowTrap e e' a rest body :
    borrowable a = true ->
    typed_stmt false ret (inc_frame e)
      (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest) body e' None ->
    typed_stmt allow_ret ret e (a :: rest) (SWithBorrow body) (restore_frame e e') None
| CTyWithElemMutTrap e e' idx elem ke rest body :
    any_pending elem = false ->
    typed_stmt false ret e (elem :: rest) body e' None ->
    typed_stmt allow_ret ret e (TVec elem ke :: rest) (SWithElemMut idx body) e' None
| CTyWhilePopTrap e eb elem ke rest body :
    any_pending elem = false ->
    typed_stmt false ret e (elem :: TVec elem false :: rest) body eb None ->
    typed_stmt allow_ret ret e (TVec elem ke :: rest) (SWhilePop body)
      e (Some (TVec elem true :: rest))
| CTyRingTryDestroy e e1 e2 r rest o1 o2 o s_ok s_busy :
    typed_stmt allow_ret ret e (TRingSpent :: rest) s_ok e1 o1 ->
    typed_stmt allow_ret ret e (TRing r :: rest) s_busy e2 o2 ->
    join_out o1 o2 = Some o ->
    typed_stmt allow_ret ret e (TRing r :: rest) (SRingTryDestroy s_ok s_busy)
               (max_env e1 e2) o.

Inductive typed_prog (p : prog) : Prop :=
| CTyProgDiverge e' :
    typed_stmt true (ret_ty p) empty_env [] (body p) e' None ->
    returnable_ty (ret_ty p) = true ->
    typed_prog p
| CTyProgReturn e' g' :
    typed_stmt true (ret_ty p) empty_env [] (body p) e' (Some g') ->
    valid_return e' (ret_ty p) g' = true ->
    typed_prog p.

Theorem check_stmt_spec allow_ret ret e g s e' out :
  check_stmt allow_ret ret e g s = Some (e', out) <->
  typed_stmt allow_ret ret e g s e' out.
Proof.
  split.
  - revert allow_ret e g e' out.
    induction s; intros allow_ret e g e' out H; cbn in H.
    + inversion H; subst. constructor.
    + destruct (transfer_op e o g) as [[e1 g1]|] eqn:E; try discriminate.
      inversion H; subst. now constructor.
    + destruct (check_stmt allow_ret ret e g s1) as [[e1 [g1|]]|] eqn:C1;
        try discriminate.
      econstructor; [apply IHs1; exact C1 | apply IHs2; exact H].
    + destruct (allow_ret && valid_return e ret g) eqn:V; try discriminate.
      apply andb_true_iff in V as [AR VR]. inversion H; subst. now constructor.
    + inversion H; subst. constructor.
    + destruct g as [|t rest]; try discriminate.
      destruct t; try discriminate.
      * apply CTyBranchAbsent, IHs2; exact H.
      * apply CTyBranchPresent, IHs1; exact H.
      * destruct (check_stmt allow_ret ret e (t :: rest) s1) as [[e1 o1]|] eqn:C1;
          try discriminate.
        destruct (check_stmt allow_ret ret e rest s2) as [[e2 o2]|] eqn:C2;
          try discriminate.
        destruct (join_out o1 o2) as [jo|] eqn:J; try discriminate.
        inversion H; subst.
        eapply CTyBranchOptional; [apply IHs1; exact C1 | apply IHs2; exact C2 | exact J].
    + destruct g as [|t rest]; try discriminate.
      destruct t; try discriminate.
      destruct (check_stmt allow_ret ret e (map (resolve_ty step_id true) rest) s1)
        as [[e1 o1]|] eqn:C1; try discriminate.
      destruct (check_stmt allow_ret ret e (map (resolve_ty step_id false) rest) s2)
        as [[e2 o2]|] eqn:C2; try discriminate.
      destruct (join_out o1 o2) as [jo|] eqn:J; try discriminate.
      inversion H; subst.
      eapply CTyMatchRes; [apply IHs1; exact C1 | apply IHs2; exact C2 | exact J].
    + destruct g as [|t rest]; try discriminate.
      destruct t; try discriminate.
      destruct (check_stmt allow_ret ret e (t :: TVec t false :: rest) s1)
        as [[e1 o1]|] eqn:C1; try discriminate.
      destruct (check_stmt allow_ret ret e (TVec t true :: rest) s2)
        as [[e2 o2]|] eqn:C2; try discriminate.
      destruct (join_out o1 o2) as [jo|] eqn:J; try discriminate.
      inversion H; subst.
      eapply CTyPopBranch; [apply IHs1; exact C1 | apply IHs2; exact C2 | exact J].
    + destruct g as [|t rest]; try discriminate.
      destruct t; try discriminate.
      destruct (any_pending t) eqn:P; cbn in H; try discriminate.
      destruct (check_stmt false ret e (t :: TVec t false :: rest) s)
        as [[eb [gb|]]|] eqn:CB; try discriminate.
      destruct gb as [|tb rest']; try discriminate.
      destruct tb; try discriminate.
      destruct (env_eqb eb e && cty_eqb tb t && ctx_eqb rest' rest) eqn:EQ; try discriminate.
      apply andb_true_iff in EQ as [EE1 ER].
      apply andb_true_iff in EE1 as [EE ET].
      apply env_eqb_spec in EE. apply cty_eqb_spec in ET. apply ctx_eqb_spec in ER. subst.
      inversion H; subst.
      eapply CTyWhilePop; [exact P | apply IHs; exact CB].
      inversion H; subst.
      eapply CTyWhilePopTrap; [exact P | apply IHs; exact CB].
    + destruct g as [|t1 g0]; [discriminate|].
      destruct t1 as [| | | | | | | | |r1 st| | | | |]; try discriminate.
      destruct st as [cs| |]; try discriminate.
      destruct cs; try discriminate.
      destruct g0 as [|t2 rest]; [discriminate|].
      destruct t2 as [| | | | | | |r2| | | | | | |]; try discriminate.
      destruct (r1 =? r2) eqn:RE; try discriminate.
      apply Nat.eqb_eq in RE. rewrite <- RE in H.
      destruct (check_stmt allow_ret ret e (TPkt r1 PSSpent :: TRing r1 :: rest) s1)
        as [[e1 o1]|] eqn:C1; try discriminate.
      destruct (check_stmt allow_ret ret e (TPkt r1 (PSLive true) :: TRing r1 :: rest) s2)
        as [[e2 o2]|] eqn:C2; try discriminate.
      destruct (join_out o1 o2) as [jo|] eqn:J; try discriminate.
      inversion H; subst.
      eapply CTyRetry; [apply IHs1; exact C1 | apply IHs2; exact C2 | exact J].
    + destruct g as [|t rest]; [discriminate|].
      destruct t as [| | | |r0 lk0| | | | | | | | | |]; try discriminate.
      destruct lk0; try discriminate.
      destruct (check_stmt false ret e (TRegionCap r0 :: TArena r0 true :: rest) s)
        as [[e1 [g1|]]|] eqn:CB; try discriminate.
      destruct g1 as [|c1 g2]; [discriminate|].
      destruct c1 as [| | | | |r1| | | | | | | | |]; try discriminate.
      destruct g2 as [|a1 rest']; [discriminate|].
      destruct a1 as [| | | |r2 lk2| | | | | | | | | |]; try discriminate.
      destruct lk2; try discriminate.
      destruct ((r0 =? r1) && (r0 =? r2) && forallb (reg_cap_free r0) rest')
        eqn:OK; try discriminate.
      apply andb_true_iff in OK as [RR CF].
      apply andb_true_iff in RR as [R1 R2].
      apply Nat.eqb_eq in R1. apply Nat.eqb_eq in R2.
      rewrite <- R1, <- R2 in CB.
      inversion H; subst.
      eapply CTyWithUnique; [apply IHs; exact CB | exact CF].
      inversion H; subst. eapply CTyWithUniqueTrap. apply IHs; exact CB.
    + destruct g as [|a rest]; try discriminate.
      destruct (borrowable a) eqn:CM; try discriminate.
      destruct (check_stmt false ret (inc_frame e)
                  (TRef (st_frame e) a :: TBorrowed (st_frame e) a :: rest) s)
        as [[e1 [g1|]]|] eqn:CB; try discriminate.
      destruct g1 as [|b1 rest']; try discriminate.
      destruct b1 as [| | |f1 a1| | | | | | | | | | |]; try discriminate.
      destruct ((st_frame e =? f1) && cty_eqb a1 a && forallb (frame_lt (st_frame e)) rest')
        eqn:OK; try discriminate.
      apply andb_true_iff in OK as [FA FF].
      apply andb_true_iff in FA as [FE AE].
      apply Nat.eqb_eq in FE. apply cty_eqb_spec in AE.
      rewrite <- FE, AE in CB.
      inversion H; subst.
      eapply CTyWithBorrow; [exact CM | apply IHs; exact CB | exact FF].
      inversion H; subst. eapply CTyWithBorrowTrap; [exact CM | apply IHs; exact CB].
    + destruct g as [|t rest]; try discriminate.
      destruct t; try discriminate.
      destruct (any_pending t) eqn:P; cbn in H; try discriminate.
      destruct (check_stmt false ret e (t :: rest) s)
        as [[e1 [g1|]]|] eqn:CB; try discriminate.
      destruct g1 as [|elem' rest']; try discriminate.
      destruct (cty_eqb elem' t) eqn:EE; try discriminate.
      apply cty_eqb_spec in EE; subst.
      inversion H; subst.
      eapply CTyWithElemMut; [exact P | apply IHs; exact CB].
      inversion H; subst. eapply CTyWithElemMutTrap; [exact P | apply IHs; exact CB].
    + destruct g as [|t rest]; try discriminate.
      destruct t; try discriminate.
      destruct (check_stmt allow_ret ret e (TRingSpent :: rest) s1)
        as [[e1 o1]|] eqn:C1; try discriminate.
      destruct (check_stmt allow_ret ret e (TRing ring :: rest) s2)
        as [[e2 o2]|] eqn:C2; try discriminate.
      destruct (join_out o1 o2) as [jo|] eqn:J; try discriminate.
      inversion H; subst.
      eapply CTyRingTryDestroy; [apply IHs1; exact C1 | apply IHs2; exact C2 | exact J].
  - induction 1; cbn.
    + reflexivity.
    + now rewrite H.
    + now rewrite IHtyped_stmt1, IHtyped_stmt2.
    + now rewrite H, H0.
    + reflexivity.
    + assumption.
    + assumption.
    + now rewrite IHtyped_stmt1, IHtyped_stmt2, H1.
    + now rewrite IHtyped_stmt1, IHtyped_stmt2, H1.
    + now rewrite IHtyped_stmt1, IHtyped_stmt2, H1.
    + rewrite H; cbn. rewrite IHtyped_stmt.
      assert (EE : env_eqb e e = true) by (now apply env_eqb_spec).
      assert (ET : cty_eqb elem elem = true) by (now apply cty_eqb_spec).
      assert (ER : ctx_eqb rest rest = true) by (now apply ctx_eqb_spec).
      now rewrite EE, ET, ER.
    + now rewrite Nat.eqb_refl, IHtyped_stmt1, IHtyped_stmt2, H1.
    + rewrite IHtyped_stmt. now rewrite !Nat.eqb_refl, H0.
    + rewrite H, IHtyped_stmt.
      assert (AE : cty_eqb a a = true) by (now apply cty_eqb_spec).
      now rewrite Nat.eqb_refl, AE, H1.
    + rewrite H; cbn. rewrite IHtyped_stmt.
      assert (EE : cty_eqb elem elem = true) by (now apply cty_eqb_spec).
      now rewrite EE.
    + now rewrite IHtyped_stmt.
    + now rewrite H, IHtyped_stmt.
    + now rewrite H; cbn; rewrite IHtyped_stmt.
    + now rewrite H; cbn; rewrite IHtyped_stmt.
    + now rewrite IHtyped_stmt1, IHtyped_stmt2, H1.
Qed.

Theorem ownership_check_prog_spec p : ownership_check_prog p = true <-> typed_prog p.
Proof.
  unfold ownership_check_prog. split; intros H.
  - destruct (check_stmt true (ret_ty p) empty_env [] (body p))
      as [[e' [g'|]]|] eqn:C; try discriminate.
    + eapply CTyProgReturn; [apply check_stmt_spec; exact C | exact H].
    + eapply CTyProgDiverge; [apply check_stmt_spec; exact C | exact H].
  - destruct H as [e' T R | e' g' T V];
      apply check_stmt_spec in T; rewrite T; assumption.
Qed.

Definition check_prog (p : prog) : bool :=
  ownership_check_prog p && storage_checked p.

Theorem check_prog_spec p :
  check_prog p = true <-> typed_prog p /\ storage_checked p = true.
Proof.
  unfold check_prog. rewrite andb_true_iff, ownership_check_prog_spec. reflexivity.
Qed.

Print Assumptions check_prog_spec.

(** A successful atomic storage check retains every protected owner and
    checks its required storage type before subsequent statements execute. *)
Theorem guard_flow_op_storage ar ret e g gs o gs' :
  guard_flow ar ret e g gs (SOp o) = Some (Some gs') ->
  exists e' g',
    transfer_op e o g = Some (e', g') /\
    guard_op o gs = Some gs' /\ guards_fit g' gs' = true.
Proof.
  cbn [guard_flow].
  destruct (transfer_op e o g) as [[e' g']|] eqn:T;
    destruct (guard_op o gs) as [next|] eqn:G; try discriminate.
  destruct (guards_fit g' next) eqn:F; try discriminate.
  intros E. inversion E; subst next.
  exists e', g'. repeat split; auto.
Qed.

Definition guard_count (gs : storage_guards) : nat :=
  length (filter (fun x => match x with Some _ => true | None => false end) gs).

Lemma take_nth_guard_count n gs a rest :
  take_nth n gs = Some (a, rest) ->
  guard_count (a :: rest) = guard_count gs.
Proof.
  revert gs a rest. induction n; intros gs a rest T;
    destruct gs as [|x xs]; cbn in T; try discriminate.
  - inversion T; subst. reflexivity.
  - destruct (take_nth n xs) as [[v vs]|] eqn:E; try discriminate.
    inversion T; subst. specialize (IHn _ _ _ E).
    unfold guard_count in *; cbn in *.
    destruct a, x; cbn in *; lia.
Qed.

Theorem guard_op_preserves_count o gs gs' :
  guard_op o gs = Some gs' -> guard_count gs' = guard_count gs.
Proof.
  destruct o; cbn [guard_op]; intros G;
    try (inversion G; reflexivity).
  - destruct gs as [|x xs]; try discriminate.
    destruct x; try discriminate. inversion G; reflexivity.
  - destruct (take_nth slot gs) as [[v rest]|] eqn:E; try discriminate.
    inversion G; subst. now apply take_nth_guard_count in E.
  - destruct gs as [|x xs]; try discriminate. inversion G; reflexivity.
  - destruct gs as [|x xs]; try discriminate.
    destruct x; try discriminate. inversion G; reflexivity.
  - destruct gs as [|x [|y rest]]; try discriminate;
      destruct x; try discriminate; inversion G; reflexivity.
  - destruct gs as [|x xs]; try discriminate.
    destruct x; try discriminate. inversion G; reflexivity.
  - destruct gs as [|x [|y [|z rest]]]; try discriminate;
      destruct x; try discriminate; inversion G; reflexivity.
  - destruct gs as [|x [|y rest]]; try discriminate;
      destruct x; try discriminate; inversion G; reflexivity.
  - destruct gs as [|x xs]; try discriminate.
    destruct x; try discriminate. inversion G; reflexivity.
Qed.

Print Assumptions guard_flow_op_storage.
Print Assumptions guard_op_preserves_count.

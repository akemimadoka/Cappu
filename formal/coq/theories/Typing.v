From Coq Require Import List Bool.
From ResourceCore Require Export Calculus.
Import ListNotations.

(** Absent, Present and Optional distinguish the reachable variants. *)
Inductive ty :=
| UnitT | Live | Spent | Absent | Present (payload : ty) | Optional (payload : ty).

Fixpoint droppable (t : ty) : bool :=
  match t with
  | Live => false
  | Present a | Optional a => droppable a
  | _ => true
  end.

Fixpoint copyable (t : ty) : bool :=
  match t with
  | UnitT | Absent => true
  | Present a | Optional a => copyable a
  | Live | Spent => false
  end.

(** Widen return types by including more possible variants. *)
Fixpoint fits (t expected : ty) : bool :=
  match t, expected with
  | UnitT, UnitT | Live, Live | Spent, Spent
  | Absent, Absent | Absent, Optional _ => true
  | Present a, Present b | Present a, Optional b | Optional a, Optional b => fits a b
  | _, _ => false
  end.

Definition context := list ty.
Definition transfer (o : op) (g : context) : option context :=
  match o, g with
  | PushUnit, _ => Some (UnitT :: g)
  | PushNone, _ => Some (Absent :: g)
  | Wrap, a :: rest => Some (Present a :: rest)
  | Issue, _ => Some (Optional Live :: g)
  | Move n, _ =>
      match take_slot n g with
      | Some (a, rest) => Some (a :: rest)
      | None => None
      end
  | CopyTop, a :: rest => if copyable a then Some (a :: a :: rest) else None
  | DropTop, a :: rest => if droppable a then Some rest else None
  | Discharge, Live :: rest => Some (Spent :: rest)
  | _, _ => None
  end.

(** [typed r g c] checks all reachable exits against a common result type. *)
Inductive typed (r : ty) : context -> code -> Prop :=
| TyReturn a g : fits a r = true -> forallb droppable g = true ->
    typed r (a :: g) Return
| TyThen g d o k : transfer o g = Some d -> typed r d k ->
    typed r g (Then o k)
| TyAbsent g p e : typed r g e -> typed r (Absent :: g) (Branch p e)
| TyPresent g a p e : typed r (a :: g) p ->
    typed r (Present a :: g) (Branch p e)
| TyOptional g a p e : typed r (a :: g) p -> typed r g e ->
    typed r (Optional a :: g) (Branch p e)
| TyTry g s k : typed r (Spent :: g) s -> typed r (Live :: g) k ->
    typed r (Live :: g) (TryDischarge s k)
| TyTrap g : typed r g Trap.

Fixpoint check (r : ty) (g : context) (c : code) : bool :=
  match c with
  | Return =>
      match g with
      | a :: rest => fits a r && forallb droppable rest
      | [] => false
      end
  | Then o k =>
      match transfer o g with Some d => check r d k | None => false end
  | Branch p e =>
      match g with
      | Absent :: rest => check r rest e
      | Present a :: rest => check r (a :: rest) p
      | Optional a :: rest => check r (a :: rest) p && check r rest e
      | _ => false
      end
  | TryDischarge s k =>
      match g with
      | Live :: rest => check r (Spent :: rest) s && check r (Live :: rest) k
      | _ => false
      end
  | Trap => true
  end.

Theorem check_spec r g c : check r g c = true <-> typed r g c.
Proof.
  split.
  - revert g. induction c; intros g H; simpl in H.
    + destruct g; try discriminate. apply andb_true_iff in H as [F D].
      now constructor.
    + destruct (transfer o g) as [d|] eqn:E; try discriminate.
      econstructor; eauto.
    + destruct g as [|a g]; try discriminate. destruct a; try discriminate;
        try (constructor; auto; fail).
      apply andb_true_iff in H as [P E]. constructor; auto.
    + destruct g as [|a g]; try discriminate. destruct a; try discriminate.
      apply andb_true_iff in H as [S K]. constructor; auto.
    + constructor.
  - induction 1; simpl; try solve [congruence | now rewrite H | now apply andb_true_iff].
Qed.

Print Assumptions check_spec.

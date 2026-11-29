From Coq Require Import List.
Import ListNotations.

(** A nameless, sequential ownership IR. Slot zero is the most recent
    binding. No source identifiers, concrete grammar, or device API. *)
Inductive op :=
| PushUnit | PushNone | Wrap | Issue
| Move (slot : nat) | CopyTop | DropTop | Discharge.

Inductive code :=
| Return
| Then (o : op) (k : code)
| Branch (present absent : code)
| TryDischarge (success retained : code)
| Trap.

(** Remove a binding, preserving the relative order of the other bindings. *)
Fixpoint take_slot {A} (n : nat) (xs : list A) : option (A * list A) :=
  match n, xs with
  | 0, x :: rest => Some (x, rest)
  | S n', x :: rest =>
      match take_slot n' rest with
      | Some (y, ys) => Some (y, x :: ys)
      | None => None
      end
  | _, [] => None
  end.

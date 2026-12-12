//! Operand matches (§2.6.1). The ordinary type pass reads a match nested in
//! an expression in place, so the operand's context reaches every arm.
//! Before ownership checking, each such match becomes statements ahead of its
//! full expression: every operand evaluated before it moves into the hidden
//! storage `$t` that name resolution reserved, in evaluation order, the match
//! stores its result into its own storage `$m`, and the rest of the
//! expression reads both.
//!
//! Hidden storage is ordinary block-local storage numbered in creation order.
//! A `return` in an arm therefore cleans the arm locals, then the earlier
//! operands, then the enclosing locals, all in reverse creation order (ME20,
//! ME22–ME26), and no later pass sees an operand match.
//!
//! An operand that runs only on some edges keeps that edge. `a && b` with a
//! match in `b` stores `a` into its hidden result `$s` and evaluates `b`,
//! with its statements, only under `if $s`; `a || b` does so under the
//! `else` edge. A loop condition with a match runs on every round:
//! `while c { body }` becomes `let mut $w = true; while $w { if c { body }
//! else { $w = false; } }`, so the condition's statements run before each
//! body and once more before the loop ends; `while let Some(x) = v` with a
//! match in `v` likewise becomes a flagged loop around `match v`, whose
//! `None` arm clears the flag. Shapes that would move a
//! temporary past the end of its full expression, or end it early, stay
//! unsupported: an earlier operand that projects a field out of a temporary
//! with cleanup, either operand of such a short circuit doing so (`$s = a`
//! and `$s = b` end before the original expression), and the remainder of a
//! projected match result with cleanup.

use crate::destruction::needs_cleanup;
use crate::scalar::BinaryOp;
use crate::syntax::*;
use crate::Diagnostic;

pub(crate) fn lower(body: &mut Block) -> Result<(), Diagnostic> {
    Hoister.block(body)
}

struct Hoister;

impl Hoister {
    fn block(&mut self, body: &mut Block) -> Result<(), Diagnostic> {
        for stmt in std::mem::take(body) {
            self.stmt(stmt, body)?;
        }
        Ok(())
    }

    fn stmt(&mut self, mut stmt: Stmt, out: &mut Block) -> Result<(), Diagnostic> {
        if let StmtKind::WhileLet { value, .. } = &stmt.kind {
            if matches!(value.kind, ExprKind::Hoisted { .. }) {
                return self.while_let(stmt, out);
            }
        }
        let mut before = Vec::new();
        match &mut stmt.kind {
            StmtKind::Let { value, .. }
            | StmtKind::Eval(value)
            | StmtKind::Return(value)
            | StmtKind::Assign { value, .. }
            | StmtKind::AssignName { value, .. }
            | StmtKind::Store { value, .. } => self.expr(value, &mut before)?,
            // The place is not evaluated before the value (unit 2a).
            StmtKind::AssignPlace { target, value } => {
                unsupported_in(target, "a match in an assignment target")?;
                self.expr(value, &mut before)?;
            }
            StmtKind::If {
                condition,
                then_body,
                else_body,
            } => {
                self.expr(condition, &mut before)?;
                self.block(then_body)?;
                self.block(else_body)?;
            }
            StmtKind::While { condition, body } => {
                // Name resolution gave a condition with a match the flag.
                if let ExprKind::Hoisted { local, value } = &mut condition.kind {
                    let flag = *local;
                    let span = condition.span;
                    let test = std::mem::replace(value.as_mut(), unit(span));
                    before.push(Stmt {
                        kind: StmtKind::Let {
                            mutable: true,
                            name: format!("$w{flag}"),
                            local: flag,
                            annotation: Some(Ty::Bool),
                            value: boolean(true, span),
                        },
                        span,
                    });
                    *condition = read(flag, span);
                    let round = Stmt {
                        kind: StmtKind::If {
                            condition: test,
                            then_body: std::mem::take(body),
                            else_body: vec![Stmt {
                                kind: StmtKind::Assign {
                                    local: flag,
                                    value: boolean(false, span),
                                },
                                span,
                            }],
                        },
                        span: stmt.span,
                    };
                    self.stmt(round, body)?;
                } else {
                    self.block(body)?;
                }
            }
            StmtKind::WhileLet { arm, .. } => self.block(&mut arm.body)?,
            StmtKind::Block(body) => self.block(body)?,
            StmtKind::Match { value, arms, .. } => {
                self.expr(value, &mut before)?;
                for arm in arms {
                    self.block(&mut arm.body)?;
                }
            }
            StmtKind::Declare { .. } => {}
        }
        out.append(&mut before);
        out.push(stmt);
        Ok(())
    }

    /// `while let Some(x) = v { body }` whose value has a match, under the
    /// flag that name resolution reserved: `let mut $w = true; while $w {
    /// match v { Some(x) => { body }, None => { $w = false; } } }`. Each round
    /// runs the value's statements, its operand boundary and either the body
    /// or the exit edge, as the original loop does.
    fn while_let(&mut self, stmt: Stmt, out: &mut Block) -> Result<(), Diagnostic> {
        let StmtKind::WhileLet { value, arm } = stmt.kind else {
            unreachable!("checked by the caller")
        };
        let span = value.span;
        let ExprKind::Hoisted { local: flag, value } = value.kind else {
            unreachable!("checked by the caller")
        };
        out.push(Stmt {
            kind: StmtKind::Let {
                mutable: true,
                name: format!("$w{flag}"),
                local: flag,
                annotation: Some(Ty::Bool),
                value: boolean(true, span),
            },
            span,
        });
        let exit = Arm {
            pattern: Pattern::Member {
                case: "Option.None".into(),
                name: None,
                local: usize::MAX,
                with_payload: false,
            },
            body: vec![Stmt {
                kind: StmtKind::Assign {
                    local: flag,
                    value: boolean(false, span),
                },
                span,
            }],
            reachable: true,
            members: Vec::new(),
            span,
        };
        let round = Stmt {
            kind: StmtKind::Match {
                value: *value,
                arms: vec![arm, exit],
                result: None,
            },
            span: stmt.span,
        };
        let mut body = Vec::new();
        self.stmt(round, &mut body)?;
        out.push(Stmt {
            kind: StmtKind::While {
                condition: read(flag, span),
                body,
            },
            span: stmt.span,
        });
        Ok(())
    }

    /// Lower `expr`, appending the statements that must run before what
    /// remains of it to `before`.
    fn expr(&mut self, expr: &mut Expr, before: &mut Vec<Stmt>) -> Result<(), Diagnostic> {
        match &mut expr.kind {
            ExprKind::MatchValue(_) => {
                let ExprKind::MatchValue(value) = std::mem::replace(&mut expr.kind, ExprKind::Unit)
                else {
                    unreachable!()
                };
                let local = value.local();
                let ValueMatch { declare, statement } = *value;
                before.push(declare);
                self.stmt(statement, before)?;
                expr.kind = ExprKind::Read { local, copy: None };
            }
            ExprKind::Hoisted { value, .. } if short_circuit(value) => {
                let ExprKind::Hoisted { local, value } =
                    std::mem::replace(&mut expr.kind, ExprKind::Unit)
                else {
                    unreachable!()
                };
                let Expr {
                    kind:
                        ExprKind::Binary {
                            op,
                            mut left,
                            mut right,
                        },
                    span,
                    ..
                } = *value
                else {
                    unreachable!()
                };
                self.expr(&mut left, before)?;
                let mut edge = Vec::new();
                self.expr(&mut right, &mut edge)?;
                // `$s = a` and `$s = b` end before the original full
                // expression does, so a remainder with cleanup left by
                // either operand would be cleaned early (§2.3.1).
                if let Some(span) = temporary_projection(&left).or(temporary_projection(&right)) {
                    return Err(Diagnostic::unsupported(
                        span,
                        "projecting a field out of a temporary with cleanup in a short circuit with a match is not implemented",
                    ));
                }
                edge.push(Stmt {
                    span: right.span,
                    kind: StmtKind::Assign {
                        local,
                        value: *right,
                    },
                });
                before.push(Stmt {
                    kind: StmtKind::Let {
                        mutable: true,
                        name: format!("$s{local}"),
                        local,
                        annotation: Some(Ty::Bool),
                        value: *left,
                    },
                    span,
                });
                let (then_body, else_body) = match op {
                    BinaryOp::And => (edge, Vec::new()),
                    _ => (Vec::new(), edge),
                };
                before.push(Stmt {
                    kind: StmtKind::If {
                        condition: read(local, span),
                        then_body,
                        else_body,
                    },
                    span,
                });
                expr.kind = ExprKind::Read { local, copy: None };
            }
            ExprKind::Hoisted { value, .. } => self.expr(value, before)?,
            ExprKind::Call { args, .. }
            | ExprKind::Vector { args, .. }
            | ExprKind::Alloc { args, .. } => self.operands(args.iter_mut().collect(), before)?,
            ExprKind::Record { fields, .. } => {
                self.operands(fields.iter_mut().map(|(_, value)| value).collect(), before)?
            }
            ExprKind::Binary { op, left, right } if op.logical() => {
                // A match in `right` made the operation a short circuit above.
                debug_assert!(!contains_match(right));
                self.expr(left, before)?;
            }
            ExprKind::Binary { left, right, .. } => {
                self.operands(vec![left.as_mut(), right.as_mut()], before)?
            }
            ExprKind::Field { value, .. } => {
                if matches!(value.kind, ExprKind::MatchValue(_))
                    && value.checked_ty.as_ref().is_none_or(needs_cleanup)
                {
                    return Err(Diagnostic::unsupported(
                        expr.span,
                        "projecting a field out of a match result with cleanup is not implemented",
                    ));
                }
                self.expr(value, before)?;
            }
            ExprKind::Some(value) | ExprKind::Unary { value, .. } | ExprKind::Deref(value) => {
                self.expr(value, before)?
            }
            ExprKind::HeapInit {
                slot: first,
                value: second,
            }
            | ExprKind::Replace {
                target: first,
                value: second,
            } => self.operands(vec![first.as_mut(), second.as_mut()], before)?,
            ExprKind::HeapTake(value) | ExprKind::HeapBorrow { owner: value, .. } => {
                self.expr(value, before)?
            }
            ExprKind::Borrow(value) | ExprKind::BorrowMut(value) => {
                unsupported_in(value, "borrowing a match result")?
            }
            ExprKind::HeapReserve(_)
            | ExprKind::BorrowPlace { .. }
            | ExprKind::ReadRef { .. }
            | ExprKind::ReadPlace { .. }
            | ExprKind::Unit
            | ExprKind::Boolean(_)
            | ExprKind::ByteString(_)
            | ExprKind::Integer { .. }
            | ExprKind::Read { .. }
            | ExprKind::None => {}
            ExprKind::Construct { .. } | ExprKind::Name(_) | ExprKind::CallName { .. } => {
                unreachable!("resolved expression")
            }
        }
        Ok(())
    }

    /// Operands evaluated left to right. Before the statements of an operand
    /// that contains a match, every earlier operand that name resolution
    /// reserved storage for is evaluated into it, once and in order.
    fn operands(
        &mut self,
        operands: Vec<&mut Expr>,
        before: &mut Vec<Stmt>,
    ) -> Result<(), Diagnostic> {
        let mut earlier: Vec<&mut Expr> = Vec::new();
        for operand in operands {
            let mut inner = Vec::new();
            self.expr(operand, &mut inner)?;
            if !inner.is_empty() {
                for previous in earlier.drain(..) {
                    hoist(previous, before)?;
                }
                before.append(&mut inner);
            }
            earlier.push(operand);
        }
        Ok(())
    }
}

/// Evaluate a reserved operand into its hidden storage; the operand then
/// reads that storage.
fn hoist(operand: &mut Expr, before: &mut Vec<Stmt>) -> Result<(), Diagnostic> {
    let ExprKind::Hoisted { local, value } = &mut operand.kind else {
        return Ok(());
    };
    if let Some(span) = temporary_projection(value) {
        return Err(Diagnostic::unsupported(
            span,
            "a match after an operand that projects a field out of a temporary with cleanup is not implemented",
        ));
    }
    let local = *local;
    let span = operand.span;
    let value = std::mem::replace(
        value.as_mut(),
        Expr {
            checked_ty: None,
            kind: ExprKind::Unit,
            span,
        },
    );
    let annotation = value.checked_ty.clone();
    *operand = Expr {
        checked_ty: annotation.clone(),
        kind: ExprKind::Read { local, copy: None },
        span,
    };
    before.push(Stmt {
        kind: StmtKind::Let {
            mutable: false,
            name: format!("$t{local}"),
            local,
            annotation,
            value,
        },
        span,
    });
    Ok(())
}

/// An operand that no statement can change and whose evaluation has no
/// effect: it stays in place after an operand match. A match itself, and a
/// short circuit with a match, become reads of their hidden results.
pub(crate) fn stable(expr: &Expr) -> bool {
    match &expr.kind {
        ExprKind::Unit
        | ExprKind::Boolean(_)
        | ExprKind::ByteString(_)
        | ExprKind::Integer { .. }
        | ExprKind::None
        | ExprKind::MatchValue(_) => true,
        ExprKind::Hoisted { value, .. } => short_circuit(value),
        _ => false,
    }
}

/// A logical operation whose right operand holds a match; name resolution
/// reserved its result storage.
fn short_circuit(expr: &Expr) -> bool {
    matches!(&expr.kind, ExprKind::Binary { op, right, .. } if op.logical() && contains_match(right))
}

fn unit(span: Span) -> Expr {
    Expr {
        checked_ty: None,
        kind: ExprKind::Unit,
        span,
    }
}

fn boolean(value: bool, span: Span) -> Expr {
    Expr {
        checked_ty: Some(Ty::Bool),
        kind: ExprKind::Boolean(value),
        span,
    }
}

fn read(local: usize, span: Span) -> Expr {
    Expr {
        checked_ty: Some(Ty::Bool),
        kind: ExprKind::Read { local, copy: None },
        span,
    }
}

/// Each operand match in the expressions of `stmt`, outside nested
/// statements and outside other operand matches.
pub(crate) fn each_match(
    stmt: &mut Stmt,
    f: &mut impl FnMut(&mut ValueMatch) -> Result<(), Diagnostic>,
) -> Result<(), Diagnostic> {
    match &mut stmt.kind {
        StmtKind::Let { value, .. }
        | StmtKind::Eval(value)
        | StmtKind::Return(value)
        | StmtKind::Assign { value, .. }
        | StmtKind::AssignName { value, .. }
        | StmtKind::Store { value, .. }
        | StmtKind::WhileLet { value, .. }
        | StmtKind::Match { value, .. } => matches_in(value, f),
        StmtKind::AssignPlace { target, value } => {
            matches_in(target, f)?;
            matches_in(value, f)
        }
        StmtKind::If { condition, .. } | StmtKind::While { condition, .. } => {
            matches_in(condition, f)
        }
        StmtKind::Block(_) | StmtKind::Declare { .. } => Ok(()),
    }
}

fn matches_in(
    expr: &mut Expr,
    f: &mut impl FnMut(&mut ValueMatch) -> Result<(), Diagnostic>,
) -> Result<(), Diagnostic> {
    match &mut expr.kind {
        ExprKind::MatchValue(value) => f(value),
        ExprKind::Call { args, .. }
        | ExprKind::CallName { args, .. }
        | ExprKind::Vector { args, .. }
        | ExprKind::Alloc { args, .. } => args.iter_mut().try_for_each(|arg| matches_in(arg, f)),
        ExprKind::Record { fields, .. } | ExprKind::Construct { fields, .. } => fields
            .iter_mut()
            .try_for_each(|(_, value)| matches_in(value, f)),
        ExprKind::Binary {
            left: a, right: b, ..
        }
        | ExprKind::HeapInit { slot: a, value: b }
        | ExprKind::Replace {
            target: a,
            value: b,
        } => {
            matches_in(a, f)?;
            matches_in(b, f)
        }
        ExprKind::Field { value, .. }
        | ExprKind::Some(value)
        | ExprKind::Unary { value, .. }
        | ExprKind::Deref(value)
        | ExprKind::Borrow(value)
        | ExprKind::BorrowMut(value)
        | ExprKind::HeapTake(value)
        | ExprKind::HeapBorrow { owner: value, .. }
        | ExprKind::Hoisted { value, .. } => matches_in(value, f),
        ExprKind::HeapReserve(_)
        | ExprKind::BorrowPlace { .. }
        | ExprKind::ReadRef { .. }
        | ExprKind::ReadPlace { .. }
        | ExprKind::Unit
        | ExprKind::Boolean(_)
        | ExprKind::ByteString(_)
        | ExprKind::Integer { .. }
        | ExprKind::Name(_)
        | ExprKind::Read { .. }
        | ExprKind::None => Ok(()),
    }
}

/// Whether an expression contains an operand match outside nested blocks.
pub(crate) fn contains_match(expr: &Expr) -> bool {
    let mut found = false;
    visit(expr, &mut |expr| {
        found |= matches!(expr.kind, ExprKind::MatchValue(_));
    });
    found
}

fn unsupported_in(expr: &Expr, what: &str) -> Result<(), Diagnostic> {
    if contains_match(expr) {
        return Err(Diagnostic::unsupported(
            expr.span,
            format!("{what} is not implemented"),
        ));
    }
    Ok(())
}

/// A field projected out of a value that is not a place: its owner remainder
/// is a temporary that ends with the full expression, not with the hidden
/// storage of a hoisted operand.
fn temporary_projection(expr: &Expr) -> Option<Span> {
    let mut found = None;
    visit(expr, &mut |expr| {
        if let ExprKind::Field { value, .. } = &expr.kind {
            let mut base = value.as_ref();
            while let ExprKind::Field { value, .. } = &base.kind {
                base = value;
            }
            let place = matches!(
                base.kind,
                ExprKind::Read { .. }
                    | ExprKind::ReadPlace { .. }
                    | ExprKind::ReadRef { .. }
                    | ExprKind::Deref(_)
            );
            if !place && value.checked_ty.as_ref().is_none_or(needs_cleanup) {
                found = found.or(Some(expr.span));
            }
        }
    });
    found
}

/// Every expression in `expr`, outside nested statements.
fn visit(expr: &Expr, f: &mut impl FnMut(&Expr)) {
    f(expr);
    match &expr.kind {
        ExprKind::Call { args, .. }
        | ExprKind::CallName { args, .. }
        | ExprKind::Vector { args, .. }
        | ExprKind::Alloc { args, .. } => args.iter().for_each(|arg| visit(arg, f)),
        ExprKind::Record { fields, .. } | ExprKind::Construct { fields, .. } => {
            fields.iter().for_each(|(_, value)| visit(value, f))
        }
        ExprKind::Binary { left, right, .. } => {
            visit(left, f);
            visit(right, f);
        }
        ExprKind::HeapInit { slot: a, value: b }
        | ExprKind::Replace {
            target: a,
            value: b,
        } => {
            visit(a, f);
            visit(b, f);
        }
        ExprKind::Field { value, .. }
        | ExprKind::Some(value)
        | ExprKind::Unary { value, .. }
        | ExprKind::Deref(value)
        | ExprKind::Borrow(value)
        | ExprKind::BorrowMut(value)
        | ExprKind::HeapTake(value)
        | ExprKind::HeapBorrow { owner: value, .. }
        | ExprKind::Hoisted { value, .. } => visit(value, f),
        ExprKind::HeapReserve(_)
        | ExprKind::BorrowPlace { .. }
        | ExprKind::ReadRef { .. }
        | ExprKind::ReadPlace { .. }
        | ExprKind::Unit
        | ExprKind::Boolean(_)
        | ExprKind::ByteString(_)
        | ExprKind::Integer { .. }
        | ExprKind::Name(_)
        | ExprKind::Read { .. }
        | ExprKind::None
        | ExprKind::MatchValue(_) => {}
    }
}

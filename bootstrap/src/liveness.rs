//! Backward local liveness for the checked, structurally stable AST. Keys are
//! node addresses, used only during the second checker pass; no pointer is
//! dereferenced. That pass updates annotations but does not move AST nodes.
use crate::syntax::*;
use std::collections::{BTreeMap, BTreeSet};

/// Locals that are used later. A record local holding references is live as a
/// whole only through whole uses; a field use keeps just that place live, so
/// each reference leaf ends at its own last use (D077).
#[derive(Clone, Default, PartialEq, Eq)]
pub(crate) struct Live {
    locals: BTreeSet<usize>,
    places: BTreeSet<(usize, Vec<usize>)>,
}

impl Live {
    fn insert(&mut self, local: usize) {
        self.locals.insert(local);
    }
    fn remove(&mut self, local: usize) {
        self.locals.remove(&local);
        self.places.retain(|(holder, _)| *holder != local);
    }
    fn extend(&mut self, other: &Self) {
        self.locals.extend(&other.locals);
        self.places.extend(other.places.iter().cloned());
    }
    /// Whether any part of `local` is used later.
    pub fn contains(&self, local: usize) -> bool {
        self.locals.contains(&local) || self.places.iter().any(|(holder, _)| *holder == local)
    }
    /// Every live place; an empty path is the whole local.
    pub fn places(&self) -> impl Iterator<Item = (usize, &[usize])> {
        let whole = self.locals.iter().map(|local| (*local, &[][..]));
        whole.chain(self.places.iter().map(|(local, path)| (*local, &path[..])))
    }
}

#[derive(Default)]
pub(crate) struct Liveness {
    /// Record locals holding references.
    holders: BTreeSet<usize>,
    pub before_expr: BTreeMap<usize, Live>,
    pub after_expr: BTreeMap<usize, Live>,
    pub before_stmt: BTreeMap<usize, Live>,
    pub after_stmt: BTreeMap<usize, Live>,
}
pub(crate) fn key<T>(node: &T) -> usize {
    node as *const T as usize
}

impl Liveness {
    pub fn analyze(body: &Block) -> Self {
        let mut result = Self::default();
        holders(body, &mut result.holders);
        result.block(body, Live::default());
        result
    }
    fn place(&self, live: &mut Live, local: usize, path: &[usize]) {
        if path.is_empty() || !self.holders.contains(&local) {
            live.insert(local);
        } else {
            live.places.insert((local, path.to_vec()));
        }
    }
    fn expr(&mut self, expr: &Expr, after: Live) -> Live {
        self.after_expr.insert(key(expr), after.clone());
        let mut before = after;
        match &expr.kind {
            ExprKind::Replace { target, value }
            | ExprKind::HeapInit {
                slot: target,
                value,
            } => {
                let next = self.expr(value, before);
                before = self.expr(target, next);
            }
            ExprKind::Read { local, .. } | ExprKind::ReadRef { local, .. } => {
                before.insert(*local);
            }
            ExprKind::ReadPlace { local, path, .. } | ExprKind::BorrowPlace { local, path, .. } => {
                self.place(&mut before, *local, path);
            }
            ExprKind::Call { args, .. }
            | ExprKind::CallName { args, .. }
            | ExprKind::Vector { args, .. }
            | ExprKind::Alloc { args, .. } => {
                for arg in args.iter().rev() {
                    before = self.expr(arg, before);
                }
            }
            ExprKind::Record { fields, .. } | ExprKind::Construct { fields, .. } => {
                for (_, value) in fields.iter().rev() {
                    before = self.expr(value, before);
                }
            }
            ExprKind::Binary { op, left, right } => {
                let right_before = self.expr(right, before.clone());
                let skipped = matches!(
                    (*op, known_bool(left)),
                    (crate::scalar::BinaryOp::And, Some(false))
                        | (crate::scalar::BinaryOp::Or, Some(true))
                );
                if !skipped {
                    before.extend(&right_before);
                }
                before = self.expr(left, before);
            }
            ExprKind::Some(value)
            | ExprKind::HeapTake(value)
            | ExprKind::HeapBorrow { owner: value, .. }
            | ExprKind::Unary { value, .. }
            | ExprKind::Field { value, .. }
            | ExprKind::Borrow(value)
            | ExprKind::BorrowMut(value)
            | ExprKind::Deref(value) => {
                before = self.expr(value, before);
            }
            ExprKind::HeapReserve(_)
            | ExprKind::Unit
            | ExprKind::Boolean(_)
            | ExprKind::ByteString(_)
            | ExprKind::Integer { .. }
            | ExprKind::None
            | ExprKind::Name(_) => {}
            ExprKind::MatchValue(_) | ExprKind::Hoisted { .. } => {
                unreachable!("operand matches are lowered first")
            }
        }
        self.before_expr.insert(key(expr), before.clone());
        before
    }
    fn block(&mut self, body: &Block, mut after: Live) -> Live {
        for stmt in body.iter().rev() {
            after = self.stmt(stmt, after);
        }
        after
    }
    fn stmt(&mut self, stmt: &Stmt, after: Live) -> Live {
        self.after_stmt.insert(key(stmt), after.clone());
        let mut before = after.clone();
        match &stmt.kind {
            StmtKind::Let { local, value, .. } | StmtKind::Assign { local, value } => {
                before.remove(*local);
                before = self.expr(value, before);
            }
            StmtKind::Eval(value) => before = self.expr(value, before),
            StmtKind::Return(value) => before = self.expr(value, Live::default()),
            StmtKind::Store {
                local, path, value, ..
            } => {
                self.place(&mut before, *local, path);
                before = self.expr(value, before);
            }
            StmtKind::If {
                condition,
                then_body,
                else_body,
            } => {
                let then_before = self.block(then_body, after.clone());
                let else_before = self.block(else_body, after);
                before = match known_bool(condition) {
                    Some(true) => then_before,
                    Some(false) => else_before,
                    None => {
                        let mut either = then_before;
                        either.extend(&else_before);
                        either
                    }
                };
                before = self.expr(condition, before);
            }
            StmtKind::While { condition, body } => {
                let truth = known_bool(condition);
                let exit = if truth == Some(true) {
                    Live::default()
                } else {
                    after
                };
                // Reuse nested fixed points as outer successor sets grow;
                // restarting each nested loop would be exponential in depth.
                let mut header = self
                    .before_stmt
                    .get(&key(stmt))
                    .cloned()
                    .unwrap_or_default();
                header.extend(&exit);
                loop {
                    let body_before = self.block(body, header.clone());
                    let mut next = exit.clone();
                    if truth != Some(false) {
                        next.extend(&body_before);
                    }
                    next = self.expr(condition, next);
                    if next == header {
                        break;
                    }
                    header = next;
                }
                before = header;
            }
            StmtKind::WhileLet { value, arm } => {
                // header = value-before(exit ∪ (body-before \ binding)).
                let mut header = self
                    .before_stmt
                    .get(&key(stmt))
                    .cloned()
                    .unwrap_or_default();
                header.extend(&after);
                loop {
                    let mut next = self.block(&arm.body, header.clone());
                    if let Some(local) = arm.pattern.local() {
                        next.remove(local);
                    }
                    next.extend(&after);
                    next = self.expr(value, next);
                    if next == header {
                        break;
                    }
                    header = next;
                }
                before = header;
            }
            StmtKind::Block(body) => before = self.block(body, after),
            // Undefined until an arm stores the result.
            StmtKind::Declare { local, .. } => {
                before.remove(*local);
            }
            StmtKind::Match { value, arms, .. } => {
                before = Live::default();
                for arm in arms {
                    let mut entry = self.block(&arm.body, after.clone());
                    if let Some(local) = arm.pattern.local() {
                        entry.remove(local);
                    }
                    before.extend(&entry);
                }
                before = self.expr(value, before);
            }
            StmtKind::AssignName { .. } | StmtKind::AssignPlace { .. } => {
                unreachable!("checked AST")
            }
        }
        self.before_stmt.insert(key(stmt), before.clone());
        before
    }
}

/// Locals bound to a record that holds references.
fn holders(body: &Block, out: &mut BTreeSet<usize>) {
    for stmt in body {
        match &stmt.kind {
            StmtKind::Let { local, value, .. } => {
                if matches!(&value.checked_ty, Some(ty @ Ty::Record(_)) if ty.contains_reference())
                {
                    out.insert(*local);
                }
            }
            StmtKind::If {
                then_body,
                else_body,
                ..
            } => {
                holders(then_body, out);
                holders(else_body, out);
            }
            StmtKind::While { body, .. } | StmtKind::Block(body) => holders(body, out),
            StmtKind::WhileLet { arm, .. } => holders(&arm.body, out),
            StmtKind::Match { arms, .. } => {
                for arm in arms {
                    holders(&arm.body, out);
                }
            }
            _ => {}
        }
    }
}

//! Backward local liveness for the checked, structurally stable AST. Keys are
//! node addresses, used only during the second checker pass; no pointer is
//! dereferenced. That pass updates annotations but does not move AST nodes.
use crate::syntax::*;
use std::collections::{BTreeMap, BTreeSet};

type Live = BTreeSet<usize>;
#[derive(Default)]
pub(crate) struct Liveness {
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
        result.block(body, Live::new());
        result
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
            ExprKind::Read { local, .. }
            | ExprKind::ReadPlace { local, .. }
            | ExprKind::ReadRef { local, .. }
            | ExprKind::BorrowPlace { local, .. } => {
                before.insert(*local);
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
                    before.extend(right_before);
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
                before.remove(local);
                before = self.expr(value, before);
            }
            StmtKind::Eval(value) => before = self.expr(value, before),
            StmtKind::Return(value) => before = self.expr(value, Live::new()),
            StmtKind::Store { local, value, .. } => {
                before.insert(*local);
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
                    None => then_before.union(&else_before).copied().collect(),
                };
                before = self.expr(condition, before);
            }
            StmtKind::While { condition, body } => {
                let truth = known_bool(condition);
                let exit = if truth == Some(true) {
                    Live::new()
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
                        next.extend(body_before);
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
                        next.remove(&local);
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
                before.remove(local);
            }
            StmtKind::Match { value, arms, .. } => {
                before.clear();
                for arm in arms {
                    let mut entry = self.block(&arm.body, after.clone());
                    if let Some(local) = arm.pattern.local() {
                        entry.remove(&local);
                    }
                    before.extend(entry);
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

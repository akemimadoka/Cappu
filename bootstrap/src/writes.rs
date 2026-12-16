//! Explicit write domains `writes(...)` (§4.2): resolution of the declared
//! upper bound and the definition-side coverage check.
//!
//! A domain entry is an exclusive reference parameter and a field path in
//! its referent; it covers that place and all its embedded subfields. The
//! check is conservative: every write through an exclusive parameter, every
//! exclusive borrow taken from one, and every use of the reference value
//! itself other than a read projection counts as a write of the place it
//! reaches. Calls map the callee's declared domain (or its default domain)
//! through the exclusive arguments, and an exclusive result borrowed from an
//! argument counts as a write of its source, since the caller may write
//! through it.

use crate::{
    ownership::{Destination, NamedPath, Step},
    syntax::*,
    visibility::{self, Access},
    Diagnostic,
};

/// One canonical domain entry: a parameter index and a field path.
pub(crate) type Entry = (usize, Vec<usize>);

fn invalid(span: Span, message: impl Into<String>) -> Diagnostic {
    Diagnostic::error("E2019", span, message)
}

/// Resolves a declared `writes(...)` clause to its canonical entries:
/// strictly increasing by `(param, path)`, with no entry covered by another.
pub(crate) fn resolve(function: &mut Function, module_lines: &[usize]) -> Result<(), Diagnostic> {
    let Some(clause) = &function.writes else {
        return Ok(());
    };
    let mut entries = Vec::new();
    for named in clause {
        entries.push(entry(function, named, module_lines)?);
    }
    entries.sort();
    let mut canonical: Vec<Entry> = Vec::new();
    for entry in entries {
        if !canonical.iter().any(|kept| covers(kept, &entry)) {
            canonical.push(entry);
        }
    }
    function.write_domain = Some(canonical);
    Ok(())
}

fn entry(
    function: &Function,
    named: &NamedPath,
    module_lines: &[usize],
) -> Result<Entry, Diagnostic> {
    let param = function
        .params
        .iter()
        .position(|p| p.name == named.root)
        .ok_or_else(|| invalid(named.span, "unknown write domain parameter"))?;
    let Ty::MutRef(inner) = &function.params[param].ty else {
        return Err(invalid(
            named.span,
            "a write domain must name an exclusive reference parameter",
        ));
    };
    let mut ty: &Ty = inner;
    let mut path = Vec::new();
    for segment in &named.segments {
        match ty {
            Ty::Record(record) => {
                let indices = record.projections.get(segment).ok_or_else(|| {
                    invalid(
                        named.span,
                        format!("unknown write domain field '{segment}'"),
                    )
                })?;
                visibility::projection(module_lines, ty, indices, Access::Read, named.span)?;
                path.extend(indices.iter().copied());
                ty = record.projected_type(indices);
            }
            Ty::Option(..) | Ty::Owned(_) => {
                return Err(Diagnostic::unsupported(
                    named.span,
                    "write domains through Option or heap payloads are not implemented",
                ))
            }
            _ => {
                return Err(invalid(
                    named.span,
                    "write domain path does not select a declared field",
                ))
            }
        }
    }
    Ok((param, path))
}

/// `kept` covers `entry`: same parameter, and its path is a prefix.
fn covers(kept: &Entry, entry: &Entry) -> bool {
    kept.0 == entry.0 && entry.1.starts_with(&kept.1)
}

/// Checks every function with a declared domain against its body.
pub(crate) fn check(program: &Program) -> Result<(), Diagnostic> {
    for function in &program.functions {
        let Some(domain) = &function.write_domain else {
            continue;
        };
        let mut walker = Walker {
            program,
            function,
            writes: Vec::new(),
        };
        if let Some(body) = &function.body {
            walker.block(body);
        }
        // A storage route that does not leave the leaf in place writes it.
        for leaf in &function.contract {
            if let Some(Destination::Storage { param, path }) = &leaf.output {
                let kept_in_place =
                    leaf.param == *param && leaf.path == *path && leaf.consumed.is_empty();
                if !kept_in_place {
                    walker.writes.push((*param, fields(path), function.span));
                }
            }
        }
        for (param, path, span) in walker.writes {
            if !domain
                .iter()
                .any(|kept| covers(kept, &(param, path.clone())))
            {
                return Err(invalid(
                    span,
                    format!(
                        "write through '{}' is outside the declared write domain",
                        function.params[param].name
                    ),
                ));
            }
        }
    }
    Ok(())
}

/// The field prefix of an ownership path; the domain covers a place
/// through its leading fields, so later steps add nothing.
fn fields(path: &[Step]) -> Vec<usize> {
    path.iter()
        .map_while(|step| match step {
            Step::Field(i) => Some(*i),
            _ => None,
        })
        .collect()
}

struct Walker<'a> {
    program: &'a Program,
    function: &'a Function,
    /// `(param, path, span)` of every possible write.
    writes: Vec<(usize, Vec<usize>, Span)>,
}

impl Walker<'_> {
    /// The parameter whose exclusive reference or slice lives in `local`.
    /// A domain cannot name an exclusive slice, so any write through one
    /// falls outside every declared domain.
    fn exclusive(&self, local: usize) -> Option<usize> {
        self.function
            .params
            .iter()
            .position(|p| p.local == local && matches!(p.ty, Ty::MutRef(_) | Ty::SliceMut(_)))
    }

    /// The place under an exclusive parameter that `expr` denotes or
    /// hands out: the parameter itself, a borrow through it, or a field
    /// projection of either.
    fn place(&self, expr: &Expr) -> Option<(usize, Vec<usize>)> {
        match &expr.kind {
            ExprKind::Read { local, .. } => Some((self.exclusive(*local)?, Vec::new())),
            ExprKind::BorrowPlace {
                local,
                path,
                indirect: true,
                ..
            } => Some((self.exclusive(*local)?, path.clone())),
            ExprKind::Field { value, path, .. } => {
                let (param, mut base) = self.place(value)?;
                base.extend(path);
                Some((param, base))
            }
            ExprKind::Deref(value) => self.place(value),
            _ => None,
        }
    }

    /// The exclusive place an argument or result expression hands out.
    fn handed(&self, expr: &Expr) -> Option<(usize, Vec<usize>)> {
        match &expr.kind {
            ExprKind::Read { .. }
            | ExprKind::BorrowPlace {
                mutable: true,
                indirect: true,
                ..
            } => self.place(expr),
            _ => None,
        }
    }

    /// Records a write of the place `expr` reaches, or walks it otherwise.
    fn written(&mut self, expr: &Expr) {
        match self.place(expr) {
            Some((param, path)) => self.write(param, path, expr.span),
            None => self.expr(expr),
        }
    }

    fn write(&mut self, param: usize, path: Vec<usize>, span: Span) {
        self.writes.push((param, path, span));
    }

    fn block(&mut self, block: &Block) {
        for stmt in block {
            self.stmt(stmt);
        }
    }

    fn stmt(&mut self, stmt: &Stmt) {
        match &stmt.kind {
            StmtKind::Let { value, .. } | StmtKind::Eval(value) => self.expr(value),
            StmtKind::AssignName { value, .. } | StmtKind::Assign { value, .. } => self.expr(value),
            StmtKind::AssignPlace { target, value } => {
                self.written(target);
                self.expr(value);
            }
            StmtKind::Store {
                local,
                path,
                indirect,
                value,
                ..
            } => {
                if *indirect {
                    if let Some(param) = self.exclusive(*local) {
                        self.write(param, path.clone(), stmt.span);
                    }
                }
                self.expr(value);
            }
            StmtKind::If {
                condition,
                then_body,
                else_body,
            } => {
                self.expr(condition);
                self.block(then_body);
                self.block(else_body);
            }
            StmtKind::While { condition, body } => {
                self.expr(condition);
                self.block(body);
            }
            StmtKind::WhileLet { value, arm } => {
                self.expr(value);
                self.block(&arm.body);
            }
            // Handing back an exclusive reference is not a write by this
            // function; the caller's writes through it are the caller's.
            StmtKind::Return(value) => {
                if self.handed(value).is_none() {
                    self.expr(value);
                }
            }
            StmtKind::Block(block) => self.block(block),
            StmtKind::Match { value, arms, .. } => {
                self.expr(value);
                for arm in arms {
                    self.block(&arm.body);
                }
            }
            StmtKind::Declare { target, .. } => {
                if let Some(target) = target {
                    self.expr(target);
                }
            }
        }
    }

    fn expr(&mut self, expr: &Expr) {
        match &expr.kind {
            ExprKind::Read { local, .. } => {
                if let Some(param) = self.exclusive(*local) {
                    self.write(param, Vec::new(), expr.span);
                }
            }
            ExprKind::BorrowPlace {
                mutable: true,
                local,
                path,
                indirect: true,
                ..
            } => {
                if let Some(param) = self.exclusive(*local) {
                    self.write(param, path.clone(), expr.span);
                }
            }
            // A read projection through the reference does not write.
            ExprKind::Field { value, .. } | ExprKind::Deref(value) => {
                if self.place(value).is_none() {
                    self.expr(value);
                }
            }
            ExprKind::Call { function, args, .. } => {
                let callee = &self.program.functions[*function];
                for (index, arg) in args.iter().enumerate() {
                    let Some((param, base)) = self.handed(arg) else {
                        self.expr(arg);
                        continue;
                    };
                    let formal = callee.params.get(index).map(|p| &p.ty);
                    if !matches!(formal, Some(Ty::MutRef(_))) {
                        self.write(param, base, arg.span);
                        continue;
                    }
                    match &callee.write_domain {
                        None => self.write(param, base.clone(), arg.span),
                        Some(domain) => {
                            for (_, path) in domain.iter().filter(|(p, _)| *p == index) {
                                self.write(param, [base.clone(), path.clone()].concat(), arg.span);
                            }
                        }
                    }
                    if let (
                        Ty::MutRef(_),
                        Some(crate::borrow::ReturnSource::Param {
                            param: source,
                            path,
                        }),
                    ) = (&callee.result, &callee.borrow_contract)
                    {
                        if *source == index {
                            self.write(param, [base.clone(), fields(path)].concat(), arg.span);
                        }
                    }
                    // An exclusive result leaf reborrows its source (D077).
                    for leaf in callee
                        .borrow_leaves
                        .iter()
                        .filter(|leaf| leaf.exclusive && leaf.param == index)
                    {
                        self.write(param, [base.clone(), fields(&leaf.path)].concat(), arg.span);
                    }
                }
            }
            _ => self.children(expr),
        }
    }

    fn children(&mut self, expr: &Expr) {
        match &expr.kind {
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
            | ExprKind::None => {}
            ExprKind::Vector { args, .. }
            | ExprKind::Alloc { args, .. }
            | ExprKind::CallName { args, .. }
            | ExprKind::Call { args, .. } => {
                for arg in args {
                    self.expr(arg);
                }
            }
            ExprKind::HeapInit { slot, value }
            | ExprKind::Replace {
                target: slot,
                value,
            } => {
                self.written(slot);
                self.expr(value);
            }
            ExprKind::Binary { left, right, .. } => {
                self.expr(left);
                self.expr(right);
            }
            ExprKind::HeapTake(value)
            | ExprKind::HeapBorrow {
                owner: value,
                mutable: true,
            }
            | ExprKind::BorrowMut(value) => self.written(value),
            ExprKind::HeapBorrow { owner: value, .. }
            | ExprKind::Borrow(value)
            | ExprKind::Deref(value)
            | ExprKind::Field { value, .. }
            | ExprKind::Unary { value, .. }
            | ExprKind::Some(value)
            | ExprKind::Hoisted { value, .. } => self.expr(value),
            ExprKind::Construct { fields, .. } | ExprKind::Record { fields, .. } => {
                for (_, value) in fields {
                    self.expr(value);
                }
            }
            ExprKind::MatchValue(value) => {
                self.stmt(&value.declare);
                self.stmt(&value.statement);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    const TYPES: &str = "type Q = { a: i32, b: i32 };\ntype P = { x: i32, y: Q };\n";

    fn run(source: &str) -> Result<(), String> {
        crate::compile(&format!("{TYPES}{source}\nfn main() {{}}"))
            .map(|_| ())
            .map_err(|d| format!("{} {}", d.code, d.message))
    }

    #[track_caller]
    fn rejects(source: &str, needle: &str) {
        let error = run(source).expect_err("expected a write domain error");
        assert!(error.contains(needle), "{error}");
    }

    #[test]
    fn covered_writes_are_accepted() {
        run("fn f(p: &mut P) writes(p.x) { p.x = 1; let v = p.y.a; }").unwrap();
        run("fn f(p: &mut P) writes(p.y) { p.y.a = 1; p.y.b = 2; }").unwrap();
        run("fn f(p: &mut P) writes(p) { *p = P { x: 0, y: Q { a: 0, b: 0 } }; }").unwrap();
        run("fn f(p: &mut P, q: &mut Q) writes() { let v = p.x + q.a; }").unwrap();
        run("fn f(p: &P) writes() { let v = p.x; }").unwrap();
        run("fn f(n: &mut i32) writes(n) { let old = replace(n, 3); }").unwrap();
    }

    #[test]
    fn callee_domains_map_through_arguments() {
        run("fn g(q: &mut Q) writes(q.a) { q.a = 1; }\n\
             fn f(p: &mut P) writes(p.y.a) { g(&mut p.y); }")
        .unwrap();
        rejects(
            "fn g(q: &mut Q) writes(q.a) { q.a = 1; }\n\
             fn f(p: &mut P) writes(p.y.b) { g(&mut p.y); }",
            "E2019",
        );
        // A callee with the default domain may write everything it reaches.
        rejects(
            "fn g(q: &mut Q) { q.a = 1; }\n\
             fn f(p: &mut P) writes(p.y.a) { g(&mut p.y); }",
            "E2019",
        );
        run("fn g(q: &mut Q) { q.a = 1; }\n\
             fn f(p: &mut P) writes(p.y) { g(&mut p.y); }")
        .unwrap();
        run("fn g(q: &mut P) writes() { }\n\
             fn f(p: &mut P) writes() { g(p); }")
        .unwrap();
    }

    #[test]
    fn returned_exclusive_borrows_count_at_the_caller() {
        let pick = "fn pick(p: &mut P) -> &mut i32 writes() ensures borrows { return <- p.x; } \
                    { return &mut p.x; }\n";
        run(&format!(
            "{pick}fn f(p: &mut P) writes(p.x) {{ let r = pick(p); *r = 1; }}"
        ))
        .unwrap();
        let error = run(&format!(
            "{pick}fn f(p: &mut P) writes(p.y) {{ let r = pick(p); }}"
        ))
        .unwrap_err();
        assert!(error.contains("E2019"), "{error}");
    }

    #[test]
    fn uncovered_writes_are_rejected() {
        rejects("fn f(p: &mut P) writes(p.x) { p.y.a = 1; }", "E2019");
        rejects(
            "fn f(p: &mut P) writes(p.y.a) { p.y = Q { a: 0, b: 0 }; }",
            "E2019",
        );
        rejects("fn f(p: &mut P) writes() { p.x = 1; }", "E2019");
        rejects("fn f(p: &mut P) writes(p.x) { let r = &mut p.y; }", "E2019");
        rejects(
            "fn f(n: &mut i32) writes() { let old = replace(n, 3); }",
            "E2019",
        );
        rejects(
            "fn f(s: &mut [i32], n: &mut i32) writes(n) { slice_swap(s, 0, 1); }",
            "E2019",
        );
    }

    #[test]
    fn domains_resolve_against_exclusive_parameters() {
        rejects("fn f(p: &P) writes(p.x) { }", "E2019");
        rejects("fn f(p: &mut P) writes(q) { }", "E2019");
        rejects("fn f(p: &mut P) writes(p.z) { }", "E2019");
        rejects("fn f(p: &mut P) writes(p.x.a) { }", "E2019");
        rejects("fn f(p: &mut P) writes(p.x) writes(p.x) { }", "E2019");
        rejects("fn f(p: &mut P) writes(bytes(p)) { }", "not implemented");
    }

    #[test]
    fn storage_destinations_must_be_covered() {
        let resources = "linear concept Live {}\nclass Ticket {}\n\
                         type Hold = { t: Ticket +Live, n: i32 };\n";
        let swap = "fn swap(h: &mut Hold, t: Ticket +Live) -> Ticket +Live\n\
                    ensures ownership { return <- h.t; h.t <- t; }";
        let body = "{ return replace(&mut h.t, t); }";
        run(&format!("{resources}{swap} writes(h.t) {body}")).unwrap();
        run(&format!("{resources}{swap} writes(h) {body}")).unwrap();
        let error = run(&format!("{resources}{swap} writes(h.n) {body}")).unwrap_err();
        assert!(error.contains("E2019"), "{error}");
    }

    #[test]
    fn domains_are_canonical() {
        let program = crate::compile(&format!(
            "{TYPES}fn f(p: &mut P, q: &mut Q) writes(q.b, p.y.a, p.y, q.b) {{ }}\nfn main() {{}}"
        ))
        .unwrap();
        let f = &program.program.functions[0];
        assert_eq!(
            f.write_domain.as_deref(),
            Some(&[(0, vec![1]), (1, vec![1])][..])
        );
    }
}

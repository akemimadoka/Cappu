//! Native destructor glue and initialization flags for owned storage.
use super::Emitter;
use crate::{
    destruction::{needs_cleanup, CLEANUP_DEPTH_LIMIT},
    scalar::IntTy,
    syntax::{Expr, Span, Ty},
    Diagnostic,
};
use std::{collections::BTreeMap, fmt::Write};

#[derive(Clone)]
struct CleanupRoot {
    path: Vec<usize>,
    ty: Ty,
    tags: Vec<TagGuard>,
}

#[derive(Clone)]
struct TagGuard {
    path: Vec<usize>,
    kind: IntTy,
    value: i128,
}

impl CleanupRoot {
    fn under(&mut self, path: &[usize]) {
        self.path.splice(0..0, path.iter().copied());
        for tag in &mut self.tags {
            tag.path.splice(0..0, path.iter().copied());
        }
    }

    fn tag_checks(&self, base: &str, mut checks: String) -> String {
        for tag in &self.tags {
            if !checks.is_empty() {
                checks.push_str(" && ");
            }
            let place = Emitter::field_place(base, &tag.path);
            let literal = super::integer_literal(tag.kind, tag.value);
            write!(checks, "{place} == {literal}").unwrap();
        }
        checks
    }
}

#[derive(Default)]
pub(super) struct Cleanup {
    // One flag for each maximal indivisible owner. Record fields are
    // independent unless a custom destructor requires the complete object.
    pub(super) slots: Vec<(usize, Span)>,
    roots: BTreeMap<usize, Option<Vec<CleanupRoot>>>,
    deferred: Vec<String>,
    declarations: String,
    helpers: Vec<(Ty, String)>,
    limit: Option<Span>,
}

impl Cleanup {
    fn roots(&mut self, ty: &Ty) -> Option<Vec<CleanupRoot>> {
        const MAX_ROOTS: usize = 1024;
        let result = match ty {
            Ty::Record(record) if record.is_union => {
                debug_assert!(!needs_cleanup(ty), "unchecked bare union cleanup");
                false
            }
            Ty::Record(record) if record.destructor.is_none() => {
                if let Some(roots) = self.roots.get(&record.id) {
                    return roots.clone();
                }
                let mut roots = Vec::new();
                let result = (|| {
                    for (index, field) in record.fields.iter().enumerate() {
                        if let Some(rule) = record
                            .invariant
                            .as_ref()
                            .filter(|rule| rule.payload == index)
                        {
                            let Ty::Record(payload) = &field.ty else {
                                unreachable!("tagged union")
                            };
                            let Ty::Int(kind) = record.fields[rule.tag].ty else {
                                unreachable!("tag integer")
                            };
                            for (value, member) in &rule.members {
                                let children = self.roots(&payload.fields[*member].ty)?;
                                if roots.len() + children.len() > MAX_ROOTS {
                                    return None;
                                }
                                for mut child in children {
                                    child.under(&[index, *member]);
                                    child.tags.insert(
                                        0,
                                        TagGuard {
                                            path: vec![rule.tag],
                                            kind,
                                            value: *value,
                                        },
                                    );
                                    roots.push(child);
                                }
                            }
                        } else {
                            let children = self.roots(&field.ty)?;
                            if roots.len() + children.len() > MAX_ROOTS {
                                return None;
                            }
                            for mut child in children {
                                child.under(&[index]);
                                roots.push(child);
                            }
                        }
                    }
                    Some(roots)
                })();
                self.roots.insert(record.id, result.clone());
                return result;
            }
            Ty::Vector(item, Some(_)) => needs_cleanup(item),
            Ty::Record(_) | Ty::HeapSlot(_) | Ty::Owned(_) | Ty::Vector(..) | Ty::Arena(_) => true,
            Ty::Option(inner, _) => needs_cleanup(inner),
            _ => false,
        };
        Some(if result {
            vec![CleanupRoot {
                path: Vec::new(),
                ty: ty.clone(),
                tags: Vec::new(),
            }]
        } else {
            Vec::new()
        })
    }
}

impl Emitter<'_> {
    fn cleanup_roots(&mut self, ty: &Ty, span: Span) -> Vec<CleanupRoot> {
        self.cleanup.roots(ty).unwrap_or_else(|| {
            self.cleanup.limit.get_or_insert(span);
            Vec::new()
        })
    }

    fn local_roots(&mut self, local: usize, span: Span) -> Vec<CleanupRoot> {
        let ty = self.checked.cleanup_locals[self.function][local]
            .as_ref()
            .unwrap();
        self.cleanup_roots(ty, span)
    }

    pub(super) fn initialize_cleanup(&mut self, local: usize, span: Span, declare: bool) {
        let roots = self.local_roots(local, span);
        if roots.is_empty() {
            return;
        }
        if declare {
            self.cleanup.slots.push((local, span));
        }
        let prefix = if declare { "int " } else { "" };
        for index in 0..roots.len() {
            self.line(format!("{prefix}cp_init_{local}_{index} = 1;"));
            if declare {
                self.line(format!("(void)cp_init_{local}_{index};"));
            }
        }
    }

    /// Storage declared before its first value, such as a match result.
    pub(super) fn declare_cleanup(&mut self, local: usize, span: Span) {
        let roots = self.local_roots(local, span);
        if roots.is_empty() {
            return;
        }
        self.cleanup.slots.push((local, span));
        for index in 0..roots.len() {
            self.line(format!("int cp_init_{local}_{index} = 0;"));
            self.line(format!("(void)cp_init_{local}_{index};"));
        }
    }

    pub(super) fn mark_moved(&mut self, local: usize, path: &[usize], span: Span) {
        for (index, root) in self.local_roots(local, span).iter().enumerate() {
            if root.path.starts_with(path) {
                self.line(format!("cp_init_{local}_{index} = 0;"));
            }
        }
    }

    /// Before a non-Copy field store, clean up the old value. Roots below the
    /// target are dropped only while their flag says they are initialized;
    /// a target inside a complete destructor object, or behind an exclusive
    /// reference, is always initialized and is dropped unconditionally.
    pub(super) fn drop_stored_field(
        &mut self,
        local: usize,
        path: &[usize],
        indirect: bool,
        ty: &Ty,
        span: Span,
    ) {
        let base = if indirect {
            format!("(*v{local})")
        } else {
            format!("v{local}")
        };
        let place = Self::field_place(&base, path);
        let location = format!("{}, {}", span.line, span.column);
        let roots = if indirect {
            Vec::new()
        } else {
            self.local_roots(local, span)
        };
        let covered = roots
            .iter()
            .any(|root| root.path.len() < path.len() && path.starts_with(&root.path));
        if indirect || covered {
            if needs_cleanup(ty) {
                let call = self.drop_call(ty, &place, &location);
                self.line(call);
            }
            return;
        }
        for (index, root) in roots.iter().enumerate().rev() {
            if root.path.starts_with(path) {
                let root_place = Self::field_place(&base, &root.path);
                let checks = root.tag_checks(&base, format!("cp_init_{local}_{index}"));
                let call = self.drop_call(&root.ty, &root_place, &location);
                self.line(format!("if ({checks}) {{ {call} }}"));
            }
        }
    }

    /// After a non-Copy field store, the roots below the target are
    /// initialized again.
    pub(super) fn mark_filled(&mut self, local: usize, path: &[usize], span: Span) {
        for (index, root) in self.local_roots(local, span).iter().enumerate() {
            if root.path.starts_with(path) {
                self.line(format!("cp_init_{local}_{index} = 1;"));
            }
        }
    }

    fn field_place(base: &str, path: &[usize]) -> String {
        let mut name = base.to_owned();
        for field in path {
            write!(name, ".f{field}").unwrap();
        }
        name
    }

    fn drop_call(&mut self, ty: &Ty, place: &str, location: &str) -> String {
        let name = self.drop_helper(ty);
        let operand = if ty.has_storage() {
            format!(", &({place})")
        } else {
            String::new()
        };
        format!("cp_drop_{name}(ctx, {location}{operand});")
    }

    fn drop_helper(&mut self, ty: &Ty) -> usize {
        // Brands are static; every region owner shares one cleanup helper.
        let ty = match ty {
            Ty::Arena(_) => Ty::Arena(crate::syntax::Brand::Param(String::new())),
            Ty::Vector(item, Some(_)) => Ty::Vector(
                Box::new(item.widened()),
                Some(crate::syntax::Brand::Param(String::new())),
            ),
            _ => ty.widened(),
        };
        if let Some(id) = self
            .cleanup
            .helpers
            .iter()
            .position(|(known, _)| *known == ty)
        {
            return id;
        }
        let id = self.cleanup.helpers.len();
        self.cleanup.helpers.push((ty.clone(), String::new()));
        let mut body = String::new();
        match &ty {
            Ty::Record(record) => {
                debug_assert!(!record.is_union, "unchecked bare union cleanup");
                if let Some(drop) = &record.destructor {
                    if let Some(function) = self.checked.destructors.get(&record.id) {
                        let receiver = if ty.has_storage() {
                            "value"
                        } else {
                            "(void *)ctx"
                        };
                        writeln!(body, "if (ctx->cleanup_depth == {CLEANUP_DEPTH_LIMIT}) cp_fail(ctx, line, column, \"E4005\", \"destructor depth limit exceeded\");").unwrap();
                        writeln!(body, "++ctx->cleanup_depth;\ncp_fn_{function}(ctx, line, column, {receiver});\n--ctx->cleanup_depth;").unwrap();
                    } else {
                        debug_assert!(!drop.enabled, "missing specialized destructor");
                        body.push_str("cp_fail(ctx, line, column, \"E4003\", \"cleanup has no enabled destructor instance\");\n");
                        if ty.has_storage() {
                            body.push_str("(void)value;\n");
                        }
                        self.cleanup.helpers[id].1 = body;
                        return id;
                    }
                }
                for (index, field) in record.fields.iter().enumerate().rev() {
                    if let Some(rule) = record
                        .invariant
                        .as_ref()
                        .filter(|rule| rule.payload == index)
                    {
                        let Ty::Record(payload) = &field.ty else {
                            unreachable!("tagged union")
                        };
                        let Ty::Int(kind) = record.fields[rule.tag].ty else {
                            unreachable!("tag integer")
                        };
                        for (tag, member) in &rule.members {
                            let member_ty = &payload.fields[*member].ty;
                            if needs_cleanup(member_ty) {
                                let literal = super::integer_literal(kind, *tag);
                                let place = format!("value->f{index}.f{member}");
                                let call = self.drop_call(member_ty, &place, "line, column");
                                writeln!(
                                    body,
                                    "if (value->f{} == {literal}) {{ {call} }}",
                                    rule.tag
                                )
                                .unwrap();
                            }
                        }
                    } else if needs_cleanup(&field.ty) {
                        let place = format!("value->f{index}");
                        writeln!(
                            body,
                            "{}",
                            self.drop_call(&field.ty, &place, "line, column")
                        )
                        .unwrap();
                    }
                }
            }
            Ty::Option(inner, _) => {
                let call = self.drop_call(inner, "value->payload.some", "line, column");
                writeln!(body, "if (value->tag == 1) {{ {call} }}").unwrap();
            }
            Ty::Vector(item, _) => {
                if needs_cleanup(item) {
                    let place = if item.has_storage() {
                        format!("(({} *)value->data)[i]", self.types.name(item))
                    } else {
                        String::new()
                    };
                    let drop = self.drop_call(item, &place, "line, column");
                    writeln!(body, "for (size_t i = value->len; i-- != 0;) {{ {drop} }}").unwrap();
                }
                // A region-backed vector's storage belongs to its arena
                // (dealloc is a no-op); only Global storage is released here.
                if !matches!(ty, Ty::Vector(_, Some(_))) {
                    body.push_str(
                        "if (value->data) cp_heap_release(ctx, value->data, line, column);\n",
                    );
                }
            }
            Ty::Owned(item) => {
                if needs_cleanup(item) {
                    let place = if item.has_storage() {
                        self.heap_payload(item, "*value")
                    } else {
                        String::new()
                    };
                    writeln!(body, "{}", self.drop_call(item, &place, "line, column")).unwrap();
                }
                body.push_str("cp_heap_release(ctx, *value, line, column);\n");
            }
            Ty::HeapSlot(_) => body.push_str("cp_heap_release(ctx, *value, line, column);\n"),
            // Destroying a region frees its whole chunk list (D056 unit 2a).
            Ty::Arena(_) => body.push_str("cp_arena_release(ctx, value, line, column);\n"),
            _ => unreachable!("type requiring cleanup"),
        }
        self.cleanup.helpers[id].1 = body;
        id
    }

    pub(super) fn cleanup_local(&mut self, local: usize, span: Span, location: &str) {
        for (index, root) in self.local_roots(local, span).iter().enumerate().rev() {
            let base = format!("v{local}");
            let place = Self::field_place(&base, &root.path);
            let checks = root.tag_checks(&base, format!("cp_init_{local}_{index}"));
            let call = self.drop_call(&root.ty, &place, location);
            self.line(format!("if ({checks}) {{ {call} }}"));
        }
    }

    pub(super) fn cleanup_scope(&mut self, base: usize, returning: bool) {
        for index in (base..self.cleanup.slots.len()).rev() {
            let (local, span) = self.cleanup.slots[index];
            let location = if returning {
                "line, column".to_owned()
            } else {
                format!("{}, {}", span.line, span.column)
            };
            self.cleanup_local(local, span, &location);
        }
    }

    pub(super) fn drop_expression(&mut self, ty: &Ty, place: Option<&str>, span: Span) {
        if needs_cleanup(ty) {
            let location = format!("{}, {}", span.line, span.column);
            let call = self.drop_call(ty, place.unwrap_or(""), &location);
            self.line(call);
        }
    }

    pub(super) fn drop_match_remainder(
        &mut self,
        owner: &Ty,
        base: &str,
        moved: &[usize],
        span: Span,
    ) {
        let roots = self.cleanup_roots(owner, span);
        let location = format!("{}, {}", span.line, span.column);
        for root in roots
            .iter()
            .rev()
            .filter(|root| !root.path.starts_with(moved))
        {
            let statement = self.drop_root(root, base, &location);
            self.line(statement);
        }
    }

    fn drop_root(&mut self, root: &CleanupRoot, base: &str, location: &str) -> String {
        let place = Self::field_place(base, &root.path);
        let call = self.drop_call(&root.ty, &place, location);
        let checks = root.tag_checks(base, String::new());
        if checks.is_empty() {
            call
        } else {
            format!("if ({checks}) {{ {call} }}")
        }
    }

    pub(super) fn defer_projection(
        &mut self,
        owner: &Ty,
        base: Option<&str>,
        moved: Option<&[usize]>,
        span: Span,
    ) {
        let roots: Vec<_> = self
            .cleanup_roots(owner, span)
            .into_iter()
            .filter(|root| moved.is_none_or(|path| !root.path.starts_with(path)))
            .collect();
        if roots.is_empty() {
            return;
        }
        // Hoist the owning temporary and a reached flag outside short-circuit
        // blocks so cleanup can run after the complete expression.
        let id = self.temporary;
        self.temporary += 1;
        let value = format!("cp_cleanup_value{id}");
        let reached = format!("cp_cleanup_reached{id}");
        writeln!(self.cleanup.declarations, "int {reached} = 0;").unwrap();
        if let Some(base) = base {
            let ty = self.types.name(owner);
            writeln!(self.cleanup.declarations, "{ty} {value} = {{0}};").unwrap();
            self.line(format!("{value} = {base};"));
        }
        self.line(format!("{reached} = 1;"));
        let mut cleanup = format!("if ({reached}) {{");
        let location = format!("{}, {}", span.line, span.column);
        for root in roots.iter().rev() {
            cleanup.push_str(&self.drop_root(root, &value, &location));
        }
        cleanup.push('}');
        self.cleanup.deferred.push(cleanup);
    }

    pub(super) fn full_expression(&mut self, expr: &Expr) -> (Option<String>, Vec<String>) {
        let start = self.out.len();
        let result = self.expression(expr);
        if !self.cleanup.declarations.is_empty() {
            self.out
                .insert_str(start, &std::mem::take(&mut self.cleanup.declarations));
        }
        (result, std::mem::take(&mut self.cleanup.deferred))
    }

    pub(super) fn finish_expression(&mut self, cleanup: &[String]) {
        for step in cleanup.iter().rev() {
            self.line(step);
        }
    }

    pub(super) fn emit_cleanup_helpers(&mut self, position: usize) -> Result<(), Diagnostic> {
        if let Some(span) = self.cleanup.limit {
            return Err(Diagnostic::unsupported(
                span,
                "native cleanup exceeds 1024 independently moved members",
            ));
        }
        let mut prototypes = String::new();
        let mut helpers = String::new();
        for (id, (ty, body)) in self.cleanup.helpers.iter().enumerate() {
            let parameter = if ty.has_storage() {
                format!(", {} *value", self.types.name(ty))
            } else {
                String::new()
            };
            let header = format!(
                "void cp_drop_{id}(cp_context *ctx, size_t line, size_t column{parameter})"
            );
            writeln!(prototypes, "{header};").unwrap();
            writeln!(helpers, "{header} {{\n{body}}}").unwrap();
        }
        self.out.insert_str(position, &prototypes);
        self.line(helpers);
        Ok(())
    }
}

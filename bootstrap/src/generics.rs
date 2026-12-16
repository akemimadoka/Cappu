//! Opaque definition-time witnesses and finite, complete-type specialization.
//! A witness has no source-visible fields or constructors. Its private leaf
//! represents the entire unknown owning value, never a real runtime ticket.
use crate::{
    layout::Layout,
    ownership::{Destination, Leaf, Step},
    syntax::*,
    Diagnostic,
};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Arc,
};

type Substitution = BTreeMap<usize, Ty>;

pub fn contains_parameter(ty: &Ty) -> bool {
    fn go(ty: &Ty, seen: &mut BTreeSet<usize>) -> bool {
        match ty {
            Ty::Record(r) => {
                r.parameter.is_some()
                    || (seen.insert(r.id)
                        && (r.fields.iter().any(|f| go(&f.ty, seen))
                            || r.nominal
                                .as_ref()
                                .is_some_and(|n| n.args.iter().any(|a| go(a, seen)))))
            }
            Ty::Option(t, _)
            | Ty::SharedRef(t)
            | Ty::MutRef(t)
            | Ty::HeapSlot(t)
            | Ty::Owned(t)
            | Ty::Vector(t, _)
            | Ty::Slice(t)
            | Ty::SliceMut(t) => go(t, seen),
            _ => false,
        }
    }
    go(ty, &mut BTreeSet::new())
}

pub fn validate_parameters(parameters: &[GenericParam]) -> Result<(), Diagnostic> {
    for p in parameters {
        if [
            "bool", "void", "i32", "u8", "u32", "usize", "Copy", "Option", "HeapSlot",
        ]
        .contains(&p.name.as_str())
        {
            return Err(Diagnostic::error(
                "E1001",
                p.span,
                "type parameter cannot shadow a built-in type or bound",
            ));
        }
    }
    Ok(())
}

pub fn parameter(p: &GenericParam) -> Arc<RecordTy> {
    let linear = p.bound == Bound::Any;
    Arc::new(RecordTy {
        is_union: false,
        invariant: None,
        destructor: None,
        nominal: None,
        parameter: Some(p.clone()),
        id: usize::MAX - p.id,
        name: p.name.clone(),
        fields: if linear {
            vec![Field {
                visibility: FieldVisibility::Public,
                name: "$whole".into(),
                ty: Ty::Resource(format!("$type:{}", p.id), BTreeSet::from(["$whole".into()])),
                embedded: false,
                span: p.span,
            }]
        } else {
            Vec::new()
        },
        projections: BTreeMap::new(),
        copyable: p.bound == Bound::Copy,
        droppable: !linear,
        has_linear: linear,
        has_reference: false,
        depth: 1,
        // Only the existence of storage is used by the symbolic borrow checker.
        // This is not an assumed size/alignment, and never reaches codegen.
        layout: Layout::scalar(1, 1),
    })
}

fn unify(
    pattern: &Ty,
    actual: &Ty,
    map: &mut Substitution,
    span: Span,
    weak: bool,
    seen: &mut BTreeSet<(usize, usize)>,
) -> Result<(), Diagnostic> {
    match (pattern, actual) {
        (Ty::Record(r), _) if r.parameter.is_some() => {
            let id = r.parameter.as_ref().unwrap().id;
            if let Some(previous) = map.get(&id) {
                if !weak && !previous.same_shape(actual) {
                    return Err(Diagnostic::error(
                        "E2012",
                        span,
                        "type argument must preserve one complete type, including all capabilities",
                    ));
                }
            } else {
                map.insert(id, actual.widened());
            }
        }
        (Ty::Record(p), Ty::Record(a))
            if p.nominal.is_some() && a.nominal.is_some() && seen.insert((p.id, a.id)) =>
        {
            let p = p.nominal.as_ref().unwrap();
            let a = a.nominal.as_ref().unwrap();
            if p.name == a.name && p.args.len() == a.args.len() {
                for (p, a) in p.args.iter().zip(&a.args) {
                    unify(p, a, map, span, weak, seen)?;
                }
            }
        }
        (Ty::Record(p), Ty::Record(a))
            if p.nominal.is_none()
                && a.nominal.is_none()
                && p.is_union == a.is_union
                && p.fields.len() == a.fields.len()
                && seen.insert((p.id, a.id)) =>
        {
            for (pf, af) in p.fields.iter().zip(&a.fields) {
                if pf.name == af.name && pf.embedded == af.embedded {
                    unify(&pf.ty, &af.ty, map, span, weak, seen)?;
                }
            }
        }
        (Ty::Option(p, _), Ty::Option(a, _))
        | (Ty::HeapSlot(p), Ty::HeapSlot(a))
        | (Ty::Owned(p), Ty::Owned(a))
        | (Ty::Vector(p, _), Ty::Vector(a, _))
        | (Ty::Slice(p), Ty::Slice(a) | Ty::SliceMut(a))
        | (Ty::SliceMut(p), Ty::SliceMut(a))
        | (Ty::SharedRef(p), Ty::SharedRef(a) | Ty::MutRef(a))
        | (Ty::MutRef(p), Ty::MutRef(a)) => unify(p, a, map, span, weak, seen)?,
        _ => {}
    }
    Ok(())
}

pub fn infer(
    function: &Function,
    explicit: &[Ty],
    hints: &[Option<Ty>],
    defaults: &[Option<Ty>],
    expected: Option<&Ty>,
    span: Span,
) -> Result<Vec<Ty>, Diagnostic> {
    if function.generics.is_empty() {
        if explicit.is_empty() {
            return Ok(Vec::new());
        }
        return Err(Diagnostic::error(
            "E2012",
            span,
            "non-generic function does not accept type arguments",
        ));
    }
    if !explicit.is_empty() && explicit.len() != function.generics.len() {
        return Err(Diagnostic::error(
            "E2012",
            span,
            "wrong number of explicit type arguments",
        ));
    }
    let mut map: Substitution = function
        .generics
        .iter()
        .zip(explicit)
        .map(|(p, t)| (p.id, t.widened()))
        .collect();
    for (p, hint) in function.params.iter().zip(hints) {
        if let Some(actual) = hint {
            unify(&p.ty, actual, &mut map, span, false, &mut BTreeSet::new())?;
        }
    }
    if let Some(expected) = expected {
        unify(
            &function.result,
            expected,
            &mut map,
            span,
            false,
            &mut BTreeSet::new(),
        )?;
    }
    for (p, hint) in function.params.iter().zip(defaults) {
        if let Some(actual) = hint {
            unify(&p.ty, actual, &mut map, span, true, &mut BTreeSet::new())?;
        }
    }
    function
        .generics
        .iter()
        .map(|p| {
            let ty = map.get(&p.id).ok_or_else(|| {
                Diagnostic::error(
                    "E2012",
                    span,
                    format!(
                        "cannot infer '{}'; provide explicit ::<...> type arguments",
                        p.name
                    ),
                )
            })?;
            if ty.contains_reference() {
                return Err(Diagnostic::unsupported(
                    span,
                    "reference-bearing type arguments require later lifetime-polymorphic summaries",
                ));
            }
            if crate::records::depth(ty) > 128 {
                return Err(Diagnostic::unsupported(
                    span,
                    "specialized type depth limit exceeded",
                ));
            }
            if (p.bound == Bound::Copy && !ty.copyable())
                || (p.bound == Bound::Drop && !ty.droppable())
            {
                return Err(Diagnostic::error(
                    "E2013",
                    span,
                    format!(
                        "complete type {ty} does not satisfy the bound on '{}'",
                        p.name
                    ),
                ));
            }
            Ok(ty.clone())
        })
        .collect()
}

fn map_for(function: &Function, args: &[Ty]) -> Substitution {
    function
        .generics
        .iter()
        .zip(args)
        .map(|(p, t)| (p.id, t.clone()))
        .collect()
}

fn route(path: &[Step], suffix: &[Step]) -> Vec<Step> {
    assert_eq!(path.last(), Some(&Step::Field(0)), "opaque witness path");
    let mut result = path[..path.len() - 1].to_vec();
    result.extend_from_slice(suffix);
    result
}

pub fn signature(
    function: &Function,
    args: &[Ty],
    span: Span,
    context: &crate::records::SharedContext,
) -> Result<Function, Diagnostic> {
    if function.generics.is_empty() {
        return Ok(function.clone());
    }
    let map = map_for(function, args);
    // Callers only need a header. Clone a body once, when materializing an
    // actual instance, rather than on every inference/checking traversal.
    let mut result = Function {
        trusted: function.trusted,
        public: function.public,
        destructor: function.destructor.clone(),
        generics: Vec::new(),
        brands: function.brands.clone(),
        name: function.name.clone(),
        params: function.params.clone(),
        ownership: function.ownership.clone(),
        contract: Vec::new(),
        storage_params: function.storage_params.clone(),
        borrow_return: function.borrow_return.clone(),
        writes: function.writes.clone(),
        write_domain: function.write_domain.clone(),
        borrow_contract: function.borrow_contract.clone(),
        borrow_leaf_returns: function.borrow_leaf_returns.clone(),
        borrow_leaves: function.borrow_leaves.clone(),
        return_case: function.return_case.clone(),
        result: function.result.clone(),
        body: None,
        locals: function.locals.clone(),
        span: function.span,
    };
    for p in &mut result.params {
        p.ty = crate::records::substitute(&p.ty, &map, context, span)?;
    }
    result.result = crate::records::substitute(&result.result, &map, context, span)?;
    if crate::records::depth(&result.result) > 128
        || result
            .params
            .iter()
            .any(|p| crate::records::depth(&p.ty) > 128)
    {
        return Err(Diagnostic::unsupported(
            span,
            "specialized type depth limit exceeded",
        ));
    }
    result.contract.clear();
    for leaf in &function.contract {
        let id = if let Ty::Resource(name, _) = &leaf.ty {
            name.strip_prefix("$type:")
                .and_then(|n| n.parse::<usize>().ok())
        } else {
            None
        };
        if let Some(id) = id {
            let mut leaves = Vec::new();
            crate::ownership::leaves(&map[&id], &mut Vec::new(), &mut leaves, span)?;
            for (suffix, ty) in leaves {
                let output = leaf.output.as_ref().map(|out| match out {
                    Destination::Return(p) => Destination::Return(route(p, &suffix)),
                    Destination::ReturnCases(paths) => Destination::ReturnCases(
                        paths.iter().map(|path| route(path, &suffix)).collect(),
                    ),
                    Destination::Storage { param, path } => Destination::Storage {
                        param: *param,
                        path: route(path, &suffix),
                    },
                });
                let path = route(&leaf.path, &suffix);
                let leaf = Leaf {
                    param: leaf.param,
                    borrowed: leaf.borrowed,
                    path,
                    ty,
                    consumed: BTreeSet::new(),
                    output,
                };
                leaf.validate_case_scope(span)?;
                result.contract.push(leaf);
            }
        } else {
            result.contract.push(leaf.clone());
        }
        if result.contract.len() > 256 {
            return Err(Diagnostic::unsupported(
                span,
                "specialized ownership summary exceeds 256 input leaves",
            ));
        }
    }
    Ok(result)
}

fn expr_types(
    expr: &mut Expr,
    map: &Substitution,
    context: &crate::records::SharedContext,
) -> Result<(), Diagnostic> {
    if let Some(ty) = &mut expr.checked_ty {
        *ty = crate::records::substitute(ty, map, context, Span::default())?;
    }
    match &mut expr.kind {
        ExprKind::HeapReserve(item) => {
            *item = crate::records::substitute(item, map, context, expr.span)?;
        }
        ExprKind::Vector { element, args, .. } => {
            if let Some(item) = element {
                **item = crate::records::substitute(item, map, context, expr.span)?;
            }
            for argument in args {
                expr_types(argument, map, context)?;
            }
        }
        ExprKind::Alloc { args, .. } => {
            for argument in args {
                expr_types(argument, map, context)?;
            }
        }
        ExprKind::Call { types, args, .. } => {
            for ty in types {
                *ty = crate::records::substitute(ty, map, context, Span::default())?;
            }
            for a in args {
                expr_types(a, map, context)?;
            }
        }
        ExprKind::Replace { target, value }
        | ExprKind::HeapInit {
            slot: target,
            value,
        }
        | ExprKind::Binary {
            left: target,
            right: value,
            ..
        } => {
            expr_types(target, map, context)?;
            expr_types(value, map, context)?;
        }
        ExprKind::Some(e)
        | ExprKind::HeapTake(e)
        | ExprKind::HeapBorrow { owner: e, .. }
        | ExprKind::Borrow(e)
        | ExprKind::BorrowMut(e)
        | ExprKind::Deref(e)
        | ExprKind::Unary { value: e, .. }
        | ExprKind::Field { value: e, .. } => expr_types(e, map, context)?,
        ExprKind::Record { record, fields } => {
            let Ty::Record(concrete) =
                crate::records::substitute(&Ty::Record(record.clone()), map, context, expr.span)?
            else {
                unreachable!()
            };
            *record = concrete;
            for (_, e) in fields {
                expr_types(e, map, context)?;
            }
        }
        ExprKind::Construct { fields, .. } => {
            for (_, e) in fields {
                expr_types(e, map, context)?;
            }
        }
        _ => {}
    }
    Ok(())
}

fn block_types(
    block: &mut Block,
    map: &Substitution,
    context: &crate::records::SharedContext,
) -> Result<(), Diagnostic> {
    for s in block {
        match &mut s.kind {
            StmtKind::Let {
                annotation, value, ..
            } => {
                if let Some(ty) = annotation {
                    *ty = crate::records::substitute(ty, map, context, Span::default())?;
                }
                expr_types(value, map, context)?;
            }
            StmtKind::Return(e)
            | StmtKind::Eval(e)
            | StmtKind::Assign { value: e, .. }
            | StmtKind::Store { value: e, .. }
            | StmtKind::AssignName { value: e, .. } => expr_types(e, map, context)?,
            StmtKind::AssignPlace { target, value } => {
                expr_types(target, map, context)?;
                expr_types(value, map, context)?;
            }
            StmtKind::If {
                condition,
                then_body,
                else_body,
            } => {
                expr_types(condition, map, context)?;
                block_types(then_body, map, context)?;
                block_types(else_body, map, context)?;
            }
            StmtKind::While { condition, body } => {
                expr_types(condition, map, context)?;
                block_types(body, map, context)?;
            }
            StmtKind::WhileLet { value, arm } => {
                expr_types(value, map, context)?;
                block_types(&mut arm.body, map, context)?;
            }
            StmtKind::Block(b) => block_types(b, map, context)?,
            StmtKind::Declare {
                annotation,
                target,
                ty,
                ..
            } => {
                for ty in [annotation, ty].into_iter().flatten() {
                    *ty = crate::records::substitute(ty, map, context, Span::default())?;
                }
                if let Some(target) = target {
                    expr_types(target, map, context)?;
                }
            }
            StmtKind::Match { value, arms, .. } => {
                expr_types(value, map, context)?;
                for arm in arms {
                    block_types(&mut arm.body, map, context)?;
                }
            }
        }
    }
    Ok(())
}

struct Instances<'a> {
    templates: &'a [Function],
    context: crate::records::SharedContext,
    functions: Vec<Function>,
    ordinary: BTreeMap<usize, usize>,
    cache: Vec<(usize, Vec<Ty>, usize)>,
    visited_cleanup: BTreeSet<usize>,
    destructors: BTreeMap<usize, usize>,
}
impl Instances<'_> {
    fn function(&mut self, original: usize, types: &[Ty], span: Span) -> Result<usize, Diagnostic> {
        if let Some(id) = self.ordinary.get(&original) {
            return Ok(*id);
        }
        if let Some((_, _, id)) = self.cache.iter().find(|(f, args, _)| {
            *f == original
                && args.len() == types.len()
                && args.iter().zip(types).all(|(a, b)| a.same_shape(b))
        }) {
            return Ok(*id);
        }
        if self.cache.len() >= 1024 {
            return Err(Diagnostic::unsupported(
                span,
                "program exceeds 1024 generic function instances",
            ));
        }
        let template = &self.templates[original];
        let mut instance = signature(template, types, span, &self.context)?;
        instance.body = template.body.clone();
        let id = self.functions.len();
        instance.name = format!("{}$instance{id}", template.name);
        if let Some(body) = &mut instance.body {
            block_types(body, &map_for(template, types), &self.context)?;
        }
        self.cache.push((original, types.to_vec(), id));
        self.functions.push(instance);
        Ok(id)
    }
    fn cleanup_type(&mut self, ty: &Ty, span: Span) -> Result<(), Diagnostic> {
        match ty {
            Ty::Record(record) if self.visited_cleanup.insert(record.id) => {
                if let Some(drop) = record.destructor.as_ref().filter(|drop| drop.enabled) {
                    let id = self.function(drop.function, &drop.types, span)?;
                    self.destructors.insert(record.id, id);
                }
                for field in &record.fields {
                    self.cleanup_type(&field.ty, span)?;
                }
            }
            Ty::Option(inner, _) | Ty::Owned(inner) | Ty::Vector(inner, _) => {
                self.cleanup_type(inner, span)?
            }
            _ => {}
        }
        Ok(())
    }
    fn expr(&mut self, expr: &mut Expr) -> Result<(), Diagnostic> {
        if let Some(ty) = &expr.checked_ty {
            self.cleanup_type(ty, expr.span)?;
        }
        match &mut expr.kind {
            ExprKind::Vector { args, .. } | ExprKind::Alloc { args, .. } => {
                for argument in args {
                    self.expr(argument)?;
                }
            }
            ExprKind::Call {
                function,
                types,
                args,
            } => {
                for a in args {
                    self.expr(a)?;
                }
                *function = self.function(*function, types, expr.span)?;
                types.clear();
            }
            ExprKind::Replace { target, value }
            | ExprKind::HeapInit {
                slot: target,
                value,
            }
            | ExprKind::Binary {
                left: target,
                right: value,
                ..
            } => {
                self.expr(target)?;
                self.expr(value)?;
            }
            ExprKind::Some(e)
            | ExprKind::HeapTake(e)
            | ExprKind::HeapBorrow { owner: e, .. }
            | ExprKind::Borrow(e)
            | ExprKind::BorrowMut(e)
            | ExprKind::Deref(e)
            | ExprKind::Unary { value: e, .. }
            | ExprKind::Field { value: e, .. } => self.expr(e)?,
            ExprKind::Record { fields, .. } | ExprKind::Construct { fields, .. } => {
                for (_, e) in fields {
                    self.expr(e)?;
                }
            }
            _ => {}
        }
        Ok(())
    }
    fn block(&mut self, block: &mut Block) -> Result<(), Diagnostic> {
        for s in block {
            match &mut s.kind {
                StmtKind::Let { value, .. }
                | StmtKind::Return(value)
                | StmtKind::Eval(value)
                | StmtKind::Assign { value, .. }
                | StmtKind::Store { value, .. }
                | StmtKind::AssignName { value, .. } => self.expr(value)?,
                StmtKind::AssignPlace { target, value } => {
                    self.expr(target)?;
                    self.expr(value)?;
                }
                StmtKind::If {
                    condition,
                    then_body,
                    else_body,
                } => {
                    self.expr(condition)?;
                    self.block(then_body)?;
                    self.block(else_body)?;
                }
                StmtKind::While { condition, body } => {
                    self.expr(condition)?;
                    self.block(body)?;
                }
                StmtKind::WhileLet { value, arm } => {
                    self.expr(value)?;
                    self.block(&mut arm.body)?;
                }
                StmtKind::Block(b) => self.block(b)?,
                StmtKind::Declare { target, .. } => {
                    if let Some(target) = target {
                        self.expr(target)?;
                    }
                }
                StmtKind::Match { value, arms, .. } => {
                    self.expr(value)?;
                    for a in arms {
                        self.block(&mut a.body)?;
                    }
                }
            }
        }
        Ok(())
    }
}

pub fn monomorphize(program: &mut Program) -> Result<BTreeMap<usize, usize>, Diagnostic> {
    let templates = program.functions.clone();
    let mut instances = Instances {
        templates: &templates,
        context: program.records.clone(),
        functions: Vec::new(),
        ordinary: BTreeMap::new(),
        cache: Vec::new(),
        visited_cleanup: BTreeSet::new(),
        destructors: BTreeMap::new(),
    };
    for (id, f) in templates
        .iter()
        .enumerate()
        .filter(|(_, f)| f.generics.is_empty())
    {
        instances.ordinary.insert(id, instances.functions.len());
        instances.functions.push(f.clone());
    }
    let mut at = 0;
    while at < instances.functions.len() {
        let header = &instances.functions[at];
        let owned: Vec<_> = header
            .params
            .iter()
            .map(|p| (p.ty.clone(), p.span))
            .collect();
        for (ty, span) in owned {
            instances.cleanup_type(&ty, span)?;
        }
        let mut body = instances.functions[at].body.take();
        if let Some(b) = &mut body {
            instances.block(b)?;
        }
        instances.functions[at].body = body;
        at += 1;
    }
    program.functions = instances.functions;
    Ok(instances.destructors)
}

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
    match ty {
        Ty::Record(r) => r.parameter.is_some(),
        Ty::Option(t, _) | Ty::SharedRef(t) | Ty::MutRef(t) => contains_parameter(t),
        _ => false,
    }
}

pub fn parameter(p: &GenericParam) -> Arc<RecordTy> {
    let linear = p.bound == Bound::Any;
    Arc::new(RecordTy {
        parameter: Some(p.clone()),
        id: usize::MAX - p.id,
        name: p.name.clone(),
        fields: if linear {
            vec![Field {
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
        depth: 1,
        // Only the existence of storage is used by the symbolic borrow checker.
        // This is not an assumed size/alignment, and never reaches codegen.
        layout: Layout::scalar(1, 1),
    })
}

fn substitute(ty: &Ty, map: &Substitution) -> Ty {
    match ty {
        Ty::Record(r) if r.parameter.is_some() => map[&r.parameter.as_ref().unwrap().id].clone(),
        Ty::Option(t, cases) => Ty::Option(Box::new(substitute(t, map)), *cases),
        Ty::SharedRef(t) => Ty::SharedRef(Box::new(substitute(t, map))),
        Ty::MutRef(t) => Ty::MutRef(Box::new(substitute(t, map))),
        _ => ty.clone(),
    }
}

fn unify(
    pattern: &Ty,
    actual: &Ty,
    map: &mut Substitution,
    span: Span,
    weak: bool,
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
        (Ty::Option(p, _), Ty::Option(a, _))
        | (Ty::SharedRef(p), Ty::SharedRef(a) | Ty::MutRef(a))
        | (Ty::MutRef(p), Ty::MutRef(a)) => unify(p, a, map, span, weak)?,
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
            unify(&p.ty, actual, &mut map, span, false)?;
        }
    }
    if let Some(expected) = expected {
        unify(&function.result, expected, &mut map, span, false)?;
    }
    for (p, hint) in function.params.iter().zip(defaults) {
        if let Some(actual) = hint {
            unify(&p.ty, actual, &mut map, span, true)?;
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

pub fn signature(function: &Function, args: &[Ty], span: Span) -> Result<Function, Diagnostic> {
    if function.generics.is_empty() {
        return Ok(function.clone());
    }
    let map = map_for(function, args);
    // Callers only need a header. Clone a body once, when materializing an
    // actual instance, rather than on every inference/checking traversal.
    let mut result = Function {
        generics: Vec::new(),
        name: function.name.clone(),
        params: function.params.clone(),
        ownership: function.ownership.clone(),
        contract: Vec::new(),
        storage_params: function.storage_params.clone(),
        borrow_return: function.borrow_return.clone(),
        borrow_contract: function.borrow_contract.clone(),
        result: function.result.clone(),
        body: None,
        locals: function.locals.clone(),
        span: function.span,
    };
    for p in &mut result.params {
        p.ty = substitute(&p.ty, &map);
    }
    result.result = substitute(&result.result, &map);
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
                    Destination::Storage { param, path } => Destination::Storage {
                        param: *param,
                        path: route(path, &suffix),
                    },
                });
                result.contract.push(Leaf {
                    param: leaf.param,
                    borrowed: leaf.borrowed,
                    path: route(&leaf.path, &suffix),
                    ty,
                    consumed: BTreeSet::new(),
                    output,
                });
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

fn expr_types(expr: &mut Expr, map: &Substitution) {
    if let Some(ty) = &mut expr.checked_ty {
        *ty = substitute(ty, map);
    }
    match &mut expr.kind {
        ExprKind::Call { types, args, .. } => {
            for ty in types {
                *ty = substitute(ty, map);
            }
            for a in args {
                expr_types(a, map);
            }
        }
        ExprKind::Replace { target, value }
        | ExprKind::Binary {
            left: target,
            right: value,
            ..
        } => {
            expr_types(target, map);
            expr_types(value, map);
        }
        ExprKind::Some(e)
        | ExprKind::Borrow(e)
        | ExprKind::BorrowMut(e)
        | ExprKind::Deref(e)
        | ExprKind::Unary { value: e, .. }
        | ExprKind::Field { value: e, .. } => expr_types(e, map),
        ExprKind::Record { fields, .. } | ExprKind::Construct { fields, .. } => {
            for (_, e) in fields {
                expr_types(e, map);
            }
        }
        _ => {}
    }
}

fn block_types(block: &mut Block, map: &Substitution) {
    for s in block {
        match &mut s.kind {
            StmtKind::Let {
                annotation, value, ..
            } => {
                if let Some(ty) = annotation {
                    *ty = substitute(ty, map);
                }
                expr_types(value, map);
            }
            StmtKind::Return(e)
            | StmtKind::Eval(e)
            | StmtKind::Assign { value: e, .. }
            | StmtKind::Store { value: e, .. }
            | StmtKind::AssignName { value: e, .. } => expr_types(e, map),
            StmtKind::AssignPlace { target, value } => {
                expr_types(target, map);
                expr_types(value, map);
            }
            StmtKind::If {
                condition,
                then_body,
                else_body,
            } => {
                expr_types(condition, map);
                block_types(then_body, map);
                block_types(else_body, map);
            }
            StmtKind::While { condition, body } => {
                expr_types(condition, map);
                block_types(body, map);
            }
            StmtKind::Block(b) => block_types(b, map),
            StmtKind::Match { value, arms } => {
                expr_types(value, map);
                for arm in arms {
                    block_types(&mut arm.body, map);
                }
            }
        }
    }
}

struct Instances<'a> {
    templates: &'a [Function],
    functions: Vec<Function>,
    ordinary: BTreeMap<usize, usize>,
    cache: Vec<(usize, Vec<Ty>, usize)>,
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
        let mut instance = signature(template, types, span)?;
        instance.body = template.body.clone();
        let id = self.functions.len();
        instance.name = format!("{}$instance{id}", template.name);
        if let Some(body) = &mut instance.body {
            block_types(body, &map_for(template, types));
        }
        self.cache.push((original, types.to_vec(), id));
        self.functions.push(instance);
        Ok(id)
    }
    fn expr(&mut self, expr: &mut Expr) -> Result<(), Diagnostic> {
        match &mut expr.kind {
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
            | ExprKind::Binary {
                left: target,
                right: value,
                ..
            } => {
                self.expr(target)?;
                self.expr(value)?;
            }
            ExprKind::Some(e)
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
                StmtKind::Block(b) => self.block(b)?,
                StmtKind::Match { value, arms } => {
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

pub fn monomorphize(program: &mut Program) -> Result<(), Diagnostic> {
    let templates = program.functions.clone();
    let mut instances = Instances {
        templates: &templates,
        functions: Vec::new(),
        ordinary: BTreeMap::new(),
        cache: Vec::new(),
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
        let mut body = instances.functions[at].body.take();
        if let Some(b) = &mut body {
            instances.block(b)?;
        }
        instances.functions[at].body = body;
        at += 1;
    }
    program.functions = instances.functions;
    Ok(())
}

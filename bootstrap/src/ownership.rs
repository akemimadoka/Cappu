//! Public, finite ownership summaries. Paths denote conditional resource leaves;
//! they never evaluate source expressions or inspect a callee's implementation.
use crate::{syntax::*, Diagnostic};
use std::collections::BTreeSet;

/// A typed position within an enclosing value. Reference paths use fields and
/// heap payloads; optional payloads are currently confined to ownership paths.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Step {
    Field(usize),
    Some,
    HeapPayload,
}
pub(crate) type Path = Vec<Step>;

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) enum Destination {
    Return(Path),
    Storage { param: usize, path: Path },
}

#[derive(Clone, Debug)]
pub(crate) struct NamedPath {
    pub root: String,
    pub segments: Vec<String>,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub(crate) enum Clause {
    Route {
        output: NamedPath,
        input: NamedPath,
    },
    Consume {
        input: NamedPath,
        caps: BTreeSet<String>,
    },
}

#[derive(Clone, Debug)]
pub(crate) struct Leaf {
    pub param: usize,
    pub borrowed: bool,
    pub path: Path,
    pub ty: Ty,
    pub consumed: BTreeSet<String>,
    pub output: Option<Destination>,
}

impl Leaf {
    pub fn remaining_ty(&self) -> Ty {
        let Ty::Resource(name, caps) = &self.ty else {
            unreachable!()
        };
        Ty::Resource(
            name.clone(),
            caps.difference(&self.consumed).cloned().collect(),
        )
    }

    pub fn capabilities(&self) -> &BTreeSet<String> {
        let Ty::Resource(_, caps) = &self.ty else {
            unreachable!()
        };
        caps
    }
}

fn invalid(span: Span, message: impl Into<String>) -> Diagnostic {
    Diagnostic::error("E2009", span, message)
}

pub(crate) fn leaves(
    ty: &Ty,
    path: &mut Path,
    out: &mut Vec<(Path, Ty)>,
    span: Span,
) -> Result<(), Diagnostic> {
    if !ty.has_linear() {
        return Ok(());
    }
    match ty {
        Ty::Resource(_, _) => {
            if out.len() >= 256 {
                return Err(Diagnostic::unsupported(
                    span,
                    "ownership summary exceeds 256 resource leaves",
                ));
            }
            out.push((path.clone(), ty.clone()));
        }
        Ty::Option(inner, _) => {
            path.push(Step::Some);
            leaves(inner, path, out, span)?;
            path.pop();
        }
        Ty::Owned(item) => {
            path.push(Step::HeapPayload);
            leaves(item, path, out, span)?;
            path.pop();
        }
        Ty::Record(record) if record.is_union => {
            return Err(Diagnostic::unsupported(
                span,
                "linear union parameters need a public active-member ownership summary",
            ));
        }
        Ty::Record(record) => {
            for (index, field) in record.fields.iter().enumerate() {
                path.push(Step::Field(index));
                leaves(&field.ty, path, out, span)?;
                path.pop();
            }
        }
        _ => unreachable!(),
    }
    Ok(())
}

fn path(ty: &Ty, named: &NamedPath, module_lines: &[usize]) -> Result<(Path, Ty), Diagnostic> {
    let mut ty = ty;
    let mut resolved = Vec::new();
    for segment in &named.segments {
        match ty {
            Ty::Option(inner, _) if segment == "Some" => {
                resolved.push(Step::Some);
                ty = inner;
            }
            Ty::Owned(item) if segment == "payload" => {
                resolved.push(Step::HeapPayload);
                ty = item;
            }
            Ty::Record(record) if record.is_union => {
                return Err(Diagnostic::unsupported(
                    named.span,
                    "linear union routes need a public active-member ownership summary",
                ));
            }
            Ty::Record(record) => {
                let indices = record.projections.get(segment).ok_or_else(|| {
                    invalid(named.span, format!("unknown ownership field '{segment}'"))
                })?;
                crate::visibility::projection(
                    module_lines,
                    ty,
                    indices,
                    crate::visibility::Access::Read,
                    named.span,
                )?;
                resolved.extend(indices.iter().map(|index| Step::Field(*index)));
                ty = record.projected_type(indices);
            }
            _ => {
                return Err(invalid(
                    named.span,
                    "ownership path does not select a declared member",
                ))
            }
        }
    }
    if let Ty::Record(record) = ty {
        if record
            .parameter
            .as_ref()
            .is_some_and(|p| p.bound == Bound::Any)
        {
            resolved.push(Step::Field(0));
            ty = &record.fields[0].ty;
        }
    }
    if !matches!(ty, Ty::Resource(_, caps) if !caps.is_empty()) {
        return Err(invalid(
            named.span,
            "ownership path must end at a resource leaf",
        ));
    }
    Ok((resolved, ty.clone()))
}

fn input_path(
    function: &Function,
    named: &NamedPath,
    module_lines: &[usize],
) -> Result<(usize, Path), Diagnostic> {
    let param = function
        .params
        .iter()
        .position(|p| p.name == named.root)
        .ok_or_else(|| {
            invalid(
                named.span,
                format!("unknown ownership parameter '{}'", named.root),
            )
        })?;
    let ty = match &function.params[param].ty {
        Ty::MutRef(inner) => inner.as_ref(),
        Ty::SharedRef(_) => {
            return Err(invalid(
                named.span,
                "ownership transfer requires exclusive storage",
            ))
        }
        ty => ty,
    };
    Ok((param, path(ty, named, module_lines)?.0))
}

pub(crate) fn output_type<'a>(function: &'a Function, destination: &Destination) -> &'a Ty {
    let (mut ty, path) = match destination {
        Destination::Return(path) => (&function.result, path),
        Destination::Storage { param, path } => {
            let Ty::MutRef(inner) = &function.params[*param].ty else {
                unreachable!()
            };
            (inner.as_ref(), path)
        }
    };
    for step in path {
        ty = match (step, ty) {
            (Step::Some, Ty::Option(inner, _)) | (Step::HeapPayload, Ty::Owned(inner)) => inner,
            (Step::Field(index), Ty::Record(record)) => &record.fields[*index].ty,
            _ => unreachable!("resolved output path"),
        };
    }
    ty
}

pub(crate) fn resolve(function: &mut Function, module_lines: &[usize]) -> Result<(), Diagnostic> {
    // A type variable denotes its complete instantiation, unlike a concrete
    // capability-subset view. This witness is preserved by specialization.
    // A closed affine record has no linear subset to hide; its exact shape
    // also provides a complete storage witness for whole-value replacement.
    for (index, param) in function.params.iter().enumerate() {
        if matches!(&param.ty, Ty::MutRef(inner) if crate::generics::contains_parameter(inner)
            || matches!(inner.as_ref(),Ty::Record(r) if !r.copyable && !r.has_linear))
        {
            function.storage_params.insert(index);
        }
    }
    if let Some(clauses) = &function.ownership {
        for clause in clauses {
            let mut names = Vec::new();
            match clause {
                Clause::Route { input, output } => {
                    names.push(input);
                    names.push(output);
                }
                Clause::Consume { input, .. } => names.push(input),
            }
            for name in names {
                if let Some(param) = function.params.iter().position(|p| p.name == name.root) {
                    if matches!(function.params[param].ty, Ty::MutRef(_)) {
                        function.storage_params.insert(param);
                    }
                }
            }
        }
    }
    let mut inputs = Vec::new();
    for (param, declaration) in function.params.iter().enumerate() {
        let borrowed = function.storage_params.contains(&param);
        let ty = if borrowed {
            let Ty::MutRef(inner) = &declaration.ty else {
                unreachable!()
            };
            inner.as_ref()
        } else {
            &declaration.ty
        };
        let mut found = Vec::new();
        leaves(ty, &mut Vec::new(), &mut found, declaration.span)?;
        if inputs.len() + found.len() > 256 {
            return Err(Diagnostic::unsupported(
                function.span,
                "ownership summary exceeds 256 input leaves",
            ));
        }
        for (path, ty) in found {
            inputs.push(Leaf {
                param,
                borrowed,
                path,
                ty,
                consumed: declaration.consumed.clone(),
                output: None,
            });
        }
    }
    let mut outputs_used = BTreeSet::new();
    let mut routed = BTreeSet::new();
    if let Some(clauses) = &function.ownership {
        for clause in clauses {
            let input = match clause {
                Clause::Route { input, .. } | Clause::Consume { input, .. } => input,
            };
            let (param, selected) = input_path(function, input, module_lines)?;
            let leaf = inputs
                .iter_mut()
                .find(|leaf| leaf.param == param && leaf.path == selected)
                .ok_or_else(|| {
                    invalid(input.span, "ownership input is not a tracked resource leaf")
                })?;
            match clause {
                Clause::Route { output, .. } => {
                    let destination = if output.root == "return" {
                        Destination::Return(path(&function.result, output, module_lines)?.0)
                    } else {
                        let (param, selected) = input_path(function, output, module_lines)?;
                        if !function.storage_params.contains(&param) {
                            return Err(invalid(
                                output.span,
                                "ownership destination requires an exclusive borrowed parameter",
                            ));
                        }
                        Destination::Storage {
                            param,
                            path: selected,
                        }
                    };
                    if !routed.insert((param, selected.clone()))
                        || !outputs_used.insert(destination.clone())
                    {
                        return Err(invalid(
                            output.span,
                            "ownership routes must have distinct input and output leaves",
                        ));
                    }
                    leaf.output = Some(destination);
                }
                Clause::Consume { caps, .. } => {
                    let Ty::Resource(_, declared) = &leaf.ty else {
                        unreachable!()
                    };
                    for cap in caps {
                        if !declared.contains(cap) || !leaf.consumed.insert(cap.clone()) {
                            return Err(invalid(
                                input.span,
                                format!("unknown or duplicate consumption of '{cap}' at this leaf"),
                            ));
                        }
                    }
                }
            }
        }
    } else if inputs.iter().any(|leaf| {
        !leaf.borrowed && matches!(&leaf.ty, Ty::Resource(_, caps) if caps != &leaf.consumed)
    }) {
        let mut outputs = Vec::new();
        leaves(
            &function.result,
            &mut Vec::new(),
            &mut outputs,
            function.span,
        )?;
        for leaf in inputs.iter_mut().filter(|leaf| !leaf.borrowed) {
            let Ty::Resource(name, caps) = &leaf.ty else {
                unreachable!()
            };
            let remaining: BTreeSet<_> = caps.difference(&leaf.consumed).cloned().collect();
            if remaining.is_empty() {
                continue;
            }
            let expected = Ty::Resource(name.clone(), remaining);
            let candidates: Vec<_> = outputs
                .iter()
                .filter(|(_, ty)| ty.same_shape(&expected))
                .collect();
            if candidates.len() != 1
                || !outputs_used.insert(Destination::Return(candidates[0].0.clone()))
            {
                return Err(invalid(
                    function.span,
                    "owned inputs need unique return leaves; write an explicit ownership summary",
                ));
            }
            leaf.output = Some(Destination::Return(candidates[0].0.clone()));
        }
    }
    // Borrowed leaves that have no explicit route preserve their original
    // identity at the same storage location. Explicit routes can replace them.
    for leaf in &mut inputs {
        if leaf.borrowed && leaf.output.is_none() && leaf.capabilities() != &leaf.consumed {
            let destination = Destination::Storage {
                param: leaf.param,
                path: leaf.path.clone(),
            };
            if !outputs_used.insert(destination.clone()) {
                return Err(invalid(function.span, "storage destination still owes its original resource; route or consume it first"));
            }
            leaf.output = Some(destination);
        }
        let Ty::Resource(name, caps) = &leaf.ty else {
            unreachable!()
        };
        let remaining: BTreeSet<_> = caps.difference(&leaf.consumed).cloned().collect();
        if remaining.is_empty() {
            if leaf.output.is_some() {
                return Err(invalid(
                    function.span,
                    "fully consumed inputs cannot also have return routes",
                ));
            }
        } else {
            let output = leaf.output.as_ref().ok_or_else(|| {
                invalid(
                    function.span,
                    "unconsumed input capabilities need a return route",
                )
            })?;
            let ty = output_type(function, output);
            if *ty != Ty::Resource(name.clone(), remaining) {
                return Err(invalid(function.span, "return route must preserve the original resource type and remaining capabilities"));
            }
        }
    }
    function.contract = inputs;
    Ok(())
}

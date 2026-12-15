//! Public, finite ownership summaries. Paths denote conditional resource leaves;
//! they never evaluate source expressions or inspect a callee's implementation.
use crate::{syntax::*, Diagnostic};
use std::collections::{BTreeMap, BTreeSet};

/// A typed position within an enclosing value. Reference paths use fields and
/// heap payloads; optional payloads are currently confined to ownership paths.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Step {
    Field(usize),
    Some,
    HeapPayload,
    Variant {
        tag: usize,
        payload: usize,
        value: i128,
        member: usize,
    },
    /// A vector element, used only by interpreter references (S2). Static
    /// element views are untracked roots, never a path into the vector.
    Element(usize),
}
pub(crate) type Path = Vec<Step>;

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) enum Destination {
    Return(Path),
    ReturnCases(Vec<Path>),
    Storage { param: usize, path: Path },
}

impl Destination {
    pub(crate) fn return_paths(&self) -> &[Path] {
        match self {
            Self::Return(path) => std::slice::from_ref(path),
            Self::ReturnCases(paths) => paths,
            Self::Storage { .. } => &[],
        }
    }
}

fn disjoint_cases(a: &[Step], b: &[Step]) -> bool {
    matches!((a.first(), b.first()),
        (Some(Step::Variant { tag: a_tag, payload: a_payload, member: a_member, .. }),
         Some(Step::Variant { tag: b_tag, payload: b_payload, member: b_member, .. }))
        if a_tag == b_tag && a_payload == b_payload && a_member != b_member)
}

pub(crate) fn case_member(path: &[Step]) -> Option<usize> {
    match path.first() {
        Some(Step::Variant { member, .. }) => Some(*member),
        _ => None,
    }
}

fn validate_route_depth(path: &[Step], span: Span) -> Result<(), Diagnostic> {
    if path
        .iter()
        .skip(1)
        .any(|step| matches!(step, Step::Variant { .. }))
    {
        return Err(Diagnostic::unsupported(
            span,
            "conditional ownership requires one outer tagged value",
        ));
    }
    Ok(())
}

fn claim(
    used: &mut BTreeMap<Destination, Vec<(usize, Path)>>,
    destination: Destination,
    param: usize,
    input: &Path,
    span: Span,
) -> Result<(), Diagnostic> {
    let previous = used.entry(destination).or_default();
    if previous
        .iter()
        .any(|(p, path)| *p != param || !disjoint_cases(path, input))
    {
        return Err(invalid(
            span,
            "overlapping inputs cannot claim the same output leaf",
        ));
    }
    previous.push((param, input.clone()));
    Ok(())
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
    pub(crate) fn validate_case_scope(&self, span: Span) -> Result<(), Diagnostic> {
        validate_route_depth(&self.path, span)?;
        let tagged_input = case_member(&self.path).is_some();
        let paths = self
            .output
            .as_ref()
            .map_or(&[][..], Destination::return_paths);
        let tagged_output = paths.iter().any(|path| case_member(path).is_some());
        let tagged_storage = matches!(&self.output, Some(Destination::Storage { path, .. })
            if path.iter().any(|step| matches!(step, Step::Variant { .. })));
        let unsupported = self.borrowed
            || tagged_input && (tagged_output || !self.consumed.is_empty() || paths.is_empty())
            || self.path.contains(&Step::Some)
            || paths.iter().any(|path| path.contains(&Step::Some));
        if tagged_storage || (tagged_input || tagged_output) && unsupported {
            return Err(Diagnostic::unsupported(
                span, "tagged ownership routes require fixed owned leaves and at most one tagged endpoint",
            ));
        }
        for path in paths {
            validate_route_depth(path, span)?;
        }
        Ok(())
    }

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
        // A dynamic-length container is not enumerated into finite paths: it
        // has no implicit drop and moves as one owner (§2.3, §5.1).
        Ty::Block | Ty::Vector(..) => {}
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
                if let Some(rule) = record
                    .invariant
                    .as_ref()
                    .filter(|rule| rule.payload == index)
                {
                    if !field.ty.has_linear() {
                        continue;
                    }
                    if !path.is_empty() {
                        return Err(Diagnostic::unsupported(
                            span,
                            "conditional ownership requires one outer tagged value",
                        ));
                    }
                    let Ty::Record(union) = &field.ty else {
                        unreachable!("verified tagged payload")
                    };
                    for (value, member) in &rule.members {
                        path.push(Step::Variant {
                            tag: rule.tag,
                            payload: index,
                            value: *value,
                            member: *member,
                        });
                        leaves(&union.fields[*member].ty, path, out, span)?;
                        path.pop();
                    }
                    continue;
                }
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
    let mut segments = named.segments.iter();
    while let Some(segment) = segments.next() {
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
                if let Some(rule) = record
                    .invariant
                    .as_ref()
                    .filter(|rule| indices.as_slice() == [rule.payload])
                {
                    if !resolved.is_empty() {
                        return Err(Diagnostic::unsupported(
                            named.span,
                            "conditional ownership requires one outer tagged value",
                        ));
                    }
                    let member = segments.next().ok_or_else(|| {
                        invalid(named.span, "ownership path must name a tagged member")
                    })?;
                    let Ty::Record(union) = &record.fields[rule.payload].ty else {
                        unreachable!()
                    };
                    let (value, member) = rule
                        .members
                        .iter()
                        .find(|(_, m)| union.fields[**m].name == *member)
                        .ok_or_else(|| invalid(named.span, "unknown tagged ownership member"))?;
                    resolved.push(Step::Variant {
                        tag: rule.tag,
                        payload: rule.payload,
                        value: *value,
                        member: *member,
                    });
                    ty = &union.fields[*member].ty;
                    continue;
                }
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
        Ty::SharedRef(_) | Ty::Slice(_) | Ty::SliceMut(_) => {
            return Err(invalid(
                named.span,
                "ownership transfer requires exclusive storage",
            ))
        }
        ty => ty,
    };
    Ok((param, path(ty, named, module_lines)?.0))
}

fn route_type<'a>(
    function: &'a Function,
    destination: &Destination,
    alternative: Option<&'a Path>,
) -> &'a Ty {
    let (mut ty, path) = match destination {
        Destination::Return(path) => (&function.result, path.as_slice()),
        Destination::ReturnCases(_) => (
            &function.result,
            alternative.expect("alternative path").as_slice(),
        ),
        Destination::Storage { param, path } => {
            let Ty::MutRef(inner) = &function.params[*param].ty else {
                unreachable!()
            };
            (inner.as_ref(), path.as_slice())
        }
    };
    for step in path {
        ty = match (step, ty) {
            (Step::Some, Ty::Option(inner, _)) | (Step::HeapPayload, Ty::Owned(inner)) => inner,
            (Step::Field(index), Ty::Record(record)) => &record.fields[*index].ty,
            (
                Step::Variant {
                    payload, member, ..
                },
                Ty::Record(record),
            ) => {
                let Ty::Record(union) = &record.fields[*payload].ty else {
                    unreachable!()
                };
                &union.fields[*member].ty
            }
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
        if borrowed && found.iter().any(|(path, _)| case_member(path).is_some()) {
            return Err(Diagnostic::unsupported(
                declaration.span,
                "conditional ownership of borrowed tagged storage is not supported",
            ));
        }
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
    let mut outputs_used = BTreeMap::new();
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
                        if case_member(&selected).is_some() {
                            return Err(Diagnostic::unsupported(
                                output.span,
                                "conditional ownership of borrowed tagged storage is not supported",
                            ));
                        }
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
                    claim(
                        &mut outputs_used,
                        destination.clone(),
                        param,
                        &selected,
                        output.span,
                    )?;
                    leaf.output = Some(match (leaf.output.take(), destination) {
                        (None, destination) => destination,
                        (Some(Destination::Return(first)), Destination::Return(second))
                            if disjoint_cases(&first, &second) =>
                        {
                            Destination::ReturnCases(vec![first, second])
                        }
                        (Some(Destination::ReturnCases(mut cases)), Destination::Return(next))
                            if cases.iter().all(|previous| disjoint_cases(previous, &next)) =>
                        {
                            cases.push(next);
                            Destination::ReturnCases(cases)
                        }
                        _ => {
                            return Err(invalid(
                                output.span,
                                "multiple routes for one input require disjoint return cases",
                            ))
                        }
                    });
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
                || case_member(&candidates[0].0).is_some()
                || case_member(&leaf.path).is_some()
            {
                if candidates.is_empty() && container_destination(function, &expected) {
                    return Err(Diagnostic::unsupported(
                        function.span,
                        "moving an input into borrowed container storage needs a container destination summary (L58)",
                    ));
                }
                return Err(invalid(
                    function.span,
                    "owned inputs need unique return leaves; write an explicit ownership summary",
                ));
            }
            let destination = Destination::Return(candidates[0].0.clone());
            claim(
                &mut outputs_used,
                destination.clone(),
                leaf.param,
                &leaf.path,
                function.span,
            )?;
            leaf.output = Some(destination);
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
            claim(
                &mut outputs_used,
                destination.clone(),
                leaf.param,
                &leaf.path,
                function.span,
            )?;
            leaf.output = Some(destination);
        }
        let Ty::Resource(name, caps) = &leaf.ty else {
            unreachable!()
        };
        let remaining: BTreeSet<_> = caps.difference(&leaf.consumed).cloned().collect();
        leaf.validate_case_scope(function.span)?;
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
            let expected = Ty::Resource(name.clone(), remaining);
            let exact = match output {
                Destination::ReturnCases(cases) => cases
                    .iter()
                    .all(|path| *route_type(function, output, Some(path)) == expected),
                _ => *route_type(function, output, None) == expected,
            };
            if !exact {
                return Err(invalid(function.span, "return route must preserve the original resource type and remaining capabilities"));
            }
        }
    }
    function.contract = inputs;
    Ok(())
}

/// L58: an owned input without a return leaf is not illegal when an exclusive
/// parameter reaches dynamic storage that can hold it (stash / enqueue); Stage 0
/// has no container destination summary to route it there yet.
fn container_destination(function: &Function, leaf: &Ty) -> bool {
    fn holds(ty: &Ty, leaf: &Ty, visited: &mut BTreeSet<usize>) -> bool {
        ty.same_shape(leaf)
            || match ty {
                Ty::Option(inner, _) | Ty::Owned(inner) | Ty::Vector(inner, _) => {
                    holds(inner, leaf, visited)
                }
                Ty::Record(record) if visited.insert(record.id) => {
                    record.fields.iter().any(|f| holds(&f.ty, leaf, visited))
                }
                _ => false,
            }
    }
    fn reaches(ty: &Ty, leaf: &Ty, visited: &mut BTreeSet<usize>) -> bool {
        match ty {
            Ty::Vector(item, _) | Ty::SliceMut(item) => holds(item, leaf, &mut BTreeSet::new()),
            Ty::Option(inner, _) | Ty::Owned(inner) => reaches(inner, leaf, visited),
            Ty::Record(record) if visited.insert(record.id) => {
                record.fields.iter().any(|f| reaches(&f.ty, leaf, visited))
            }
            _ => false,
        }
    }
    function.params.iter().any(|param| match &param.ty {
        Ty::MutRef(inner) => reaches(inner, leaf, &mut BTreeSet::new()),
        Ty::SliceMut(_) => reaches(&param.ty, leaf, &mut BTreeSet::new()),
        _ => false,
    })
}

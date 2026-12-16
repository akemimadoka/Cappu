//! Canonical transparent shapes and definition-checked ordinary type templates.
use crate::{layout::Layout, syntax::*, Diagnostic};
use std::{
    collections::{BTreeMap, BTreeSet},
    ops::{Deref, DerefMut},
    sync::{Arc, Mutex},
};

pub type SharedContext = Arc<Mutex<Context>>;
#[derive(Debug, Default)]
pub struct Context {
    declarations: BTreeMap<String, TypeDecl>,
    kinds: BTreeMap<String, DeclKind>,
    canonical: Vec<Arc<RecordTy>>,
    instances: Vec<(String, Vec<Ty>, Arc<RecordTy>)>,
    active: BTreeSet<String>,
    generic_instances: usize,
}
#[derive(Clone, Debug)]
pub struct Aliases {
    names: BTreeMap<String, Arc<RecordTy>>,
    pub context: SharedContext,
}
impl Deref for Aliases {
    type Target = BTreeMap<String, Arc<RecordTy>>;
    fn deref(&self) -> &Self::Target {
        &self.names
    }
}
impl DerefMut for Aliases {
    fn deref_mut(&mut self) -> &mut Self::Target {
        &mut self.names
    }
}

fn data_declaration(d: &TypeDecl) -> bool {
    matches!(d.kind, DeclKind::Struct | DeclKind::Union)
        || (d.kind == DeclKind::Class
            && (!d.fields.is_empty()
                || d.destructor.is_some()
                || d.invariant.is_some()
                || d.patterns.is_some()))
}

pub(crate) fn nominal_instance(
    name: &str,
    args: &[Ty],
    context: &SharedContext,
    span: Span,
) -> Result<Arc<RecordTy>, Diagnostic> {
    context.lock().unwrap().instantiate(name, args, span)
}

pub(crate) fn contains_untagged_union(ty: &Ty) -> bool {
    contains_record(ty, |record| record.is_union)
}

pub(crate) fn contains_tagged(ty: &Ty) -> bool {
    contains_record(ty, |record| record.invariant.is_some())
}

fn contains_record(ty: &Ty, predicate: fn(&RecordTy) -> bool) -> bool {
    fn visit(ty: &Ty, seen: &mut BTreeSet<usize>, predicate: fn(&RecordTy) -> bool) -> bool {
        match ty {
            Ty::Record(record) if seen.insert(record.id) => {
                predicate(record)
                    || record
                        .fields
                        .iter()
                        .any(|field| visit(&field.ty, seen, predicate))
            }
            Ty::Option(inner, _) | Ty::Owned(inner) => visit(inner, seen, predicate),
            _ => false,
        }
    }
    visit(ty, &mut BTreeSet::new(), predicate)
}

fn same_nominal(a: &Option<NominalIdentity>, b: &Option<NominalIdentity>) -> bool {
    match (a, b) {
        (None, None) => true,
        (Some(a), Some(b)) => {
            a.name == b.name
                && a.args.len() == b.args.len()
                && a.args.iter().zip(&b.args).all(|(a, b)| a.same_shape(b))
        }
        _ => false,
    }
}

pub fn depth(ty: &Ty) -> usize {
    match ty {
        Ty::Record(r) => r.depth,
        Ty::Option(t, _)
        | Ty::SharedRef(t)
        | Ty::MutRef(t)
        | Ty::HeapSlot(t)
        | Ty::Owned(t)
        | Ty::Vector(t, _)
        | Ty::Slice(t)
        | Ty::SliceMut(t) => 1 + depth(t),
        Ty::Apply(_, args) => 1 + args.iter().map(depth).max().unwrap_or(0),
        _ => 1,
    }
}
impl Context {
    fn expand(
        &mut self,
        ty: &mut Ty,
        scope: &BTreeMap<String, Arc<RecordTy>>,
        span: Span,
    ) -> Result<(), Diagnostic> {
        match ty {
            Ty::Option(t, _)
            | Ty::SharedRef(t)
            | Ty::MutRef(t)
            | Ty::HeapSlot(t)
            | Ty::Owned(t)
            | Ty::Vector(t, _) => self.expand(t, scope, span)?,
            // `&[T]` is parsed directly rather than from `Vec<T>`, so check
            // its element like a vector element here.
            Ty::Slice(t) => {
                self.expand(t, scope, span)?;
                crate::vector::validate_slice(t, span, false)?;
            }
            Ty::SliceMut(t) => {
                self.expand(t, scope, span)?;
                crate::vector::validate_slice(t, span, true)?;
            }
            Ty::Apply(name, args)
                if matches!(name.as_str(), "Arena" | "ArenaHandle")
                    && !scope.contains_key(name)
                    && !self.declarations.contains_key(name) =>
            {
                let [Ty::BrandArg(brand)] = args.as_slice() else {
                    return Err(Diagnostic::error(
                        "E2018",
                        span,
                        format!("{name} requires exactly one region brand argument `@r`"),
                    ));
                };
                let brand = crate::syntax::Brand::Param(brand.clone());
                *ty = if name == "Arena" {
                    Ty::Arena(brand)
                } else {
                    Ty::ArenaHandle(brand)
                };
            }
            Ty::BrandArg(_) => {
                return Err(Diagnostic::error(
                    "E2018",
                    span,
                    "a region brand argument is only accepted by Arena<@r>",
                ));
            }
            Ty::Apply(name, args)
                if name == "HeapSlot"
                    || (matches!(name.as_str(), "Owned" | "Vec" | "Block")
                        && !scope.contains_key(name)
                        && !self.declarations.contains_key(name)) =>
            {
                if name == "Block" {
                    if args.len() != 1 {
                        return Err(Diagnostic::error(
                            "E2012",
                            span,
                            "Block requires one allocator handle type",
                        ));
                    }
                    let mut handle = args.pop().unwrap();
                    self.expand(&mut handle, scope, span)?;
                    if !matches!(handle, Ty::GlobalAlloc) {
                        return Err(Diagnostic::error(
                            "E2012",
                            span,
                            "Block allocator argument must implement AllocHandle (Global)",
                        ));
                    }
                    *ty = Ty::Block;
                } else {
                    let max_args = if name == "HeapSlot" { 1 } else { 2 };
                    if args.is_empty() || args.len() > max_args {
                        return Err(Diagnostic::error(
                            "E2012",
                            span,
                            if max_args == 1 {
                                format!("{name} requires one element type")
                            } else {
                                format!("{name} requires one element type and an optional allocator handle")
                            },
                        ));
                    }
                    let mut region = None;
                    if args.len() == 2 {
                        let mut handle = args.pop().unwrap();
                        self.expand(&mut handle, scope, span)?;
                        match handle {
                            Ty::GlobalAlloc => {}
                            // D056 unit 2b: only Vec takes a region-backed handle.
                            Ty::ArenaHandle(brand) if name == "Vec" => region = Some(brand),
                            Ty::ArenaHandle(_) => {
                                return Err(Diagnostic::unsupported(
                                    span,
                                    format!("{name}<T, ArenaHandle<@r>> is not implemented"),
                                ))
                            }
                            _ => {
                                return Err(Diagnostic::error(
                                    "E2012",
                                    span,
                                    format!(
                                        "{name} allocator argument must implement AllocHandle (Global or ArenaHandle<@r>)"
                                    ),
                                ))
                            }
                        }
                    }
                    let mut item = args.pop().unwrap();
                    self.expand(&mut item, scope, span)?;
                    let item = Box::new(item);
                    *ty = match name.as_str() {
                        "Vec" => {
                            crate::vector::validate(&item, span)?;
                            Ty::Vector(item, region)
                        }
                        "Owned" => Ty::Owned(item),
                        _ => Ty::HeapSlot(item),
                    };
                }
            }
            Ty::Apply(name, args) => {
                if scope.get(name).is_some_and(|r| r.parameter.is_some()) {
                    return Err(Diagnostic::error(
                        "E1003",
                        span,
                        "a type parameter is not a type template",
                    ));
                }
                for arg in args.iter_mut() {
                    self.expand(arg, scope, span)?;
                }
                *ty = Ty::Record(self.instantiate(name, args, span)?);
            }
            Ty::Resource(name, caps) => {
                if let Some(record) = scope.get(name) {
                    if !caps.is_empty() {
                        return Err(Diagnostic::unsupported(
                            span,
                            if record.parameter.is_some() {
                                "capabilities on a type parameter are not implemented"
                            } else if record.nominal.is_some() {
                                "capabilities on a class with fields, invariants or a destructor are not implemented"
                            } else {
                                "capabilities on a structural alias are not implemented"
                            },
                        ));
                    }
                    *ty = Ty::Record(record.clone());
                } else if self.declarations.get(name).is_some_and(data_declaration) {
                    if !caps.is_empty() {
                        let declaration = &self.declarations[name];
                        return Err(Diagnostic::unsupported(
                            span,
                            if declaration.kind == DeclKind::Class {
                                "capabilities on a class with fields, invariants or a destructor are not implemented"
                            } else {
                                "capabilities on a structural alias are not implemented"
                            },
                        ));
                    }
                    *ty = Ty::Record(self.instantiate(name, &[], span)?);
                } else if name == "Global" {
                    if !caps.is_empty() {
                        return Err(Diagnostic::unsupported(
                            span,
                            "capabilities on Global allocator handle are not implemented",
                        ));
                    }
                    *ty = Ty::GlobalAlloc;
                }
            }
            _ => {}
        }
        if depth(ty) > 128 {
            return Err(Diagnostic::unsupported(
                span,
                "expanded type depth limit exceeded",
            ));
        }
        if Layout::of(ty).is_none() {
            return Err(Diagnostic::unsupported(
                span,
                "type layout exceeds the target address space",
            ));
        }
        Ok(())
    }
    pub fn instantiate(
        &mut self,
        name: &str,
        args: &[Ty],
        span: Span,
    ) -> Result<Arc<RecordTy>, Diagnostic> {
        let declaration = self.declarations.get(name).cloned().ok_or_else(|| {
            Diagnostic::error("E1002", span, format!("unknown type template '{name}'"))
        })?;
        if !data_declaration(&declaration) {
            return Err(Diagnostic::error(
                "E1003",
                span,
                "only structs and nonempty data classes can be applied in this subset",
            ));
        }
        if declaration.generics.len() != args.len() {
            return Err(Diagnostic::error(
                "E2012",
                span,
                format!(
                    "'{name}' requires {} type arguments",
                    declaration.generics.len()
                ),
            ));
        }
        for (parameter, argument) in declaration.generics.iter().zip(args) {
            // Every template application (type syntax, explicit construction)
            // passes here. A template may not store its parameter, so an
            // Arena argument could vanish from the instance (D056 unit 2a).
            if argument.mentions_arena() {
                return Err(Diagnostic::error(
                    "E2018",
                    span,
                    "a region owner cannot instantiate a type parameter",
                ));
            }
            crate::resolve::validate_ty(argument, &self.kinds, span)?;
            if argument.contains_reference() {
                return Err(Diagnostic::unsupported(
                    span,
                    "reference-bearing struct type arguments need later lifetime rules",
                ));
            }
            if (parameter.bound == Bound::Copy && !argument.copyable())
                || (parameter.bound == Bound::Drop && !argument.droppable())
            {
                return Err(Diagnostic::error(
                    "E2013",
                    span,
                    format!(
                        "complete type {argument} does not satisfy the bound on '{}'",
                        parameter.name
                    ),
                ));
            }
        }
        if let Some((_, _, record)) = self.instances.iter().find(|(n, a, _)| {
            n == name && a.len() == args.len() && a.iter().zip(args).all(|(x, y)| x.same_shape(y))
        }) {
            return Ok(record.clone());
        }
        if self.active.len() >= 128 {
            return Err(Diagnostic::unsupported(
                span,
                "struct dependency depth limit exceeded",
            ));
        }
        if !self.active.insert(name.into()) {
            return Err(Diagnostic::error(
                "E1004",
                span,
                format!("recursive by-value struct '{name}' has no finite layout"),
            ));
        }
        if !args.is_empty() {
            if self.generic_instances >= 1024 {
                return Err(Diagnostic::unsupported(
                    span,
                    "program exceeds 1024 generic struct instances",
                ));
            }
            self.generic_instances += 1;
        }
        let scope = declaration
            .generics
            .iter()
            .zip(args)
            .map(|(p, t)| (p.name.clone(), t.clone()))
            .collect::<BTreeMap<_, _>>();
        let mut fields = declaration.fields.clone();
        for field in &mut fields {
            replace_parameters(&mut field.ty, &scope, field.span)?;
            self.expand(&mut field.ty, &BTreeMap::new(), field.span)?;
            crate::resolve::validate_ty(&field.ty, &self.kinds, field.span)?;
            let shared = declaration.kind == DeclKind::Struct && field.ty.shared_references_only();
            if field.ty.contains_reference() && !shared {
                return Err(Diagnostic::unsupported(
                    field.span,
                    "stored references are limited to shared references in transparent records",
                ));
            }
        }
        let nominal = if declaration.kind == DeclKind::Class {
            Some(NominalIdentity {
                name: name.into(),
                args: args.to_vec(),
            })
        } else {
            None
        };
        let record = self.intern(
            name,
            fields,
            nominal,
            declaration.kind == DeclKind::Union,
            span,
        )?;
        self.active.remove(name);
        self.instances
            .push((name.into(), args.to_vec(), record.clone()));
        Ok(record)
    }
    pub fn intern(
        &mut self,
        name: &str,
        fields: Vec<Field>,
        nominal: Option<NominalIdentity>,
        is_union: bool,
        span: Span,
    ) -> Result<Arc<RecordTy>, Diagnostic> {
        if is_union && fields.is_empty() {
            return Err(Diagnostic::error(
                "E2008",
                span,
                "a union requires at least one member",
            ));
        }
        let mut projections = BTreeMap::new();
        for (index, field) in fields.iter().enumerate() {
            if is_union && field.embedded {
                return Err(Diagnostic::unsupported(
                    field.span,
                    "union members must be declared explicitly in this subset",
                ));
            }
            if projections
                .insert(field.name.clone(), vec![index])
                .is_some()
            {
                return Err(Diagnostic::error(
                    "E1001",
                    field.span,
                    format!("duplicate field '{}'", field.name),
                ));
            }
        }
        for (index, field) in fields
            .iter()
            .enumerate()
            .filter(|(_, field)| field.embedded)
        {
            let Ty::Record(inner) = &field.ty else {
                return Err(Diagnostic::unsupported(
                    field.span,
                    "only struct subobjects can be embedded in this subset",
                ));
            };
            if inner.is_union {
                return Err(Diagnostic::unsupported(
                    field.span,
                    "an overlapping union is not an embedded struct subobject",
                ));
            }
            for (name, path) in &inner.projections {
                let mut promoted = vec![index];
                promoted.extend(path);
                if projections.insert(name.clone(), promoted).is_some() {
                    return Err(Diagnostic::error(
                        "E1001",
                        field.span,
                        format!("ambiguous promoted field '{name}'"),
                    ));
                }
            }
        }
        let mut layouts = Vec::new();
        for field in &fields {
            layouts.push(Layout::of(&field.ty).ok_or_else(|| {
                Diagnostic::unsupported(field.span, "field layout exceeds the target address space")
            })?);
        }
        let layout = if is_union {
            Layout::union(layouts)
        } else {
            Layout::record(layouts)
        }
        .ok_or_else(|| {
            Diagnostic::unsupported(span, "aggregate layout exceeds the target address space")
        })?;
        let argument_depth = nominal
            .as_ref()
            .map(|n| n.args.iter().map(depth).max().unwrap_or(0))
            .unwrap_or(0);
        let shape_depth = 1 + fields
            .iter()
            .map(|f| depth(&f.ty))
            .max()
            .unwrap_or(0)
            .max(argument_depth);
        if shape_depth > 128 {
            return Err(Diagnostic::unsupported(
                span,
                "expanded type depth limit exceeded",
            ));
        }
        let equivalent = self.canonical.iter().find(|candidate| {
            candidate.is_union == is_union
                && same_nominal(&candidate.nominal, &nominal)
                && candidate.fields.len() == fields.len()
                && candidate.fields.iter().zip(&fields).all(|(a, b)| {
                    a.name == b.name
                        && a.embedded == b.embedded
                        && a.visibility == b.visibility
                        && a.ty.same_shape(&b.ty)
                })
        });
        let record = if let Some(record) = equivalent {
            record.clone()
        } else {
            let destructor = nominal.as_ref().and_then(|n| {
                self.declarations
                    .get(&n.name)?
                    .destructor
                    .as_ref()
                    .map(|d| DestructorInstance {
                        function: d.function,
                        types: n.args.clone(),
                        enabled: d.conditions.iter().all(|(index, bound)| match bound {
                            Bound::Copy => n.args[*index].copyable(),
                            Bound::Drop => n.args[*index].droppable(),
                            Bound::Any => true,
                        }),
                    })
            });
            let droppable = fields.iter().all(|f| f.ty.droppable())
                && destructor.as_ref().is_none_or(|d| d.enabled);
            let declaration = nominal
                .as_ref()
                .and_then(|n| self.declarations.get(&n.name));
            let mut invariant = declaration
                .and_then(|decl| decl.invariant.as_ref())
                .map(|decl| decl.resolve(&fields))
                .transpose()?;
            if let Some(patterns) = declaration.and_then(|decl| decl.patterns.as_ref()) {
                patterns.resolve(invariant.as_mut(), &fields, destructor.is_some())?;
            }
            // A class is Copy only through its own declaration, and only for
            // type arguments that meet the declared conditions (§2.3).
            let copyable = fields.iter().all(|f| f.ty.copyable())
                && match &nominal {
                    None => true,
                    Some(n) => {
                        destructor.is_none()
                            && declaration
                                .and_then(|d| d.copy.as_ref())
                                .is_some_and(|copy| {
                                    copy.conditions
                                        .iter()
                                        .all(|&index| n.args[index].copyable())
                                })
                    }
                };
            let record = Arc::new(RecordTy {
                is_union,
                invariant,
                destructor,
                parameter: None,
                nominal: nominal.clone(),
                id: self.canonical.len(),
                name: name.into(),
                copyable,
                droppable,
                has_linear: fields.iter().any(|f| f.ty.has_linear()),
                has_reference: fields.iter().any(|f| f.ty.contains_reference()),
                fields,
                projections,
                depth: shape_depth,
                layout,
            });
            self.canonical.push(record.clone());
            record
        };
        Ok(record)
    }
}

fn replace_parameters(
    ty: &mut Ty,
    scope: &BTreeMap<String, Ty>,
    span: Span,
) -> Result<(), Diagnostic> {
    match ty {
        Ty::Resource(name, caps) if scope.contains_key(name) => {
            if !caps.is_empty() {
                return Err(Diagnostic::unsupported(
                    span,
                    "capabilities on a type parameter require a later constraint interface",
                ));
            }
            *ty = scope[name].clone();
        }
        Ty::Option(t, _)
        | Ty::SharedRef(t)
        | Ty::MutRef(t)
        | Ty::HeapSlot(t)
        | Ty::Owned(t)
        | Ty::Vector(t, _)
        | Ty::Slice(t)
        | Ty::SliceMut(t) => replace_parameters(t, scope, span)?,
        Ty::Apply(name, args) => {
            if scope.contains_key(name) {
                return Err(Diagnostic::error(
                    "E1003",
                    span,
                    "a type parameter is not a type template",
                ));
            }
            for arg in args {
                replace_parameters(arg, scope, span)?;
            }
        }
        _ => {}
    }
    Ok(())
}

pub fn aliases(program: &mut Program) -> Result<Aliases, Diagnostic> {
    let declarations: BTreeMap<_, _> = program
        .types
        .iter()
        .map(|d| (d.name.clone(), d.clone()))
        .collect();
    let context = Arc::new(Mutex::new(Context {
        kinds: program
            .types
            .iter()
            .map(|d| (d.name.clone(), d.kind))
            .collect(),
        declarations,
        ..Context::default()
    }));
    program.records = context.clone();
    // Refined Copy witnesses take identities above every parameter the
    // parser assigned, so they never alias an existing witness.
    let mut next_witness = program
        .types
        .iter()
        .flat_map(|d| &d.generics)
        .chain(program.functions.iter().flat_map(|f| &f.generics))
        .map(|p| p.id + 1)
        .max()
        .unwrap_or(0);
    let mut names = BTreeMap::new();
    for declaration in program.types.iter().filter(|d| data_declaration(d)) {
        crate::generics::validate_parameters(&declaration.generics)?;
        let arguments: Vec<_> = declaration
            .generics
            .iter()
            .map(|p| Ty::Record(crate::generics::parameter(p)))
            .collect();
        let record =
            context
                .lock()
                .unwrap()
                .instantiate(&declaration.name, &arguments, declaration.span)?;
        if declaration.generics.is_empty() {
            names.insert(declaration.name.clone(), record.clone());
        }
        if let Some(copy) = &declaration.copy {
            check_copy_declaration(declaration, copy, &record, &context, &mut next_witness)?;
        }
    }
    Ok(Aliases { names, context })
}
/// Checks a class's Copy declaration once, at definition: under its declared
/// conditions every field must be Copy for every admissible type argument.
/// Each condition refines its parameter to a Copy witness with a fresh
/// identity, so the refined instance never aliases the unrefined one.
fn check_copy_declaration(
    declaration: &TypeDecl,
    copy: &CopyDecl,
    unrefined: &RecordTy,
    context: &SharedContext,
    next_witness: &mut usize,
) -> Result<(), Diagnostic> {
    let record = if copy.conditions.is_empty() {
        None
    } else {
        let arguments: Vec<_> = declaration
            .generics
            .iter()
            .enumerate()
            .map(|(index, p)| {
                let mut p = p.clone();
                if copy.conditions.contains(&index) {
                    p.bound = Bound::Copy;
                    p.id = *next_witness;
                    *next_witness += 1;
                }
                Ty::Record(crate::generics::parameter(&p))
            })
            .collect();
        Some(
            context
                .lock()
                .unwrap()
                .instantiate(&declaration.name, &arguments, copy.span)?,
        )
    };
    let record = record.as_deref().unwrap_or(unrefined);
    if let Some(field) = record.fields.iter().find(|f| !f.ty.copyable()) {
        return Err(Diagnostic::error(
            "E2017",
            copy.span,
            format!(
                "class '{}' cannot be Copy: field '{}' of type {} is not Copy under the declared conditions",
                declaration.name, field.name, field.ty
            ),
        ));
    }
    Ok(())
}

pub fn expand(ty: &mut Ty, aliases: &Aliases, span: Span) -> Result<(), Diagnostic> {
    aliases
        .context
        .lock()
        .unwrap()
        .expand(ty, &aliases.names, span)
}
pub fn construct(
    name: &str,
    args: &[Ty],
    aliases: &Aliases,
    span: Span,
) -> Result<Arc<RecordTy>, Diagnostic> {
    if let Some(record) = aliases.get(name) {
        if record.parameter.is_some() {
            return Err(Diagnostic::error(
                "E2013",
                span,
                "an opaque type parameter has no constructor or visible fields",
            ));
        }
        if args.is_empty() {
            return Ok(record.clone());
        }
        return Err(Diagnostic::error(
            "E2012",
            span,
            "non-generic struct constructor does not accept type arguments",
        ));
    }
    let mut context = aliases.context.lock().unwrap();
    if !context.declarations.get(name).is_some_and(data_declaration) {
        return Err(Diagnostic::error(
            "E1003",
            span,
            format!("'{name}' is not a struct constructor"),
        ));
    }
    context.instantiate(name, args, span)
}
pub fn substitute(
    ty: &Ty,
    map: &BTreeMap<usize, Ty>,
    context: &SharedContext,
    span: Span,
) -> Result<Ty, Diagnostic> {
    fn go(
        ty: &Ty,
        map: &BTreeMap<usize, Ty>,
        context: &SharedContext,
        span: Span,
        memo: &mut BTreeMap<usize, Arc<RecordTy>>,
    ) -> Result<Ty, Diagnostic> {
        Ok(match ty {
            Ty::Record(r) if r.parameter.is_some() => {
                map[&r.parameter.as_ref().unwrap().id].clone()
            }
            Ty::Record(r) => {
                if let Some(found) = memo.get(&r.id) {
                    return Ok(Ty::Record(found.clone()));
                }
                let mut fields = r.fields.clone();
                for field in &mut fields {
                    field.ty = go(&field.ty, map, context, span, memo)?;
                }
                let nominal = if let Some(n) = &r.nominal {
                    let args = n
                        .args
                        .iter()
                        .map(|a| go(a, map, context, span, memo))
                        .collect::<Result<Vec<_>, _>>()?;
                    Some(NominalIdentity {
                        name: n.name.clone(),
                        args,
                    })
                } else {
                    None
                };
                let record = context
                    .lock()
                    .unwrap()
                    .intern(&r.name, fields, nominal, r.is_union, span)?;
                memo.insert(r.id, record.clone());
                Ty::Record(record)
            }
            Ty::Option(t, c) => Ty::Option(Box::new(go(t, map, context, span, memo)?), *c),
            Ty::HeapSlot(t) => Ty::HeapSlot(Box::new(go(t, map, context, span, memo)?)),
            Ty::Owned(t) => Ty::Owned(Box::new(go(t, map, context, span, memo)?)),
            Ty::Vector(t, brand) => {
                let item = go(t, map, context, span, memo)?;
                crate::vector::validate(&item, span)?;
                Ty::Vector(Box::new(item), brand.clone())
            }
            Ty::Slice(t) => {
                let item = go(t, map, context, span, memo)?;
                crate::vector::validate_slice(&item, span, false)?;
                Ty::Slice(Box::new(item))
            }
            Ty::SliceMut(t) => {
                let item = go(t, map, context, span, memo)?;
                crate::vector::validate_slice(&item, span, true)?;
                Ty::SliceMut(Box::new(item))
            }
            Ty::SharedRef(t) => Ty::SharedRef(Box::new(go(t, map, context, span, memo)?)),
            Ty::MutRef(t) => Ty::MutRef(Box::new(go(t, map, context, span, memo)?)),
            Ty::Apply(_, _) => unreachable!("unexpanded type application"),
            _ => ty.clone(),
        })
    }
    go(ty, map, context, span, &mut BTreeMap::new())
}

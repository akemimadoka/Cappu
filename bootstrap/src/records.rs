//! Expand transparent struct aliases into shared canonical ordered shapes.
use crate::{layout::Layout, syntax::*, Diagnostic};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Arc,
};

pub type Aliases = BTreeMap<String, Arc<RecordTy>>;

struct Builder<'a> {
    declarations: &'a BTreeMap<String, TypeDecl>,
    aliases: Aliases,
    active: BTreeSet<String>,
    canonical: Vec<Arc<RecordTy>>,
}

pub fn depth(ty: &Ty) -> usize {
    match ty {
        Ty::Record(record) => record.depth,
        Ty::Option(inner, _) | Ty::SharedRef(inner) | Ty::MutRef(inner) => 1 + depth(inner),
        _ => 1,
    }
}

impl Builder<'_> {
    fn expand(&mut self, ty: &mut Ty, span: Span) -> Result<(), Diagnostic> {
        match ty {
            Ty::Option(inner, _) => self.expand(inner, span)?,
            Ty::Resource(name, caps) if self.declarations.contains_key(name) => {
                if !caps.is_empty() {
                    return Err(Diagnostic::unsupported(
                        span,
                        "capabilities on a structural alias are not implemented",
                    ));
                }
                *ty = Ty::Record(self.alias(name, span)?);
            }
            _ => {}
        }
        if depth(ty) > 128 {
            return Err(Diagnostic::unsupported(
                span,
                "expanded type depth limit exceeded",
            ));
        }
        Ok(())
    }
    fn alias(&mut self, name: &str, span: Span) -> Result<Arc<RecordTy>, Diagnostic> {
        if let Some(record) = self.aliases.get(name) {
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
        let mut fields = self.declarations[name].fields.clone();
        let mut projections = BTreeMap::new();
        for (index, field) in fields.iter_mut().enumerate() {
            self.expand(&mut field.ty, field.span)?;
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
        let layout = Layout::record(layouts).ok_or_else(|| {
            Diagnostic::unsupported(span, "record layout exceeds the target address space")
        })?;
        let shape_depth = 1 + fields.iter().map(|f| depth(&f.ty)).max().unwrap_or(0);
        if shape_depth > 128 {
            return Err(Diagnostic::unsupported(
                span,
                "expanded type depth limit exceeded",
            ));
        }
        let equivalent = self.canonical.iter().find(|candidate| {
            candidate.fields.len() == fields.len()
                && candidate.fields.iter().zip(&fields).all(|(a, b)| {
                    a.name == b.name && a.embedded == b.embedded && a.ty.same_shape(&b.ty)
                })
        });
        let record = if let Some(record) = equivalent {
            record.clone()
        } else {
            let record = Arc::new(RecordTy {
                parameter: None,
                id: self.canonical.len(),
                name: name.into(),
                copyable: fields.iter().all(|f| f.ty.copyable()),
                droppable: fields.iter().all(|f| f.ty.droppable()),
                has_linear: fields.iter().any(|f| f.ty.has_linear()),
                fields,
                projections,
                depth: shape_depth,
                layout,
            });
            self.canonical.push(record.clone());
            record
        };
        self.active.remove(name);
        self.aliases.insert(name.into(), record.clone());
        Ok(record)
    }
}

pub fn aliases(program: &Program) -> Result<Aliases, Diagnostic> {
    for declaration in &program.types {
        if declaration
            .fields
            .iter()
            .any(|field| field.ty.contains_reference())
        {
            return Err(Diagnostic::unsupported(
                declaration.span,
                "stored references require the later lifetime-aware record subset",
            ));
        }
    }
    let declarations = program
        .types
        .iter()
        .filter(|t| t.kind == DeclKind::Struct)
        .map(|t| (t.name.clone(), t.clone()))
        .collect();
    let mut builder = Builder {
        declarations: &declarations,
        aliases: BTreeMap::new(),
        active: BTreeSet::new(),
        canonical: Vec::new(),
    };
    for declaration in program.types.iter().filter(|t| t.kind == DeclKind::Struct) {
        builder.alias(&declaration.name, declaration.span)?;
    }
    Ok(builder.aliases)
}

pub fn expand(ty: &mut Ty, aliases: &Aliases, span: Span) -> Result<(), Diagnostic> {
    match ty {
        Ty::Option(inner, _) | Ty::SharedRef(inner) | Ty::MutRef(inner) => {
            expand(inner, aliases, span)?
        }
        Ty::Resource(name, caps) if aliases.contains_key(name) => {
            if !caps.is_empty() {
                return Err(Diagnostic::unsupported(
                    span,
                    "capabilities on a structural alias are not implemented",
                ));
            }
            *ty = Ty::Record(aliases[name].clone());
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

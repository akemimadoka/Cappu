//! Field permissions are checked at the source use or contract declaration.
use crate::{
    syntax::{Field, FieldVisibility, Ty},
    Diagnostic, Span,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Access {
    Read,
    Write,
    Move,
    PublicMutableReturn,
}

impl Access {
    pub fn from_write(write: bool) -> Self {
        if write {
            Self::Write
        } else {
            Self::Read
        }
    }
    pub fn from_move(moving: bool) -> Self {
        if moving {
            Self::Move
        } else {
            Self::Read
        }
    }
}

pub(crate) fn field(
    module_lines: &[usize],
    member: &Field,
    access: Access,
    span: Span,
) -> Result<(), Diagnostic> {
    if member.visibility == FieldVisibility::Public
        || (member.visibility == FieldVisibility::PublicRead && access == Access::Read)
    {
        return Ok(());
    }
    let module = |span: Span| module_lines.partition_point(|line| *line <= span.line);
    let owner = module(member.span);
    if (module_lines.is_empty() || owner != 0 && owner == module(span))
        && access != Access::PublicMutableReturn
    {
        return Ok(());
    }
    let message = if access == Access::PublicMutableReturn {
        format!(
            "public mutable borrow cannot expose protected field '{}'",
            member.name
        )
    } else if member.visibility == FieldVisibility::PublicRead {
        format!(
            "field '{}' is read-only outside its definition module",
            member.name
        )
    } else {
        format!(
            "field '{}' is private to its definition module",
            member.name
        )
    };
    Err(Diagnostic::error("E1012", span, message))
}

pub(crate) fn projection(
    module_lines: &[usize],
    mut ty: &Ty,
    path: &[usize],
    access: Access,
    span: Span,
) -> Result<(), Diagnostic> {
    for index in path {
        let Ty::Record(record) = ty else {
            unreachable!("resolved field path");
        };
        let member = &record.fields[*index];
        field(module_lines, member, access, span)?;
        if matches!(access, Access::Write | Access::PublicMutableReturn)
            && record
                .invariant
                .as_ref()
                .is_some_and(|rule| *index == rule.tag || *index == rule.payload)
        {
            return Err(Diagnostic::unsupported(
                span,
                "in-place writes to a tag invariant require checked reopening; replace the whole value",
            ));
        }
        ty = &member.ty;
    }
    Ok(())
}

pub(crate) fn has_private_field(ty: &Ty) -> bool {
    fn visit(ty: &Ty, seen: &mut std::collections::BTreeSet<usize>) -> bool {
        match ty {
            Ty::Record(record) if seen.insert(record.id) => record.fields.iter().any(|field| {
                field.visibility == FieldVisibility::Private || visit(&field.ty, seen)
            }),
            Ty::Option(inner, _) => visit(inner, seen),
            _ => false,
        }
    }
    visit(ty, &mut std::collections::BTreeSet::new())
}

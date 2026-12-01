//! Stage 0 vector operations and their checked element and result types.
use crate::{
    heap,
    syntax::{Cases, Span, Ty},
    Diagnostic, IntTy,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op {
    New,
    TryPush,
    Pop,
    Len,
    GetCopy,
}

impl Op {
    pub fn by_name(name: &str) -> Option<Self> {
        match name {
            "vec_new" => Some(Self::New),
            "vec_try_push" => Some(Self::TryPush),
            "vec_pop" => Some(Self::Pop),
            "vec_len" => Some(Self::Len),
            "vec_get_copy" => Some(Self::GetCopy),
            _ => None,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Self::New => "vec_new",
            Self::TryPush => "vec_try_push",
            Self::Pop => "vec_pop",
            Self::Len => "vec_len",
            Self::GetCopy => "vec_get_copy",
        }
    }

    pub fn arity(self) -> usize {
        match self {
            Self::New => 0,
            Self::TryPush | Self::GetCopy => 2,
            Self::Pop | Self::Len => 1,
        }
    }

    pub fn exclusive(self) -> bool {
        matches!(self, Self::TryPush | Self::Pop)
    }

    pub fn result(self, item: &Ty) -> Ty {
        match self {
            Self::New => Ty::Vector(Box::new(item.clone())),
            Self::TryPush | Self::Pop => Ty::Option(Box::new(item.clone()), Cases::BOTH),
            Self::Len => Ty::Int(IntTy::Usize),
            Self::GetCopy => item.clone(),
        }
    }
}

pub(crate) fn validate(item: &Ty, span: Span) -> Result<(), Diagnostic> {
    heap::validate_item(item, span)?;
    if !item.droppable() || item.has_linear() {
        return Err(Diagnostic::unsupported(
            span,
            "vector elements require a complete allow drop type in Stage 0",
        ));
    }
    Ok(())
}

pub(crate) fn reference_item(ty: &Ty) -> Option<&Ty> {
    match ty {
        Ty::SharedRef(inner) | Ty::MutRef(inner) => match inner.as_ref() {
            Ty::Vector(item) => Some(item),
            _ => None,
        },
        _ => None,
    }
}

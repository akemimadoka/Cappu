//! Layouts for the host-target C11 subset. Zero-sized fields have no C storage.
use crate::syntax::Ty;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Layout {
    pub size: usize,
    pub align: usize,
    pub offsets: Vec<usize>,
}

fn round(value: usize, align: usize) -> Option<usize> {
    value.checked_add(align - 1).map(|n| n / align * align)
}

impl Layout {
    pub fn scalar(size: usize, align: usize) -> Self {
        Self {
            size,
            align,
            offsets: Vec::new(),
        }
    }
    pub fn of(ty: &Ty) -> Option<Self> {
        match ty {
            Ty::Apply(_, _) | Ty::BrandArg(_) => unreachable!("unexpanded type application"),
            Ty::Unit | Ty::GlobalAlloc => Some(Self::scalar(0, 1)),
            Ty::Bool | Ty::Int(crate::IntTy::U8) => Some(Self::scalar(1, 1)),
            Ty::Int(crate::IntTy::I32 | crate::IntTy::U32) => Some(Self::scalar(4, 4)),
            Ty::Int(crate::IntTy::Usize)
            | Ty::HeapSlot(_)
            | Ty::Owned(_)
            | Ty::Resource(_, _)
            | Ty::Arena(_)
            | Ty::ArenaHandle(_)
            | Ty::SharedRef(_)
            | Ty::MutRef(_) => Some(Self::scalar(size_of::<usize>(), align_of::<usize>())),
            Ty::Vector(_, None) | Ty::Block => {
                Some(Self::scalar(3 * size_of::<usize>(), align_of::<usize>()))
            }
            Ty::Vector(_, Some(_)) => {
                Some(Self::scalar(4 * size_of::<usize>(), align_of::<usize>()))
            }
            Ty::Slice(_) | Ty::SliceMut(_) => {
                Some(Self::scalar(2 * size_of::<usize>(), align_of::<usize>()))
            }
            Ty::Record(record) => Some(record.layout.clone()),
            Ty::Option(inner, _) => {
                let inner = Self::of(inner)?;
                if inner.size == 0 {
                    return Some(Self::scalar(1, 1));
                }
                let payload = round(1, inner.align)?;
                Some(Self {
                    size: round(payload.checked_add(inner.size)?, inner.align)?,
                    align: inner.align,
                    offsets: vec![0, payload],
                })
            }
        }
    }
    pub fn union(fields: impl IntoIterator<Item = Layout>) -> Option<Self> {
        let mut result = Self::scalar(0, 1);
        for field in fields {
            result.align = result.align.max(field.align);
            result.size = result.size.max(field.size);
            result.offsets.push(0);
        }
        result.size = round(result.size, result.align)?;
        Some(result)
    }
    pub fn record(fields: impl IntoIterator<Item = Layout>) -> Option<Self> {
        let mut result = Self::scalar(0, 1);
        for field in fields {
            result.align = result.align.max(field.align);
            result.size = round(result.size, field.align)?;
            result.offsets.push(result.size);
            result.size = result.size.checked_add(field.size)?;
        }
        result.size = round(result.size, result.align)?;
        Some(result)
    }
}

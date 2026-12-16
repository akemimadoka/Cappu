//! Stage 0 vector operations and their checked element and result types.
use crate::{
    heap,
    syntax::{Cases, Span, Ty},
    Diagnostic, IntTy,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op {
    New,
    /// `vec_new_in::<T>(h: ArenaHandle<@r>) -> Vec<T, ArenaHandle<@r>>`.
    NewIn,
    TryPush,
    Pop,
    Len,
    GetCopy,
    SetCopy,
    AsSlice,
    SliceLen,
    SliceGet,
    SliceRange,
    /// `vec_as_mut_slice(&mut v) -> &mut [T]` (D057).
    AsMutSlice,
    /// `slice_as_slice(s) -> &[T]`: a shared reborrow of a slice.
    SliceAsSlice,
    SliceGetMut,
    SliceRangeMut,
    SliceSwap,
    /// `slice_split_at_mut(s, mid) -> { left: &mut [T], right: &mut [T] }`
    /// (D077): two disjoint exclusive halves; `mid > len` traps.
    SliceSplitMut,
    /// `vec_swap_remove(&mut v, i) -> T`: moves element `i` out (§2.3).
    SwapRemove,
    /// `vec_into_empty(v)`: consumes a vector proven empty (§2.3, L28).
    IntoEmpty,
    ReadInput,
    WriteOutput,
    SetExit,
    ArgCount,
    ArgRead,
    ReadFile,
    WriteFile,
    WriteStdout,
    WriteStderr,
    Mkdir,
    RemoveFile,
    Rename,
}

impl Op {
    pub fn by_name(name: &str) -> Option<Self> {
        match name {
            "vec_new" => Some(Self::New),
            "vec_new_in" => Some(Self::NewIn),
            "vec_try_push" => Some(Self::TryPush),
            "vec_pop" => Some(Self::Pop),
            "vec_len" => Some(Self::Len),
            "vec_get_copy" => Some(Self::GetCopy),
            "vec_set_copy" => Some(Self::SetCopy),
            "vec_as_slice" => Some(Self::AsSlice),
            "slice_len" => Some(Self::SliceLen),
            "slice_get" => Some(Self::SliceGet),
            "slice_subslice" => Some(Self::SliceRange),
            "vec_as_mut_slice" => Some(Self::AsMutSlice),
            "slice_as_slice" => Some(Self::SliceAsSlice),
            "slice_get_mut" => Some(Self::SliceGetMut),
            "slice_subslice_mut" => Some(Self::SliceRangeMut),
            "slice_swap" => Some(Self::SliceSwap),
            "slice_split_at_mut" => Some(Self::SliceSplitMut),
            "vec_swap_remove" => Some(Self::SwapRemove),
            "vec_into_empty" => Some(Self::IntoEmpty),
            "io_read_input" => Some(Self::ReadInput),
            "io_write_output" => Some(Self::WriteOutput),
            "io_set_exit" => Some(Self::SetExit),
            "io_arg_count" => Some(Self::ArgCount),
            "io_arg_read" => Some(Self::ArgRead),
            "io_read_file" => Some(Self::ReadFile),
            "io_write_file" => Some(Self::WriteFile),
            "io_write_stdout" => Some(Self::WriteStdout),
            "io_write_stderr" => Some(Self::WriteStderr),
            "io_mkdir" => Some(Self::Mkdir),
            "io_remove_file" => Some(Self::RemoveFile),
            "io_rename" => Some(Self::Rename),
            _ => None,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Self::New => "vec_new",
            Self::NewIn => "vec_new_in",
            Self::TryPush => "vec_try_push",
            Self::Pop => "vec_pop",
            Self::Len => "vec_len",
            Self::GetCopy => "vec_get_copy",
            Self::SetCopy => "vec_set_copy",
            Self::AsSlice => "vec_as_slice",
            Self::SliceLen => "slice_len",
            Self::SliceGet => "slice_get",
            Self::SliceRange => "slice_subslice",
            Self::AsMutSlice => "vec_as_mut_slice",
            Self::SliceAsSlice => "slice_as_slice",
            Self::SliceGetMut => "slice_get_mut",
            Self::SliceRangeMut => "slice_subslice_mut",
            Self::SliceSwap => "slice_swap",
            Self::SliceSplitMut => "slice_split_at_mut",
            Self::SwapRemove => "vec_swap_remove",
            Self::IntoEmpty => "vec_into_empty",
            Self::ReadInput => "io_read_input",
            Self::WriteOutput => "io_write_output",
            Self::SetExit => "io_set_exit",
            Self::ArgCount => "io_arg_count",
            Self::ArgRead => "io_arg_read",
            Self::ReadFile => "io_read_file",
            Self::WriteFile => "io_write_file",
            Self::WriteStdout => "io_write_stdout",
            Self::WriteStderr => "io_write_stderr",
            Self::Mkdir => "io_mkdir",
            Self::RemoveFile => "io_remove_file",
            Self::Rename => "io_rename",
        }
    }

    pub fn arity(self) -> usize {
        match self {
            Self::New | Self::ArgCount => 0,
            Self::TryPush
            | Self::GetCopy
            | Self::SliceGet
            | Self::SliceGetMut
            | Self::SliceSplitMut
            | Self::SwapRemove
            | Self::ArgRead
            | Self::ReadFile
            | Self::WriteFile
            | Self::Rename => 2,
            Self::SetCopy | Self::SliceRange | Self::SliceRangeMut | Self::SliceSwap => 3,
            Self::Pop
            | Self::Len
            | Self::AsSlice
            | Self::AsMutSlice
            | Self::SliceAsSlice
            | Self::SliceLen
            | Self::ReadInput
            | Self::WriteOutput
            | Self::WriteStdout
            | Self::WriteStderr
            | Self::Mkdir
            | Self::RemoveFile
            | Self::SetExit
            | Self::IntoEmpty
            | Self::NewIn => 1,
        }
    }

    pub fn exclusive(self) -> bool {
        matches!(
            self,
            Self::TryPush
                | Self::Pop
                | Self::SwapRemove
                | Self::SetCopy
                | Self::AsMutSlice
                | Self::ReadInput
                | Self::ArgRead
                | Self::ReadFile
        )
    }

    /// Operations whose first argument is a slice rather than a reference to
    /// the vector itself.
    pub fn on_slice(self) -> bool {
        matches!(
            self,
            Self::SliceLen
                | Self::SliceGet
                | Self::SliceRange
                | Self::SliceAsSlice
                | Self::SliceGetMut
                | Self::SliceRangeMut
                | Self::SliceSwap
                | Self::SliceSplitMut
        )
    }

    /// Slice operations that exclusively reborrow an `&mut [T]` operand.
    pub fn on_mut_slice(self) -> bool {
        matches!(
            self,
            Self::SliceGetMut | Self::SliceRangeMut | Self::SliceSwap | Self::SliceSplitMut
        )
    }

    /// The result type; [`Op::SliceSplitMut`] needs [`split_result`].
    pub fn result(self, item: &Ty) -> Ty {
        match self {
            Self::SliceSplitMut => unreachable!("split results are interned records"),
            Self::New => Ty::Vector(Box::new(item.clone()), None),
            // The checker adds the region brand from the handle argument.
            Self::NewIn => Ty::Vector(Box::new(item.clone()), None),
            Self::TryPush | Self::Pop => Ty::Option(Box::new(item.clone()), Cases::BOTH),
            Self::Len => Ty::Int(IntTy::Usize),
            Self::GetCopy | Self::SwapRemove => item.clone(),
            Self::AsSlice | Self::SliceRange | Self::SliceAsSlice => {
                Ty::Slice(Box::new(item.clone()))
            }
            Self::AsMutSlice | Self::SliceRangeMut => Ty::SliceMut(Box::new(item.clone())),
            Self::SliceGetMut => Ty::MutRef(Box::new(item.clone())),
            Self::SliceLen => Ty::Int(IntTy::Usize),
            Self::SliceGet => Ty::SharedRef(Box::new(item.clone())),
            Self::ReadInput
            | Self::WriteOutput
            | Self::ArgRead
            | Self::ReadFile
            | Self::WriteFile
            | Self::WriteStdout
            | Self::WriteStderr
            | Self::Mkdir
            | Self::RemoveFile
            | Self::Rename => Ty::Int(IntTy::U8),
            Self::ArgCount => Ty::Int(IntTy::Usize),
            Self::SetCopy | Self::SetExit | Self::SliceSwap | Self::IntoEmpty => Ty::Unit,
        }
    }
}

/// The transparent record `{ left: &mut [T], right: &mut [T] }`, interned
/// structurally so that it is the same type as any alias of that shape.
pub(crate) fn split_result(
    item: &Ty,
    context: &crate::records::SharedContext,
    span: Span,
) -> Result<Ty, Diagnostic> {
    let half = |name: &str| crate::syntax::Field {
        visibility: crate::syntax::FieldVisibility::Public,
        name: name.into(),
        ty: Ty::SliceMut(Box::new(item.clone())),
        embedded: false,
        span,
    };
    let name = format!("{{ left: &mut [{item}], right: &mut [{item}] }}");
    let record = context.lock().unwrap().intern(
        &name,
        vec![half("left"), half("right")],
        None,
        false,
        span,
    )?;
    Ok(Ty::Record(record))
}

/// A vector owns its elements like `Owned<T>` owns its payload, so linear
/// elements are admitted: they move in and out only by value (§2.3, B5).
pub(crate) fn validate(item: &Ty, span: Span) -> Result<(), Diagnostic> {
    heap::validate_item(item, span)
}

/// Slices and element views borrow elements in place. Any vector element may
/// be viewed through `&[T]` or `&mut [T]`: a shared view cannot consume an
/// element or change its capabilities, and an exclusive element view is a
/// fixed-element-type place whose calls keep the element's type on every
/// exit (L21). Affine elements without `allow drop` still lack a complete
/// exchange interface.
pub(crate) fn validate_slice(item: &Ty, span: Span, exclusive: bool) -> Result<(), Diagnostic> {
    validate(item, span)?;
    if exclusive && !item.droppable() && !item.has_linear() {
        return Err(Diagnostic::unsupported(
            span,
            "slice elements require a complete allow drop type in Stage 0",
        ));
    }
    Ok(())
}

/// The element type named by an operation's first argument.
pub(crate) fn operand_item(op: Op, ty: &Ty) -> Option<&Ty> {
    if op == Op::IntoEmpty {
        return match ty {
            Ty::Vector(item, _) => Some(item),
            _ => None,
        };
    }
    match (op.on_slice(), ty) {
        // Shared operations also read through a fresh `&mut [T]` operand,
        // which the checker reborrows as `&[T]` (D057).
        (true, Ty::SliceMut(item)) => Some(item),
        (true, Ty::Slice(item)) if !op.on_mut_slice() => Some(item),
        (true, _) => None,
        (false, ty) => reference_item(ty),
    }
}

/// The vector type behind a reference operand.
pub(crate) fn reference_vector(ty: &Ty) -> Option<&Ty> {
    match ty {
        Ty::SharedRef(inner) | Ty::MutRef(inner) => Some(inner.as_ref()),
        _ => None,
    }
}

pub(crate) fn reference_item(ty: &Ty) -> Option<&Ty> {
    match ty {
        Ty::SharedRef(inner) | Ty::MutRef(inner) => match inner.as_ref() {
            Ty::Vector(item, _) => Some(item),
            _ => None,
        },
        _ => None,
    }
}

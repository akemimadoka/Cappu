//! Bootstrap contracts for typed heap storage and its allocation boundary.
use crate::{
    syntax::{Cases, Span, Ty},
    Diagnostic,
};
use std::collections::BTreeSet;

pub(crate) fn reserve_type(item: &Ty) -> Ty {
    Ty::Option(Box::new(Ty::HeapSlot(Box::new(item.clone()))), Cases::BOTH)
}

pub(crate) fn validate_item(item: &Ty, span: Span) -> Result<(), Diagnostic> {
    if item.contains_reference() {
        return Err(Diagnostic::unsupported(
            span,
            "heap payload types containing references need heap lifetime rules",
        ));
    }
    Ok(())
}

pub(crate) fn owns_heap(ty: &Ty) -> bool {
    fn contains_owner(ty: &Ty, visited: &mut BTreeSet<usize>) -> bool {
        match ty {
            Ty::HeapSlot(_) | Ty::Owned(_) => true,
            Ty::Option(inner, _) => contains_owner(inner, visited),
            Ty::Record(record) if visited.insert(record.id) => {
                record.fields.iter().any(|f| contains_owner(&f.ty, visited))
            }
            _ => false,
        }
    }
    contains_owner(ty, &mut BTreeSet::new())
}

/// An entry result is rendered and the execution context then ends. A live
/// heap owner cannot be transferred through that observation-only interface.
pub(crate) fn check_entry_result(ty: &Ty, span: Span) -> Result<(), Diagnostic> {
    if crate::records::contains_untagged_union(ty) {
        return Err(Diagnostic::runtime(
            "E4001",
            span,
            "entry result cannot display an untagged union without an active-member contract",
        ));
    }
    if owns_heap(ty) {
        return Err(Diagnostic::runtime(
            "E4001",
            span,
            "entry result cannot transfer a private heap owner",
        ));
    }
    Ok(())
}

/// The interpreter owns actual backing storage without reading uninitialized
/// bytes. Dropping this allocation on VM termination is host teardown. Only a
/// language cleanup action records a release event.
pub(crate) struct Allocation {
    ptr: std::ptr::NonNull<u8>,
    layout: std::alloc::Layout,
}

impl Allocation {
    pub(crate) fn reserve(layout: &crate::layout::Layout) -> Option<Self> {
        debug_assert_ne!(layout.size, 0);
        let layout = std::alloc::Layout::from_size_align(layout.size, layout.align).ok()?;
        // SAFETY: the checked layout has nonzero size. The returned allocation
        // is owned only by this guard and remains uninitialized.
        let ptr = std::ptr::NonNull::new(unsafe { std::alloc::alloc(layout) })?;
        Some(Self { ptr, layout })
    }
}

impl Drop for Allocation {
    fn drop(&mut self) {
        // SAFETY: this guard is the sole owner and deallocates exactly once
        // with the same layout used to allocate.
        unsafe { std::alloc::dealloc(self.ptr.as_ptr(), self.layout) };
    }
}

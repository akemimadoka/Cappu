//! Stage 0 built-in allocator handle (`Global`) and linear `Block<Global>` primitives (D056 / §3.7).
use crate::{
    syntax::{Cases, Ty},
    IntTy,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op {
    Global,
    LayoutValid,
    BlockAlloc,
    BlockTryGrow,
    BlockDealloc,
    BlockSize,
    BlockAlign,
    /// `arena_new() -> Arena<@fresh>` (D056 unit 2a).
    ArenaNew,
    /// `arena_reset(Arena<@r>) -> Arena<@fresh>`: consumes the old identity.
    ArenaReset,
    /// `arena_handle(&Arena<@r>) -> ArenaHandle<@r>` (D056 unit 2b).
    ArenaHandle,
}

impl Op {
    pub fn by_name(name: &str) -> Option<Self> {
        match name {
            "alloc_global" => Some(Self::Global),
            "block_layout_valid" => Some(Self::LayoutValid),
            "block_alloc" => Some(Self::BlockAlloc),
            "block_try_grow" => Some(Self::BlockTryGrow),
            "block_dealloc" => Some(Self::BlockDealloc),
            "block_size" => Some(Self::BlockSize),
            "block_align" => Some(Self::BlockAlign),
            "arena_new" => Some(Self::ArenaNew),
            "arena_reset" => Some(Self::ArenaReset),
            "arena_handle" => Some(Self::ArenaHandle),
            _ => None,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Self::Global => "alloc_global",
            Self::LayoutValid => "block_layout_valid",
            Self::BlockAlloc => "block_alloc",
            Self::BlockTryGrow => "block_try_grow",
            Self::BlockDealloc => "block_dealloc",
            Self::BlockSize => "block_size",
            Self::BlockAlign => "block_align",
            Self::ArenaNew => "arena_new",
            Self::ArenaReset => "arena_reset",
            Self::ArenaHandle => "arena_handle",
        }
    }

    pub fn arity(self) -> usize {
        match self {
            Self::Global | Self::ArenaNew => 0,
            Self::BlockDealloc
            | Self::BlockSize
            | Self::BlockAlign
            | Self::ArenaReset
            | Self::ArenaHandle => 1,
            Self::LayoutValid => 2,
            Self::BlockAlloc | Self::BlockTryGrow => 3,
        }
    }

    /// The result type. A region constructor opens a fresh brand named by
    /// its source site, so one site always yields the same static identity.
    pub fn result(self, site: crate::syntax::Span) -> Ty {
        match self {
            // The checker takes the brand from the borrowed arena.
            Self::ArenaHandle => Ty::Unit,
            Self::ArenaNew | Self::ArenaReset => Ty::Arena(crate::syntax::Brand::Fresh {
                line: site.line,
                column: site.column,
            }),
            Self::Global => Ty::GlobalAlloc,
            Self::LayoutValid => Ty::Bool,
            Self::BlockAlloc => Ty::Option(Box::new(Ty::Block), Cases::BOTH),
            Self::BlockTryGrow => Ty::Int(IntTy::U8),
            Self::BlockDealloc => Ty::Unit,
            Self::BlockSize | Self::BlockAlign => Ty::Int(IntTy::Usize),
        }
    }
}

/// D056 / §3.7 layout validity: `align` is a power of two >= 1, and rounding
/// `size` up to a multiple of `align` does not overflow `isize::MAX`.
pub fn layout_valid(size: usize, align: usize) -> bool {
    align >= 1 && align.is_power_of_two() && size <= (isize::MAX as usize).saturating_sub(align - 1)
}

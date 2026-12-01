//! Checked integer operations shared by the interpreter and type checker.
use crate::{Diagnostic, Span};

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum IntTy {
    I32,
    U8,
    U32,
    Usize,
}

impl IntTy {
    pub(crate) fn from_name(name: &str) -> Option<Self> {
        match name {
            "i32" => Some(Self::I32),
            "u8" => Some(Self::U8),
            "u32" => Some(Self::U32),
            "usize" => Some(Self::Usize),
            _ => None,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Self::I32 => "i32",
            Self::U8 => "u8",
            Self::U32 => "u32",
            Self::Usize => "usize",
        }
    }
    pub fn bounds(self) -> (i128, i128) {
        match self {
            Self::I32 => (i32::MIN.into(), i32::MAX.into()),
            Self::U8 => (0, u8::MAX.into()),
            Self::U32 => (0, u32::MAX.into()),
            Self::Usize => (0, usize::MAX as i128),
        }
    }
    pub fn contains(self, value: i128) -> bool {
        let (min, max) = self.bounds();
        (min..=max).contains(&value)
    }
}

impl std::fmt::Display for IntTy {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.name())
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BinaryOp {
    Add,
    Sub,
    Mul,
    Div,
    Rem,
    Eq,
    Ne,
    Lt,
    Le,
    Gt,
    Ge,
    And,
    Or,
}

impl BinaryOp {
    pub fn text(self) -> &'static str {
        match self {
            Self::Add => "+",
            Self::Sub => "-",
            Self::Mul => "*",
            Self::Div => "/",
            Self::Rem => "%",
            Self::Eq => "==",
            Self::Ne => "!=",
            Self::Lt => "<",
            Self::Le => "<=",
            Self::Gt => ">",
            Self::Ge => ">=",
            Self::And => "&&",
            Self::Or => "||",
        }
    }
    pub fn comparison(self) -> bool {
        matches!(
            self,
            Self::Eq | Self::Ne | Self::Lt | Self::Le | Self::Gt | Self::Ge
        )
    }
    pub fn logical(self) -> bool {
        matches!(self, Self::And | Self::Or)
    }
    pub fn integer(self, kind: IntTy, a: i128, b: i128, span: Span) -> Result<i128, Diagnostic> {
        let result = match self {
            Self::Add => a.checked_add(b),
            Self::Sub => a.checked_sub(b),
            Self::Mul => a.checked_mul(b),
            Self::Div | Self::Rem
                if b == 0 || (kind == IntTy::I32 && a == i32::MIN as i128 && b == -1) =>
            {
                None
            }
            Self::Div => a.checked_div(b),
            Self::Rem => a.checked_rem(b),
            _ => unreachable!("integer arithmetic operation"),
        };
        result
            .filter(|v| kind.contains(*v))
            .ok_or_else(|| trap(span))
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum UnaryOp {
    Neg,
    Not,
    Cast(IntTy),
}

pub(crate) fn trap(span: Span) -> Diagnostic {
    Diagnostic::runtime(
        "E4010",
        span,
        "integer operation is outside its defined domain",
    )
}

//! Experimental Cappu M0 frontend. The source-to-core translation is not proven.

mod c11;
mod check;
mod coq;
mod ir;
pub mod native;
mod resolve;
pub mod runtime;
mod scalar;
mod syntax;

pub use coq::emit_coq;
pub use ir::CheckedProgram;
pub use scalar::IntTy;
pub use syntax::Span;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Category {
    InvalidProgram,
    Unsupported,
    Runtime,
    Build,
}

#[derive(Clone, Debug)]
pub struct Diagnostic {
    pub category: Category,
    pub code: &'static str,
    pub span: Span,
    pub message: String,
}

impl Diagnostic {
    pub(crate) fn build(message: impl Into<String>) -> Self {
        Self {
            category: Category::Build,
            code: "E5001",
            span: Span::default(),
            message: message.into(),
        }
    }

    pub(crate) fn error(code: &'static str, span: Span, message: impl Into<String>) -> Self {
        Self {
            category: Category::InvalidProgram,
            code,
            span,
            message: message.into(),
        }
    }

    pub(crate) fn unsupported(span: Span, message: impl Into<String>) -> Self {
        Self {
            category: Category::Unsupported,
            code: "E0002",
            span,
            message: message.into(),
        }
    }

    pub(crate) fn runtime(code: &'static str, span: Span, message: impl Into<String>) -> Self {
        Self {
            category: Category::Runtime,
            code,
            span,
            message: message.into(),
        }
    }
}

pub fn compile(source: &str) -> Result<CheckedProgram, Diagnostic> {
    let mut program = syntax::parse(source)?;
    resolve::resolve(&mut program)?;
    check::check(&mut program)?;
    Ok(CheckedProgram { program })
}

//! Experimental Cappu M0 frontend. The source-to-core translation is not proven.

mod borrow;
mod c11;
mod c11_types;
mod check;
mod compiler_stack;
mod coq;
mod coq_calls;
mod destruction;
mod generics;
mod heap;
mod ir;
mod layout;
mod liveness;
pub mod native;
mod ownership;
mod records;
mod resolve;
pub mod runtime;
mod scalar;
mod syntax;
mod value_info;

pub use coq::emit_coq;
pub use coq_calls::emit_call_coq;
pub use ir::CheckedProgram;
pub use ownership::Step as Projection;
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
    compiler_stack::run(|| compile_inner(source))
}

fn compile_inner(source: &str) -> Result<CheckedProgram, Diagnostic> {
    let mut program = syntax::parse(source)?;
    resolve::resolve(&mut program)?;
    check::check(&mut program)?;
    let mut destructors = Default::default();
    if program
        .functions
        .iter()
        .any(|f| !f.generics.is_empty() || f.destructor.is_some())
    {
        destructors = generics::monomorphize(&mut program)?;
        check::check(&mut program)?;
    }
    let cleanup_locals = program
        .functions
        .iter()
        .map(destruction::local_types)
        .collect();
    Ok(CheckedProgram {
        program,
        destructors,
        cleanup_locals,
    })
}

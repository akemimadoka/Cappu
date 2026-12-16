//! Experimental Cappu M0 frontend. The source-to-core translation is not proven.

mod alloc;
mod borrow;
mod c11;
mod c11_types;
mod check;
mod compiler_stack;
mod coq;
mod coq_calls;
mod destruction;
pub mod diagnostics_json;
mod generics;
mod heap;
mod hoist;
pub mod interface;
mod ir;
mod layout;
mod liveness;
pub mod native;
mod ownership;
pub mod project;
mod records;
mod resolve;
pub mod runtime;
mod scalar;
mod syntax;
mod tagged;
mod trust;
mod value_info;
mod vector;
mod visibility;
mod writes;

pub use coq::emit_coq;
pub use coq_calls::{emit_agg_call_coq, emit_call_coq};
pub use ir::CheckedProgram;
pub use ownership::Step as Projection;
pub use scalar::IntTy;
pub use syntax::Span;
#[doc(hidden)]
pub use syntax::{match_statement_ends, shape_declarations, ShapeDecl};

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
    check_program(syntax::parse(source)?, None)
}

fn check_program(
    mut program: syntax::Program,
    scopes: Option<&project::Scopes>,
) -> Result<CheckedProgram, Diagnostic> {
    resolve::resolve_with_scopes(&mut program, scopes)?;
    trust::check(&program, scopes.is_some())?;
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
    writes::check(&program)?;
    let cleanup_locals = program
        .functions
        .iter()
        .map(destruction::local_types)
        .collect();
    Ok(CheckedProgram {
        program,
        destructors,
        cleanup_locals,
        source_map: Vec::new(),
        project_entries: None,
    })
}

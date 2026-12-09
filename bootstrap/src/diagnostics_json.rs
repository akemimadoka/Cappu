//! Versioned machine-readable JSON diagnostics for `cappu check --format json` (Issue #64 T1).

use crate::{Category, Diagnostic, Span};
use std::path::Path;

pub const SCHEMA_VERSION: u32 = 1;

/// Normalize a path string for machine-readable output by stripping Windows
/// verbatim prefixes (`\\?\C:\...` -> `C:\...`, `\\?\UNC\server\share` -> `\\server\share`).
pub fn display_path(path: &Path) -> String {
    strip_windows_verbatim(&path.to_string_lossy())
}

pub fn strip_windows_verbatim(path: &str) -> String {
    if let Some(rest) = path.strip_prefix(r"\\?\UNC\") {
        return format!(r"\\{rest}");
    }
    if let Some(rest) = path.strip_prefix(r"\\?\") {
        let bytes = rest.as_bytes();
        if bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' {
            return rest.to_owned();
        }
    }
    path.to_owned()
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CheckMode {
    File,
    Project,
}

impl CheckMode {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::File => "file",
            Self::Project => "project",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReportCategory {
    Ok,
    InvalidProgram,
    Unsupported,
    Runtime,
    Build,
    Io,
}

impl ReportCategory {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Ok => "ok",
            Self::InvalidProgram => "invalid_program",
            Self::Unsupported => "unsupported",
            Self::Runtime => "runtime",
            Self::Build => "build",
            Self::Io => "io",
        }
    }

    pub fn exit_code(self) -> u8 {
        match self {
            Self::Ok => 0,
            Self::InvalidProgram => 1,
            Self::Unsupported => 2,
            Self::Runtime => 3,
            Self::Build | Self::Io => 4,
        }
    }
}

impl From<Category> for ReportCategory {
    fn from(value: Category) -> Self {
        match value {
            Category::InvalidProgram => Self::InvalidProgram,
            Category::Unsupported => Self::Unsupported,
            Category::Runtime => Self::Runtime,
            Category::Build => Self::Build,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct JsonSpan {
    pub byte_start: usize,
    pub byte_end: Option<usize>,
    pub line: usize,
    pub column: usize,
}

impl From<Span> for JsonSpan {
    fn from(span: Span) -> Self {
        Self {
            byte_start: span.offset,
            byte_end: None,
            line: span.line,
            column: span.column,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JsonDiagnostic {
    pub severity: &'static str,
    pub category: ReportCategory,
    pub code: &'static str,
    pub message: String,
    pub file: String,
    pub span: Option<JsonSpan>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct CheckSummary {
    pub functions: usize,
    pub modules: usize,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CheckReport {
    pub schema_version: u32,
    pub mode: CheckMode,
    pub input: String,
    pub status: &'static str,
    pub category: ReportCategory,
    pub exit_code: u8,
    pub summary: Option<CheckSummary>,
    pub diagnostics: Vec<JsonDiagnostic>,
}

impl CheckReport {
    pub fn ok(mode: CheckMode, input: impl Into<String>, functions: usize, modules: usize) -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            mode,
            input: input.into(),
            status: "ok",
            category: ReportCategory::Ok,
            exit_code: ReportCategory::Ok.exit_code(),
            summary: Some(CheckSummary { functions, modules }),
            diagnostics: Vec::new(),
        }
    }

    pub fn from_diagnostic(
        mode: CheckMode,
        input: impl Into<String>,
        file: impl Into<String>,
        diagnostic: &Diagnostic,
    ) -> Self {
        let category = ReportCategory::from(diagnostic.category);
        let has_span = diagnostic.category != Category::Build;
        Self {
            schema_version: SCHEMA_VERSION,
            mode,
            input: input.into(),
            status: "error",
            category,
            exit_code: category.exit_code(),
            summary: None,
            diagnostics: vec![JsonDiagnostic {
                severity: "error",
                category,
                code: diagnostic.code,
                message: diagnostic.message.clone(),
                file: file.into(),
                span: has_span.then(|| JsonSpan::from(diagnostic.span)),
            }],
        }
    }

    pub fn io_error(
        mode: CheckMode,
        input: impl Into<String>,
        file: impl Into<String>,
        message: impl Into<String>,
    ) -> Self {
        let category = ReportCategory::Io;
        Self {
            schema_version: SCHEMA_VERSION,
            mode,
            input: input.into(),
            status: "error",
            category,
            exit_code: category.exit_code(),
            summary: None,
            diagnostics: vec![JsonDiagnostic {
                severity: "error",
                category,
                code: "E5002",
                message: message.into(),
                file: file.into(),
                span: None,
            }],
        }
    }

    pub fn to_json(&self) -> String {
        let summary = match self.summary {
            Some(summary) => format!(
                "{{\"functions\":{},\"modules\":{}}}",
                summary.functions, summary.modules
            ),
            None => "null".to_owned(),
        };
        let diagnostics = self
            .diagnostics
            .iter()
            .map(render_diagnostic)
            .collect::<Vec<_>>()
            .join(",");
        format!(
            "{{\"schema_version\":{},\"command\":\"check\",\"mode\":{},\"input\":{},\"status\":{},\"category\":{},\"exit_code\":{},\"summary\":{},\"diagnostics\":[{}]}}",
            self.schema_version,
            quote_json(self.mode.as_str()),
            quote_json(&self.input),
            quote_json(self.status),
            quote_json(self.category.as_str()),
            self.exit_code,
            summary,
            diagnostics,
        )
    }
}

fn render_diagnostic(item: &JsonDiagnostic) -> String {
    let span = match item.span {
        Some(span) => {
            let byte_end = match span.byte_end {
                Some(end) => end.to_string(),
                None => "null".to_owned(),
            };
            format!(
                "{{\"byte_start\":{},\"byte_end\":{},\"line\":{},\"column\":{}}}",
                span.byte_start, byte_end, span.line, span.column
            )
        }
        None => "null".to_owned(),
    };
    format!(
        "{{\"severity\":{},\"category\":{},\"code\":{},\"message\":{},\"file\":{},\"span\":{}}}",
        quote_json(item.severity),
        quote_json(item.category.as_str()),
        quote_json(item.code),
        quote_json(&item.message),
        quote_json(&item.file),
        span,
    )
}

fn quote_json(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 2);
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                use std::fmt::Write;
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

#[cfg(test)]
mod tests {
    use super::strip_windows_verbatim;

    #[test]
    fn strips_windows_verbatim_prefixes() {
        assert_eq!(
            strip_windows_verbatim(r"\\?\G:\Projects\Cappu\cappu.toml"),
            r"G:\Projects\Cappu\cappu.toml"
        );
        assert_eq!(
            strip_windows_verbatim(r"\\?\UNC\server\share\main.cappu"),
            r"\\server\share\main.cappu"
        );
        assert_eq!(
            strip_windows_verbatim("/tmp/cappu/main.cappu"),
            "/tmp/cappu/main.cappu"
        );
        assert_eq!(
            strip_windows_verbatim(r"\\?\Volume{1234}\file.cappu"),
            r"\\?\Volume{1234}\file.cappu"
        );
    }
}

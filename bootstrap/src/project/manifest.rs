//! The Stage 0 project manifest uses path-valued entries in two TOML tables.
//! Without `[modules]`, the package's modules come from its source root
//! (v0.4.34 / D070), given by `[package] source` or `src` by default.
use crate::{Diagnostic, Span};
use std::collections::BTreeMap;

#[derive(Default)]
pub(crate) struct Manifest {
    pub modules: BTreeMap<String, (String, Span)>,
    pub dependencies: BTreeMap<String, (String, Span)>,
    /// The source root to discover modules from; `None` with `[modules]`.
    pub source: Option<(String, Span)>,
}

pub(crate) fn identifier(name: &str) -> bool {
    let mut bytes = name.bytes();
    name != "_"
        && bytes
            .next()
            .is_some_and(|b| b == b'_' || b.is_ascii_alphabetic())
        && bytes.all(|b| b == b'_' || b.is_ascii_alphanumeric())
}

fn quoted(input: &str) -> Result<(String, &str), &'static str> {
    let quote = input.chars().next().ok_or("expected a quoted path")?;
    if !matches!(quote, '"' | '\'') {
        return Err("expected a quoted path");
    }
    let mut output = String::new();
    let mut chars = input[1..].char_indices();
    while let Some((index, ch)) = chars.next() {
        match ch {
            ch if ch == quote => return Ok((output, &input[index + 2..])),
            '\\' if quote == '"' => match chars.next() {
                Some((_, ch @ ('\\' | '"'))) => output.push(ch),
                _ => return Err("only double quote and backslash escapes are supported"),
            },
            ch if ch.is_control() => return Err("control character in a manifest string"),
            ch => output.push(ch),
        }
    }
    Err("unterminated manifest string")
}

fn entry(input: &str) -> Result<(String, String), &'static str> {
    let (name, rest) = if input.starts_with(['"', '\'']) {
        quoted(input)?
    } else {
        let (name, _) = input.split_once('=').ok_or("expected name = path")?;
        if !identifier(name.trim_end()) {
            return Err("bare manifest keys require a single identifier");
        }
        (name.trim_end().to_owned(), &input[name.len()..])
    };
    let rest = rest.trim_start().strip_prefix('=').ok_or("expected '='")?;
    let (value, rest) = quoted(rest.trim_start())?;
    if !rest.trim_start().is_empty() && !rest.trim_start().starts_with('#') {
        return Err("unexpected text after manifest value");
    }
    if value.is_empty() {
        return Err("empty manifest value");
    }
    Ok((name, value))
}

pub(crate) fn parse(source: &str) -> Result<Manifest, Diagnostic> {
    let mut output = Manifest::default();
    let mut table = "";
    let mut tables = std::collections::BTreeSet::new();
    let mut package_name = false;
    let mut root_source = None;
    let mut line_start = 0usize;
    let mut line_number = 0usize;
    while line_start < source.len() {
        line_number += 1;
        let rest = &source[line_start..];
        let (raw_line, next_start) = match rest.find('\n') {
            Some(pos) => (&rest[..pos], line_start + pos + 1),
            None => (rest, source.len()),
        };
        let line = raw_line.strip_suffix('\r').unwrap_or(raw_line);
        let indent = line.len() - line.trim_start().len();
        let span = Span {
            offset: line_start + indent,
            line: line_number,
            column: 1 + indent,
        };
        line_start = next_start;
        let invalid = |message| Diagnostic::error("E1010", span, message);
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if line.starts_with('[') {
            let header = line.split_once('#').map_or(line, |(value, _)| value).trim();
            table = match header {
                "[modules]" => "modules",
                "[dependencies]" => "dependencies",
                "[package]" => "package",
                _ => {
                    return Err(Diagnostic::unsupported(
                        span,
                        "unsupported project manifest table",
                    ))
                }
            };
            if !tables.insert(table) {
                return Err(invalid("duplicate project manifest table"));
            }
            continue;
        }
        let (name, path) = entry(line).map_err(invalid)?;
        let previous = match table {
            "modules" if name.split("::").all(identifier) => {
                output.modules.insert(name, (path, span))
            }
            "dependencies" if identifier(&name) && name != "root" => {
                output.dependencies.insert(name, (path, span))
            }
            "package" if name == "name" && !package_name => {
                // A display label has no bearing on package identity.
                package_name = true;
                None
            }
            "package" if name == "source" && root_source.is_none() => {
                if !source_root(&path) {
                    return Err(invalid(
                        "package source must be \".\" or a relative directory of '/'-separated names",
                    ));
                }
                root_source = Some((path, span));
                None
            }
            _ => return Err(invalid("invalid or misplaced project manifest key")),
        };
        if previous.is_some() {
            return Err(invalid("duplicate module path or dependency alias"));
        }
    }
    if !tables.contains("modules") {
        output.source = Some(root_source.unwrap_or_else(|| ("src".to_owned(), Span::default())));
    } else if let Some((_, span)) = root_source {
        return Err(Diagnostic::error(
            "E1010",
            span,
            "a manifest with [modules] cannot also set the package source",
        ));
    } else if output.modules.is_empty() {
        return Err(Diagnostic::error(
            "E1010",
            Span::default(),
            "project manifest needs a module",
        ));
    }
    Ok(output)
}

/// `.` or non-empty `/`-separated segments other than `.` and `..`. A
/// backslash or a drive prefix would split or root the path differently by
/// platform, so neither may appear in a segment.
fn source_root(path: &str) -> bool {
    path == "."
        || path.split('/').all(|segment| {
            !matches!(segment, "" | "." | "..")
                && !segment.contains(['\\', ':'])
                && matches!(
                    std::path::Path::new(segment)
                        .components()
                        .collect::<Vec<_>>()[..],
                    [std::path::Component::Normal(_)]
                )
        })
}

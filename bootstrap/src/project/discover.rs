//! Source-root module discovery (v0.4.34 §2.9.1 / D070).
//!
//! Every regular `*.cappu` file below the source root is a module whose path
//! is its directory names plus its file stem. Entries whose names start with
//! `.`, files with another extension and subdirectories holding their own
//! `cappu.toml` take no part. Links are never followed: a link that names a
//! candidate or leads to a directory is an error, as are non-identifier or
//! keyword segments in a module path, prefixes that differ only in ASCII case
//! and an empty result. A directory name is a segment only once a module lies
//! below it. Each directory is read completely and in name order, so the
//! result and the first reported error do not depend on enumeration order.
use super::manifest::identifier;
use std::{
    collections::BTreeMap,
    ffi::OsString,
    fs,
    path::{Path, PathBuf},
};

const EXTENSION: &[u8] = b".cappu";

/// The discovered modules keyed by module path, or the reason for rejection.
pub(super) fn modules(root: &Path, source: &str) -> Result<BTreeMap<String, PathBuf>, String> {
    let mut directory = root.to_path_buf();
    if source != "." {
        for segment in source.split('/') {
            directory.push(segment);
            let metadata = fs::symlink_metadata(&directory)
                .map_err(|e| format!("package source '{source}': {e}"))?;
            if metadata.file_type().is_symlink() {
                return Err(format!(
                    "package source '{source}' passes through a symbolic link or junction"
                ));
            }
            if !metadata.is_dir() {
                return Err(format!("package source '{source}' is not a directory"));
            }
        }
    }
    let mut found = BTreeMap::new();
    // Directories still to read, with their segments below the source root.
    let mut pending = vec![(directory, Vec::<OsString>::new())];
    while let Some((directory, prefix)) = pending.pop() {
        let shown = |name: &OsString| {
            let mut path = source.to_owned();
            for segment in prefix.iter().chain([name]) {
                path.push('/');
                path.push_str(&segment.to_string_lossy());
            }
            path
        };
        let mut entries = Vec::new();
        for entry in
            fs::read_dir(&directory).map_err(|e| format!("{}: {e}", directory.display()))?
        {
            let entry = entry.map_err(|e| format!("{}: {e}", directory.display()))?;
            let kind = entry
                .file_type()
                .map_err(|e| format!("{}: {e}", entry.path().display()))?;
            entries.push((entry.file_name(), kind));
        }
        // A subdirectory with its own manifest is another package's root.
        if !prefix.is_empty() && entries.iter().any(|(name, _)| name == "cappu.toml") {
            continue;
        }
        entries.sort_by(|a, b| a.0.cmp(&b.0));
        let mut subdirectories = Vec::new();
        for (name, kind) in entries {
            let bytes = name.as_encoded_bytes();
            if bytes.starts_with(b".") {
                continue;
            }
            let path = directory.join(&name);
            let candidate = bytes.len() > EXTENSION.len() && bytes.ends_with(EXTENSION);
            if kind.is_symlink() {
                if candidate || fs::metadata(&path).is_ok_and(|target| target.is_dir()) {
                    return Err(format!(
                        "'{}' is a symbolic link or junction; source discovery does not follow links",
                        shown(&name)
                    ));
                }
            } else if kind.is_dir() {
                subdirectories.push((path, name));
            } else if candidate {
                let stem = OsString::from(
                    name.to_str()
                        .and_then(|name| name.strip_suffix(".cappu"))
                        .ok_or_else(|| invalid(&shown(&name)))?,
                );
                let module = prefix
                    .iter()
                    .chain([&stem])
                    .map(segment)
                    .collect::<Option<Vec<_>>>()
                    .ok_or_else(|| invalid(&shown(&name)))?;
                found.insert(module.join("::"), path);
            }
        }
        // Read in reverse so the stack visits subdirectories in name order.
        for (path, name) in subdirectories.into_iter().rev() {
            let mut below = prefix.clone();
            below.push(name);
            pending.push((path, below));
        }
    }
    case_conflict(found.keys())?;
    if found.is_empty() {
        return Err(format!("package source '{source}' contains no modules"));
    }
    Ok(found)
}

/// A module path segment: an ASCII identifier that is not a keyword.
fn segment(name: &OsString) -> Option<&str> {
    name.to_str()
        .filter(|name| identifier(name) && !crate::syntax::reserved(name))
}

fn invalid(path: &str) -> String {
    format!("'{path}' does not name a module: each segment must be an identifier and not a keyword")
}

/// Two distinct module paths or path prefixes may not differ only in ASCII
/// case, on any platform.
fn case_conflict<'a>(modules: impl Iterator<Item = &'a String>) -> Result<(), String> {
    let mut prefixes = std::collections::BTreeSet::new();
    for module in modules {
        let mut end = 0;
        for segment in module.split("::") {
            end += segment.len();
            prefixes.insert(&module[..end]);
            end += 2;
        }
    }
    let mut folded = BTreeMap::new();
    for prefix in prefixes {
        if let Some(other) = folded.insert(prefix.to_ascii_lowercase(), prefix) {
            return Err(format!(
                "module paths '{other}' and '{prefix}' differ only in ASCII case"
            ));
        }
    }
    Ok(())
}

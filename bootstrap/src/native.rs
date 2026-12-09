//! Native build driver. The external compiler is invoked directly, without a shell.
use crate::{runtime::HostOp, CheckedProgram, Diagnostic};
use std::{
    collections::BTreeMap,
    env,
    ffi::OsString,
    fs,
    path::{Path, PathBuf},
    process::Command,
    sync::atomic::{AtomicU64, Ordering},
};

#[derive(Clone, Debug)]
pub struct BuildConfig {
    pub entry: String,
    pub bindings: BTreeMap<String, HostOp>,
    /// Executable path only; use cc_args for additional arguments.
    pub cc: OsString,
    /// C optimization level passed as `-O<level>`: one of 0, 1, 2, 3 or s.
    /// Builds default to 2; acceptance query drivers may trade it for compile time.
    pub opt_level: &'static str,
    pub cc_args: Vec<OsString>,
}

/// Parse a `--opt-level` value into the accepted static spelling.
pub fn opt_level(value: &str) -> Option<&'static str> {
    ["0", "1", "2", "3", "s"]
        .into_iter()
        .find(|level| *level == value)
}

impl Default for BuildConfig {
    fn default() -> Self {
        Self {
            entry: "main".into(),
            bindings: BTreeMap::new(),
            cc: env::var_os("CC")
                .unwrap_or_else(|| if cfg!(windows) { "gcc" } else { "cc" }.into()),
            opt_level: "2",
            cc_args: Vec::new(),
        }
    }
}

#[derive(Debug)]
pub struct BuildOutput {
    pub executable: PathBuf,
    pub c_source: PathBuf,
}

struct Staging(PathBuf);

impl Drop for Staging {
    fn drop(&mut self) {
        let _ = fs::remove_file(self.0.join("program.c"));
        let _ = fs::remove_file(self.0.join(format!("program{}", env::consts::EXE_SUFFIX)));
        let _ = fs::remove_dir(&self.0);
    }
}

impl CheckedProgram {
    /// Compile checked Cappu through C11, retaining the generated C beside the binary.
    /// Compilation failures leave any existing executable intact.
    pub fn build_native(
        &self,
        source_name: &str,
        output: &Path,
        config: &BuildConfig,
    ) -> Result<BuildOutput, Diagnostic> {
        let generated = self.emit_c11(&config.entry, &config.bindings, source_name)?;
        let executable = env::current_dir()
            .map_err(|e| Diagnostic::build(e.to_string()))?
            .join(output);
        let c_source = executable.with_extension("c");
        if executable
            .extension()
            .is_some_and(|ext| ext.eq_ignore_ascii_case("c"))
        {
            return Err(Diagnostic::build(
                "executable path must not have the .c extension",
            ));
        }
        let parent = executable
            .parent()
            .ok_or_else(|| Diagnostic::build("output needs a parent directory"))?;
        fs::create_dir_all(parent)
            .map_err(|e| Diagnostic::build(format!("{}: {e}", parent.display())))?;
        static NEXT: AtomicU64 = AtomicU64::new(0);
        // Reserve a new directory atomically: a stale compiler output from an
        // earlier process must never be mistaken for a successful compilation.
        let staging = loop {
            let candidate = parent.join(format!(
                ".cappu-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            match fs::create_dir(&candidate) {
                Ok(()) => break candidate,
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(Diagnostic::build(format!("{}: {e}", candidate.display()))),
            }
        };
        let _cleanup = Staging(staging.clone());
        let staged_c = staging.join("program.c");
        let staged_exe = staging.join(format!("program{}", env::consts::EXE_SUFFIX));
        fs::write(&staged_c, generated)
            .map_err(|e| Diagnostic::build(format!("{}: {e}", staged_c.display())))?;
        // GCC on Windows does not accept Rust's canonical \\?\ paths as input
        // filenames. Keep the process cwd in the output directory and pass
        // relative staging paths; do not truncate the filesystem paths.
        let cc_path = Path::new(&config.cc);
        let cc = if cc_path.is_relative() && cc_path.components().count() > 1 {
            env::current_dir()
                .map_err(|e| Diagnostic::build(e.to_string()))?
                .join(cc_path)
                .into_os_string()
        } else {
            config.cc.clone()
        };
        let result = Command::new(cc)
            .current_dir(parent)
            .arg("-std=c11")
            .arg(format!("-O{}", config.opt_level))
            .args(["-Wall", "-Wextra", "-Werror", "-pedantic"])
            .args(&config.cc_args)
            .arg(staged_c.strip_prefix(parent).unwrap())
            .arg("-o")
            .arg(staged_exe.strip_prefix(parent).unwrap())
            .output()
            .map_err(|e| {
                Diagnostic::build(format!("cannot start C compiler {:?}: {e}", config.cc))
            })?;
        if !result.status.success() {
            return Err(Diagnostic::build(format!(
                "C compiler exited with {}\n{}{}",
                result.status,
                String::from_utf8_lossy(&result.stdout),
                String::from_utf8_lossy(&result.stderr)
            )));
        }
        if !fs::metadata(&staged_exe)
            .map(|m| m.is_file() && m.len() != 0)
            .unwrap_or(false)
        {
            return Err(Diagnostic::build(
                "C compiler reported success without producing an executable",
            ));
        }
        fs::rename(&staged_c, &c_source).map_err(|e| {
            Diagnostic::build(format!("cannot publish {}: {e}", c_source.display()))
        })?;
        fs::rename(&staged_exe, &executable).map_err(|e| {
            Diagnostic::build(format!("cannot publish {}: {e}", executable.display()))
        })?;
        Ok(BuildOutput {
            executable,
            c_source,
        })
    }
}

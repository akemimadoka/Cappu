use std::{
    fs, io,
    path::{Path, PathBuf},
    sync::atomic::{AtomicUsize, Ordering},
};

/// A PID can recur while artifacts from an earlier run remain. Atomically
/// reserve each directory rather than treating an old directory as fresh.
pub fn reserve(parent: &Path, prefix: &str, next: &AtomicUsize) -> PathBuf {
    fs::create_dir_all(parent).unwrap();
    loop {
        let candidate = parent.join(format!("{prefix}-{}", next.fetch_add(1, Ordering::Relaxed)));
        match fs::create_dir(&candidate) {
            Ok(()) => return fs::canonicalize(candidate).unwrap(),
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(error) => panic!("cannot reserve test artifacts: {error}"),
        }
    }
}

pub fn directory(label: &str) -> PathBuf {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let parent = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../build")
        .join(label);
    reserve(&parent, &std::process::id().to_string(), &NEXT)
}

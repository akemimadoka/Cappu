//! Keep bounded recursive compiler passes independent of the embedding thread's
//! default stack. Runtime evaluation uses its own explicit task/call stacks.
use crate::Diagnostic;

pub(crate) fn run<T: Send>(
    work: impl FnOnce() -> Result<T, Diagnostic> + Send,
) -> Result<T, Diagnostic> {
    std::thread::scope(|scope| {
        let worker = std::thread::Builder::new()
            .name("cappu-compiler".into())
            .stack_size(16 * 1024 * 1024)
            .spawn_scoped(scope, work)
            .map_err(|error| Diagnostic::build(format!("cannot start compiler worker: {error}")))?;
        match worker.join() {
            Ok(result) => result,
            Err(panic) => std::panic::resume_unwind(panic),
        }
    })
}

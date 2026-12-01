mod common;
#[path = "common/mutation.rs"]
mod mutation;
use mutation::SourceMutation;

#[test]
fn mutations_normalize_crlf_and_require_a_real_change() {
    assert_eq!(
        "first\r\nsecond\r\n".replace_source("second\n", "changed\n"),
        "first\nchanged\n"
    );
    assert!(std::panic::catch_unwind(|| "source".replace_source("missing", "new")).is_err());
    assert!(std::panic::catch_unwind(|| "source".replace_source("source", "source")).is_err());
}

use std::{collections::BTreeSet, fs, sync::atomic::AtomicUsize};

#[test]
fn reservations_skip_previous_runs_and_remain_distinct_under_parallel_calls() {
    let parent = common::directory("artifact reservation tests");
    let previous = parent.join("reused-0");
    fs::create_dir(&previous).unwrap();
    fs::write(previous.join("old.c"), b"retained evidence").unwrap();
    let first = common::reserve(&parent, "reused", &AtomicUsize::new(0));
    let second = common::reserve(&parent, "reused", &AtomicUsize::new(0));
    assert_ne!(first, second);
    assert!(first.ends_with("reused-1"));
    assert!(second.ends_with("reused-2"));
    assert_eq!(
        fs::read(previous.join("old.c")).unwrap(),
        b"retained evidence"
    );

    let next = AtomicUsize::new(0);
    let paths: BTreeSet<_> = std::thread::scope(|scope| {
        let workers: Vec<_> = (0..16)
            .map(|_| scope.spawn(|| common::reserve(&parent, "reused", &next)))
            .collect();
        workers
            .into_iter()
            .map(|worker| worker.join().unwrap())
            .collect()
    });
    assert_eq!(paths.len(), 16);
    for path in paths {
        assert!(fs::read_dir(path).unwrap().next().is_none());
    }
}

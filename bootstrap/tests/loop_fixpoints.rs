//! R3-F11: nested loop fixpoints reuse the previous inner header when the
//! enclosing loop only widens its entry state.
use cappu_bootstrap::{compile, Category};
use std::time::{Duration, Instant};

/// Every level widens its own `Option<Vec<u8>>` after the inner loop.
fn nested(depth: usize) -> String {
    let mut source = String::from("fn main() {\n");
    for k in 0..depth {
        source.push_str(&format!(
            "let mut v{k}: Option<Vec<u8>> = None; let mut i{k}: u32 = 0;\nwhile i{k} < 2 {{\n"
        ));
    }
    for k in (0..depth).rev() {
        source.push_str(&format!(
            "v{k} = Some(vec_new::<u8>()); i{k} = i{k} + 1; }}\n"
        ));
    }
    source.push('}');
    source
}

#[test]
fn deep_nesting_is_checked_without_exponential_rechecks() {
    // Before the fix depth 16 took seconds in a release build and each two
    // extra levels multiplied it by four; depth 24 would take hours.
    let started = Instant::now();
    compile(&nested(24)).unwrap();
    assert!(
        started.elapsed() < Duration::from_secs(20),
        "{:?}",
        started.elapsed()
    );
}

#[test]
fn a_widened_outer_state_still_reaches_the_inner_loop() {
    // The first outer round enters the inner loop with `a` active; the
    // second enters it after the switch. The reused header must cover both.
    let source = "type U = union { a: u32, b: u32 };
fn main() -> u32 {
    let mut u = U { a: 1 };
    let mut total: u32 = 0;
    let mut i: u32 = 0;
    while i < 2 {
        let mut j: u32 = 0;
        while j < 2 { total = total + u.a; j = j + 1; }
        u.b = 5;
        i = i + 1;
    }
    return total;
}";
    let Err(error) = compile(source) else {
        panic!("accepted a read of a possibly inactive member");
    };
    assert_eq!(
        (error.category, error.code),
        (Category::InvalidProgram, "E3013")
    );
    // Without the switch the same nesting is accepted.
    compile(&source.replace("u.b = 5;", "u.a = 5;")).unwrap();
}

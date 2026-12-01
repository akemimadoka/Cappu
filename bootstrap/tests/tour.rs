//! Keeps the README language tour in sync with the stage 0 verdicts.

use cappu_bootstrap::{compile, runtime::Value, IntTy};

const ACCEPTED: [(&str, &str); 6] = [
    ("send", include_str!("../examples/tour/send.cappu")),
    (
        "capabilities",
        include_str!("../examples/tour/capabilities.cappu"),
    ),
    ("vector", include_str!("../examples/tour/vector.cappu")),
    ("overflow", include_str!("../examples/tour/overflow.cappu")),
    (
        "narrowing",
        include_str!("../examples/tour/narrowing.cappu"),
    ),
    (
        "references",
        include_str!("../examples/tour/references.cappu"),
    ),
];

#[test]
fn accepted_tour_examples_check() {
    for (name, source) in ACCEPTED {
        if let Err(error) = compile(source) {
            panic!("{name}: {error:?}");
        }
    }
}

#[test]
fn rejected_tour_examples_report_documented_codes() {
    for (source, code) in [
        (include_str!("../examples/tour/send_leak.cappu"), "E3003"),
        (
            include_str!("../examples/tour/capabilities_leak.cappu"),
            "E3002",
        ),
        (
            include_str!("../examples/tour/references_conflict.cappu"),
            "E3006",
        ),
    ] {
        assert_eq!(compile(source).err().map(|error| error.code), Some(code));
    }
}

#[test]
fn tour_values_and_traps_match_the_readme() {
    let run = |source: &str| compile(source).unwrap().run("main", Default::default());
    let vector = run(include_str!("../examples/tour/vector.cappu")).unwrap();
    assert_eq!(vector.value, Value::Integer(107, IntTy::U32));
    let references = run(include_str!("../examples/tour/references.cappu")).unwrap();
    assert_eq!(references.value, Value::Integer(2, IntTy::U32));
    for source in [
        include_str!("../examples/tour/overflow.cappu"),
        include_str!("../examples/tour/narrowing.cappu"),
    ] {
        assert_eq!(run(source).unwrap_err().code, "E4010");
    }
}

//! Diagnostic wording for the R3-F6 / R3-F8 review findings. The verdicts
//! were already correct; these messages must describe the actual cause.
use cappu_bootstrap::{compile, Category};

fn message(source: &str) -> (Category, &'static str, String) {
    let Err(error) = compile(source) else {
        panic!("accepted {source}");
    };
    (error.category, error.code, error.message)
}

#[test]
fn template_instances_with_one_name_show_their_shapes() {
    let (category, code, text) = message(
        "type Cell<T> = { value: T }; fn take(c: Cell<u32>) {} fn main() { take(Cell::<bool> { value: true }); }",
    );
    assert_eq!((category, code), (Category::InvalidProgram, "E2001"));
    assert_eq!(
        text,
        "expected Cell { value: u32 }, found Cell { value: bool }"
    );
    // Nominal instances already print their type arguments.
    let (_, _, text) = message(
        "class Cell<T> { value: T } fn take(c: Cell<u32>) {} fn main() { take(Cell::<bool> { value: true }); }",
    );
    assert_eq!(text, "expected Cell<u32>, found Cell<bool>");
    // Distinct names keep the short form.
    let (_, _, text) =
        message("type Pair = { a: u32 }; fn take(p: Pair) {} fn main() { take(1u32); }");
    assert_eq!(text, "expected Pair, found u32");
}

#[test]
fn capability_messages_name_the_actual_type_kind() {
    for (declaration, kind) in [
        ("class Cell { value: u32 }", "a class with fields"),
        ("type Cell = { value: u32 };", "a structural alias"),
    ] {
        let (category, code, text) = message(&format!(
            "linear concept Live {{}} {declaration} fn take(c: Cell +Live) {{}} fn main() {{}}"
        ));
        assert_eq!((category, code), (Category::Unsupported, "E0002"));
        assert!(
            text.starts_with(&format!("capabilities on {kind}")),
            "{text}"
        );
    }
    let (_, _, text) =
        message("linear concept Live {} fn take<T: allow drop>(c: T +Live) {} fn main() {}");
    assert!(text.contains("type parameter"), "{text}");
}

#[test]
fn conversions_report_the_operand_type_rather_than_a_unary_operator() {
    let (category, code, text) = message("fn main() -> u8 { return true as u8; }");
    assert_eq!((category, code), (Category::InvalidProgram, "E2005"));
    assert_eq!(
        text,
        "cannot convert bool to u8: 'as' converts only integer values"
    );
    let (_, code, text) = message("fn main() -> u8 { let z: u8 = 0u8; return -z; }");
    assert_eq!(
        (code, text.as_str()),
        ("E2005", "invalid unary operand type")
    );
}

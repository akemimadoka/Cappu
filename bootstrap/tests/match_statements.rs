//! v0.4.30 (§2.6.1): `match` is an ordinary expression. As a statement it
//! needs `;`, except as the last item of a match arm body; anything that
//! continues an expression makes it an operand (E0002 in this subset).
use cappu_bootstrap::{compile, match_statement_ends, runtime::Config, Category};

const HEAD: &str = "fn main() -> u8 { let mut v = vec_new::<u8>(); ";
const MATCH: &str = "match vec_try_push(&mut v, 1u8) { None => {}, Some(_) => {}, }";

fn returns_zero(source: &str) {
    let program = compile(source).unwrap_or_else(|e| panic!("{source}: {e:?}"));
    let value = program.run("main", Config::default()).unwrap();
    assert_eq!(
        value.to_json(),
        r#"{"status":"returned","value":0,"issued":[],"consumed":[],"capabilities_consumed":[],"choices_used":0}"#,
        "{source}"
    );
}

#[test]
fn statement_match_takes_a_semicolon() {
    returns_zero(&format!("{HEAD}{MATCH}; return 0; }}"));
}

#[test]
fn arm_body_tail_needs_no_semicolon() {
    // The inner match is the last item of the outer arm body.
    returns_zero(&format!(
        "{HEAD}match vec_try_push(&mut v, 2u8) {{ None => {{ {MATCH} }}, Some(_) => {{}}, }}; return 0; }}"
    ));
}

#[test]
fn missing_semicolon_is_a_syntax_error() {
    for tail in [" return 0; }", "\nreturn 0; }", " let x = 1u8; return x; }"] {
        let source = format!("{HEAD}{MATCH}{tail}");
        let Err(error) = compile(&source) else {
            panic!("accepted {source}")
        };
        assert_eq!(
            (error.category, error.code),
            (Category::InvalidProgram, "E0001"),
            "{error:?}"
        );
        assert!(
            error
                .message
                .contains("expected ';' after match expression"),
            "{error:?}"
        );
        assert_eq!(
            error.span.offset,
            HEAD.len() + MATCH.len() + tail.len() - tail.trim_start().len(),
            "{error:?}"
        );
    }
    // Plain blocks are not arm bodies: their last match still needs `;`.
    let source = format!("{HEAD}{{ {MATCH} }} return 0; }}");
    let Err(error) = compile(&source) else {
        panic!("accepted {source}")
    };
    assert_eq!(error.code, "E0001", "{error:?}");
}

#[test]
fn continuing_tokens_make_an_operand_not_two_statements() {
    for (tail, token) in [
        (" - 1;", "-"),
        (" (v);", "("),
        (" .f;", "."),
        (" * p;", "*"),
        (" == 1;", "=="),
    ] {
        let source = format!("{HEAD}{MATCH}{tail} return 0; }}");
        let Err(error) = compile(&source) else {
            panic!("accepted {source}")
        };
        assert_eq!(
            (error.category, error.code),
            (Category::Unsupported, "E0002"),
            "{tail}: {error:?}"
        );
        assert_eq!(
            error.span.offset,
            HEAD.len() + MATCH.len() + tail.find(token).unwrap(),
            "{tail}: {error:?}"
        );
    }
}

#[test]
fn migration_locator_skips_arm_body_tails() {
    // Old grammar: the inner match is an arm value tail and gets no `;`;
    // the outer statement and a match ending a plain block do.
    let inner = "match x { _ => {} }";
    let source = format!("fn f(x: u8, y: u8) {{ match y {{ _ => {{ {inner} }} }} {{ {inner} }} }}");
    let ends = match_statement_ends(&source, false).unwrap();
    let block_end = source.rfind(inner).unwrap() + inner.len();
    let outer = source.find("} } } {").unwrap() + 5;
    assert_eq!(ends, vec![outer, block_end], "{source}");
}

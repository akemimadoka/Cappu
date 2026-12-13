//! Class member keywords start a member only with their full head, so they
//! never take a field name: `invariant (` is an invariant, `invariant :` a field.
use cappu_bootstrap::{compile, runtime::Config, Category};

#[test]
fn invariant_word_is_an_ordinary_field_name() {
    let program = compile(
        "class A { invariant: u8, pub invariant2: u8 }
fn main() -> u8 { let a = A { invariant: 3, invariant2: 4 }; return a.invariant + a.invariant2; }",
    )
    .unwrap();
    let value = program.run("main", Config::default()).unwrap();
    assert!(
        value.to_json().contains(r#""value":7"#),
        "{}",
        value.to_json()
    );
}

#[test]
fn invariant_head_still_declares_an_invariant() {
    // Only one finite tag invariant is supported; the second full head is
    // recognized as an invariant member, not parsed as a field.
    let source = "type U = union { a: i32, b: i32 };
class V { priv tag: u8, priv payload: U,
  invariant((self.tag == 0 && active(self.payload.a)) || (self.tag == 1 && active(self.payload.b))),
  invariant((self.tag == 0 && active(self.payload.a)) || (self.tag == 1 && active(self.payload.b))) }
fn main() {}";
    let Err(error) = compile(source) else {
        panic!("accepted two invariants")
    };
    assert_eq!(
        (error.category, error.code),
        (Category::Unsupported, "E0002"),
        "{error:?}"
    );
    assert!(
        error.message.contains("only one finite tag invariant"),
        "{error:?}"
    );
    assert_eq!(
        error.span.offset,
        source.rfind("invariant(").unwrap(),
        "{error:?}"
    );
}

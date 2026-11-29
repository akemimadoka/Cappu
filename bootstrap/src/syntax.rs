use crate::Diagnostic;
use std::collections::BTreeSet;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Span {
    pub offset: usize,
    pub line: usize,
    pub column: usize,
}

impl Default for Span {
    fn default() -> Self {
        Self {
            offset: 0,
            line: 1,
            column: 1,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Cases(pub u8);

impl Cases {
    pub const SOME: Self = Self(1);
    pub const NONE: Self = Self(2);
    pub const BOTH: Self = Self(3);
    pub fn some(self) -> bool {
        self.0 & 1 != 0
    }
    pub fn none(self) -> bool {
        self.0 & 2 != 0
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Ty {
    Unit,
    Resource(String, BTreeSet<String>),
    Option(Box<Ty>, Cases),
}

impl Ty {
    pub fn copyable(&self) -> bool {
        match self {
            Self::Unit => true,
            Self::Option(t, _) => t.copyable(),
            _ => false,
        }
    }
    pub fn droppable(&self) -> bool {
        match self {
            Self::Unit => true,
            Self::Resource(_, caps) => caps.is_empty(),
            Self::Option(t, cases) => !cases.some() || t.droppable(),
        }
    }
    pub fn has_linear(&self) -> bool {
        match self {
            Self::Unit => false,
            Self::Resource(_, caps) => !caps.is_empty(),
            Self::Option(t, _) => t.has_linear(),
        }
    }
    pub fn same_shape(&self, other: &Self) -> bool {
        match (self, other) {
            (Self::Unit, Self::Unit) => true,
            (Self::Resource(a, ca), Self::Resource(b, cb)) => a == b && ca == cb,
            (Self::Option(a, _), Self::Option(b, _)) => a.same_shape(b),
            _ => false,
        }
    }
    pub fn fits(&self, expected: &Self) -> bool {
        self.same_shape(expected)
            && match (self, expected) {
                (Self::Option(a, ca), Self::Option(b, cb)) => {
                    ca.0 & !cb.0 == 0 && (!ca.some() || a.fits(b))
                }
                _ => true,
            }
    }
}

impl std::fmt::Display for Ty {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Unit => write!(f, "void"),
            Self::Resource(name, caps) => {
                write!(f, "{name}")?;
                for cap in caps {
                    write!(f, " +{cap}")?;
                }
                Ok(())
            }
            Self::Option(t, _) => write!(f, "Option<{t}>"),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DeclKind {
    Class,
    Linear,
}

#[derive(Clone, Debug)]
pub struct TypeDecl {
    pub name: String,
    pub kind: DeclKind,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub struct Param {
    pub name: String,
    pub ty: Ty,
    pub consumed: BTreeSet<String>,
    pub local: usize,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub struct Function {
    pub name: String,
    pub params: Vec<Param>,
    pub result: Ty,
    pub body: Option<Block>,
    pub locals: Vec<(String, Span)>,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub struct Program {
    pub types: Vec<TypeDecl>,
    pub functions: Vec<Function>,
}

pub type Block = Vec<Stmt>;

#[derive(Clone, Debug)]
pub struct Stmt {
    pub kind: StmtKind,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub enum StmtKind {
    Let {
        name: String,
        local: usize,
        annotation: Option<Ty>,
        value: Expr,
    },
    Eval(Expr),
    Return(Expr),
    Block(Block),
    Match {
        value: Expr,
        arms: Vec<Arm>,
    },
}

#[derive(Clone, Debug)]
pub struct Arm {
    pub pattern: Pattern,
    pub body: Block,
    pub reachable: bool,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub enum Pattern {
    Some { name: Option<String>, local: usize },
    None,
    Wildcard,
}

#[derive(Clone, Debug)]
pub struct Expr {
    pub checked_ty: Option<Ty>,
    pub kind: ExprKind,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub enum ExprKind {
    Unit,
    Name(String),
    Read { local: usize, copy: Option<bool> },
    Some(Box<Expr>),
    None,
    CallName { name: String, args: Vec<Expr> },
    Call { function: usize, args: Vec<Expr> },
}

#[derive(Clone, Debug)]
struct Token {
    text: String,
    span: Span,
}

fn lex(source: &str) -> Result<Vec<Token>, Diagnostic> {
    let bytes = source.as_bytes();
    let (mut at, mut line, mut column) = (0, 1, 1);
    let mut tokens = Vec::new();
    while at < bytes.len() {
        let span = Span {
            offset: at,
            line,
            column,
        };
        let b = bytes[at];
        if b.is_ascii_whitespace() {
            at += 1;
            if b == b'\n' {
                line += 1;
                column = 1;
            } else {
                column += 1;
            }
            continue;
        }
        if bytes[at..].starts_with(b"//") {
            while at < bytes.len() && bytes[at] != b'\n' {
                at += 1;
                column += 1;
            }
            continue;
        }
        if bytes[at..].starts_with(b"/*") {
            let mut depth = 1;
            at += 2;
            column += 2;
            while at < bytes.len() && depth > 0 {
                if bytes[at..].starts_with(b"/*") {
                    depth += 1;
                    at += 2;
                    column += 2;
                } else if bytes[at..].starts_with(b"*/") {
                    depth -= 1;
                    at += 2;
                    column += 2;
                } else {
                    if bytes[at] == b'\n' {
                        line += 1;
                        column = 1;
                    } else if bytes[at] & 0xc0 != 0x80 {
                        column += 1;
                    }
                    at += 1;
                }
            }
            if depth != 0 {
                return Err(Diagnostic::error(
                    "E0001",
                    span,
                    "unterminated block comment",
                ));
            }
            continue;
        }
        if !b.is_ascii() {
            return Err(Diagnostic::unsupported(
                span,
                "M0 identifiers and syntax use ASCII",
            ));
        }
        let start = at;
        if b.is_ascii_alphabetic() || b == b'_' {
            while at < bytes.len() && (bytes[at].is_ascii_alphanumeric() || bytes[at] == b'_') {
                at += 1;
            }
        } else if b.is_ascii_digit() {
            return Err(Diagnostic::unsupported(
                span,
                "numeric expressions are not implemented in M0",
            ));
        } else if bytes[at..].starts_with(b"->") || bytes[at..].starts_with(b"=>") {
            at += 2;
        } else if b"{}()<>:;,=+~.".contains(&b) {
            at += 1;
        } else if b"&[]@!|*-/%".contains(&b) || b == b'"' || b == b'\'' {
            return Err(Diagnostic::unsupported(
                span,
                "this operator or literal is not implemented in M0",
            ));
        } else {
            return Err(Diagnostic::error(
                "E0001",
                span,
                format!("unexpected character '{}'", b as char),
            ));
        }
        column += at - start;
        tokens.push(Token {
            text: source[start..at].to_owned(),
            span,
        });
    }
    tokens.push(Token {
        text: String::new(),
        span: Span {
            offset: at,
            line,
            column,
        },
    });
    Ok(tokens)
}

struct Parser {
    tokens: Vec<Token>,
    at: usize,
    depth: usize,
}

impl Parser {
    fn token(&self) -> &Token {
        &self.tokens[self.at]
    }
    fn is(&self, text: &str) -> bool {
        self.token().text == text
    }
    fn take(&mut self, text: &str) -> bool {
        if self.is(text) {
            self.at += 1;
            true
        } else {
            false
        }
    }
    fn expect(&mut self, text: &str) -> Result<(), Diagnostic> {
        if self.take(text) {
            Ok(())
        } else {
            Err(self.syntax(format!("expected '{text}', found '{}'", self.token().text)))
        }
    }
    fn syntax(&self, message: impl Into<String>) -> Diagnostic {
        Diagnostic::error("E0001", self.token().span, message)
    }
    fn enter(&mut self) -> Result<(), Diagnostic> {
        self.depth += 1;
        if self.depth > 128 {
            Err(Diagnostic::unsupported(
                self.token().span,
                "M0 nesting limit exceeded",
            ))
        } else {
            Ok(())
        }
    }
    fn name(&mut self) -> Result<String, Diagnostic> {
        let token = self.token();
        let reserved = [
            "class", "linear", "concept", "extern", "fn", "let", "return", "match", "Some", "None",
            "void", "Option", "if", "else", "while", "for", "struct", "union", "enum", "state",
            "pure", "ghost", "proof", "impl", "dyn", "mixin", "using", "mut", "pub", "unsafe",
            "true", "false",
        ];
        if token.text != "_"
            && !token.text.is_empty()
            && (token.text.bytes().next().unwrap().is_ascii_alphabetic()
                || token.text.starts_with('_'))
            && !reserved.contains(&token.text.as_str())
        {
            let name = token.text.clone();
            self.at += 1;
            Ok(name)
        } else {
            Err(self.syntax("expected an identifier"))
        }
    }
    fn ty(&mut self, consuming: bool) -> Result<(Ty, BTreeSet<String>), Diagnostic> {
        self.enter()?;
        if [
            "bool", "char", "str", "u8", "u16", "u32", "u64", "u128", "usize", "i8", "i16", "i32",
            "i64", "i128", "isize", "f32", "f64",
        ]
        .contains(&self.token().text.as_str())
        {
            return Err(Diagnostic::unsupported(
                self.token().span,
                "scalar value types are not implemented in M0",
            ));
        }
        let mut consumed = BTreeSet::new();
        let ty = if self.take("void") {
            Ty::Unit
        } else if self.take("Option") {
            self.expect("<")?;
            let (inner, _) = self.ty(false)?;
            self.expect(">")?;
            Ty::Option(Box::new(inner), Cases::BOTH)
        } else {
            if ["impl", "dyn", "exists"].contains(&self.token().text.as_str()) {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "this type form is not implemented in M0",
                ));
            }
            let name = self.name()?;
            if self.is("<") {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "user-defined generics are not implemented in M0",
                ));
            }
            let mut caps = BTreeSet::new();
            while self.is("+") || self.is("~") {
                let span = self.token().span;
                let consume = self.take("~");
                if !consume {
                    self.expect("+")?;
                }
                if consume && !consuming {
                    return Err(Diagnostic::error(
                        "E2002",
                        span,
                        "~C is only valid on an owned resource parameter",
                    ));
                }
                let cap = self.name()?;
                if !caps.insert(cap.clone()) {
                    return Err(Diagnostic::error(
                        "E2002",
                        span,
                        format!("duplicate capability '{cap}'"),
                    ));
                }
                if consume {
                    consumed.insert(cap);
                }
            }
            Ty::Resource(name, caps)
        };
        self.depth -= 1;
        Ok((ty, consumed))
    }
    fn block(&mut self) -> Result<Block, Diagnostic> {
        self.enter()?;
        self.expect("{")?;
        let mut body = Vec::new();
        while !self.take("}") {
            if self.is("") {
                return Err(self.syntax("expected '}' before end of file"));
            }
            body.push(self.stmt()?);
        }
        self.depth -= 1;
        Ok(body)
    }
    fn stmt(&mut self) -> Result<Stmt, Diagnostic> {
        let span = self.token().span;
        let kind = if self.take("let") {
            if self.is("mut") {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "mutable bindings are not implemented in M0",
                ));
            }
            let name = if self.take("_") {
                "_".to_owned()
            } else {
                self.name()?
            };
            let annotation = if self.take(":") {
                Some(self.ty(false)?.0)
            } else {
                None
            };
            self.expect("=")?;
            let value = self.expr()?;
            self.expect(";")?;
            StmtKind::Let {
                name,
                local: usize::MAX,
                annotation,
                value,
            }
        } else if self.take("return") {
            let value = if self.is(";") {
                Expr {
                    checked_ty: None,
                    kind: ExprKind::Unit,
                    span,
                }
            } else {
                self.expr()?
            };
            self.expect(";")?;
            StmtKind::Return(value)
        } else if self.take("match") {
            let value = self.expr()?;
            self.expect("{")?;
            let mut arms = Vec::new();
            while !self.take("}") {
                let arm_span = self.token().span;
                let pattern = if self.take("Some") || self.qualified("Some")? {
                    self.expect("(")?;
                    let name = if self.take("_") {
                        None
                    } else {
                        Some(self.name()?)
                    };
                    self.expect(")")?;
                    Pattern::Some {
                        name,
                        local: usize::MAX,
                    }
                } else if self.take("None") || self.qualified("None")? {
                    Pattern::None
                } else if self.take("_") {
                    Pattern::Wildcard
                } else {
                    return Err(self.syntax("expected Some(name), None, or '_' pattern"));
                };
                self.expect("=>")?;
                let body = self.block()?;
                arms.push(Arm {
                    pattern,
                    body,
                    reachable: true,
                    span: arm_span,
                });
                if !self.is("}") {
                    self.expect(",")?;
                } else {
                    self.take(",");
                }
            }
            StmtKind::Match { value, arms }
        } else if self.is("{") {
            StmtKind::Block(self.block()?)
        } else {
            if [
                "if", "while", "for", "proof", "ghost", "perform", "loop", "break",
            ]
            .contains(&self.token().text.as_str())
            {
                return Err(Diagnostic::unsupported(
                    span,
                    "this statement is not implemented in M0",
                ));
            }
            let value = self.expr()?;
            if self.is("=") {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "assignment is not implemented in M0",
                ));
            }
            self.expect(";")?;
            StmtKind::Eval(value)
        };
        Ok(Stmt { kind, span })
    }
    fn qualified(&mut self, case: &str) -> Result<bool, Diagnostic> {
        if self.is("Option")
            && self.tokens.get(self.at + 1).map(|t| t.text.as_str()) == Some(".")
            && self.tokens.get(self.at + 2).map(|t| t.text.as_str()) == Some(case)
        {
            self.at += 3;
            Ok(true)
        } else {
            Ok(false)
        }
    }
    fn expr(&mut self) -> Result<Expr, Diagnostic> {
        self.enter()?;
        let span = self.token().span;
        if ["true", "false", "if", "match"].contains(&self.token().text.as_str()) {
            return Err(Diagnostic::unsupported(
                span,
                "this expression form is not implemented in M0",
            ));
        }
        let kind = if self.take("(") {
            if self.take(")") {
                ExprKind::Unit
            } else {
                let value = self.expr()?;
                if self.is(",") {
                    return Err(Diagnostic::unsupported(
                        span,
                        "tuple values are not implemented in M0",
                    ));
                }
                self.expect(")")?;
                value.kind
            }
        } else if self.take("Some") || self.qualified("Some")? {
            self.expect("(")?;
            let value = self.expr()?;
            self.expect(")")?;
            ExprKind::Some(Box::new(value))
        } else if self.take("None") || self.qualified("None")? {
            ExprKind::None
        } else {
            let name = self.name()?;
            if self.take("(") {
                let mut args = Vec::new();
                if !self.is(")") {
                    loop {
                        args.push(self.expr()?);
                        if !self.take(",") {
                            break;
                        }
                        if self.is(")") {
                            break;
                        }
                    }
                }
                self.expect(")")?;
                ExprKind::CallName { name, args }
            } else {
                ExprKind::Name(name)
            }
        };
        self.depth -= 1;
        Ok(Expr {
            kind,
            span,
            checked_ty: None,
        })
    }
    fn program(&mut self) -> Result<Program, Diagnostic> {
        let mut program = Program {
            types: Vec::new(),
            functions: Vec::new(),
        };
        while !self.is("") {
            let span = self.token().span;
            if self.is("class") || self.is("linear") {
                let kind = if self.take("class") {
                    DeclKind::Class
                } else {
                    self.expect("linear")?;
                    self.expect("concept")?;
                    DeclKind::Linear
                };
                let name = self.name()?;
                self.expect("{")?;
                if !self.take("}") {
                    return Err(Diagnostic::unsupported(
                        self.token().span,
                        "M0 class and capability declarations must be empty",
                    ));
                }
                self.take(";");
                program.types.push(TypeDecl { name, kind, span });
                continue;
            }
            if [
                "struct", "union", "enum", "concept", "state", "pure", "ghost", "mixin", "using",
                "pub", "unsafe", "module", "import",
            ]
            .contains(&self.token().text.as_str())
            {
                return Err(Diagnostic::unsupported(
                    span,
                    "this declaration is not implemented in M0",
                ));
            }
            let external = self.take("extern");
            self.expect("fn")?;
            let name = self.name()?;
            if self.is("<") {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "generic functions are not implemented in M0",
                ));
            }
            self.expect("(")?;
            let mut params = Vec::new();
            if !self.is(")") {
                loop {
                    let span = self.token().span;
                    let name = self.name()?;
                    self.expect(":")?;
                    let (ty, consumed) = self.ty(true)?;
                    params.push(Param {
                        name,
                        ty,
                        consumed,
                        local: usize::MAX,
                        span,
                    });
                    if !self.take(",") {
                        break;
                    }
                    if self.is(")") {
                        break;
                    }
                }
            }
            self.expect(")")?;
            let result = if self.take("->") {
                self.ty(false)?.0
            } else {
                Ty::Unit
            };
            if ["where", "ensures", "reads", "writes", "effects"]
                .contains(&self.token().text.as_str())
            {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "contracts and effect annotations are not implemented in M0",
                ));
            }
            let body = if external {
                self.expect(";")?;
                None
            } else {
                Some(self.block()?)
            };
            program.functions.push(Function {
                name,
                params,
                result,
                body,
                locals: Vec::new(),
                span,
            });
        }
        Ok(program)
    }
}

pub fn parse(source: &str) -> Result<Program, Diagnostic> {
    Parser {
        tokens: lex(source)?,
        at: 0,
        depth: 0,
    }
    .program()
}

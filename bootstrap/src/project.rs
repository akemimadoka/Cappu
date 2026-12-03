//! Load a closed project, then bind names against explicit imports.
mod file_id;
mod manifest;

use crate::{syntax::*, CheckedProgram, Diagnostic};
use std::{
    collections::{BTreeMap, BTreeSet, VecDeque},
    fs::{self, File},
    io::Read,
    path::{Path, PathBuf},
};

#[derive(Debug)]
pub struct ProjectError {
    pub path: PathBuf,
    pub text: String,
    pub diagnostic: Box<Diagnostic>,
}

pub struct ProjectProgram {
    pub program: CheckedProgram,
    manifests: Vec<PathBuf>,
    inputs: Vec<(u64, u128)>,
    sources: Vec<Source>,
}

impl ProjectProgram {
    pub fn location(&self, diagnostic: Diagnostic) -> Option<ProjectError> {
        source_error(&self.sources, diagnostic)
    }

    pub fn module_count(&self) -> usize {
        self.sources.len()
    }

    /// Existing output paths must not alias the manifest or any input file.
    pub fn check_output(&self, path: &Path) -> Result<(), Diagnostic> {
        for output in [path.to_owned(), path.with_extension("c")] {
            let io_error = |failure| Diagnostic::build(format!("{}: {failure}", output.display()));
            let canonical = match fs::canonicalize(&output) {
                Ok(path) => path,
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => continue,
                Err(error) => return Err(io_error(error)),
            };
            if self.manifests.contains(&canonical)
                || self.sources.iter().any(|source| source.path == canonical)
            {
                return Err(Diagnostic::build(
                    "build output would overwrite a project input",
                ));
            }
            let id = File::open(&canonical)
                .and_then(|file| file_id::file_id(&file))
                .map_err(io_error)?;
            if self.inputs.contains(&id) {
                return Err(Diagnostic::build("build output aliases a project input"));
            }
        }
        Ok(())
    }
}

struct Source {
    path: PathBuf,
    text: String,
    first_line: usize,
}

fn source_error(sources: &[Source], mut diagnostic: Diagnostic) -> Option<ProjectError> {
    let index = sources.partition_point(|source| source.first_line <= diagnostic.span.line);
    let source = sources.get(index.checked_sub(1)?)?;
    diagnostic.span.line -= source.first_line - 1;
    Some(ProjectError {
        path: source.path.clone(),
        text: source.text.clone(),
        diagnostic: Box::new(diagnostic),
    })
}

#[derive(Default)]
struct Package {
    modules: BTreeMap<String, usize>,
    dependencies: BTreeMap<String, usize>,
}

struct Module {
    package: usize,
    path: String,
    program: Program,
}

#[derive(Default)]
struct Loader {
    packages: Vec<Package>,
    manifests: Vec<PathBuf>,
    package_ids: BTreeMap<PathBuf, usize>,
    manifest_ids: BTreeMap<(u64, u128), PathBuf>,
    source_ids: BTreeSet<(u64, u128)>,
    sources: Vec<Source>,
    modules: Vec<Module>,
    next_parameter: usize,
}

fn error(path: &Path, text: &str, diagnostic: Diagnostic) -> ProjectError {
    ProjectError {
        path: path.to_owned(),
        text: text.to_owned(),
        diagnostic: Box::new(diagnostic),
    }
}

fn read_file(path: &Path) -> std::io::Result<((u64, u128), String)> {
    let mut file = File::open(path)?;
    if !file.metadata()?.is_file() {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "expected a regular file",
        ));
    }
    let id = file_id::file_id(&file)?;
    let mut text = String::new();
    file.read_to_string(&mut text)?;
    Ok((id, text))
}

impl Loader {
    fn package(&mut self, path: &Path, depth: usize) -> Result<usize, ProjectError> {
        let io_error = |failure| error(path, "", Diagnostic::build(format!("{failure}")));
        let path = fs::canonicalize(path).map_err(io_error)?;
        if let Some(id) = self.package_ids.get(&path) {
            return Ok(*id);
        }
        if depth > 128 {
            return Err(error(
                &path,
                "",
                Diagnostic::unsupported(Span::default(), "project dependency depth limit exceeded"),
            ));
        }
        let (file_id, text) =
            read_file(&path).map_err(|e| error(&path, "", Diagnostic::build(e.to_string())))?;
        if self.manifest_ids.insert(file_id, path.clone()).is_some()
            || self.source_ids.contains(&file_id)
        {
            return Err(error(
                &path,
                &text,
                Diagnostic::error(
                    "E1010",
                    Span::default(),
                    "a package manifest aliases another project input",
                ),
            ));
        }
        let manifest = manifest::parse(&text).map_err(|e| error(&path, &text, e))?;
        let root = path.parent().expect("canonical manifest parent");
        let id = self.packages.len();
        self.packages.push(Package::default());
        self.package_ids.insert(path.clone(), id);
        self.manifests.push(path.clone());

        for (name, (location, span)) in manifest.modules {
            let candidate = root.join(&location);
            let source_path = fs::canonicalize(&candidate).map_err(|e| {
                error(
                    &path,
                    &text,
                    Diagnostic::error("E1010", span, format!("{}: {e}", candidate.display())),
                )
            })?;
            if !source_path.starts_with(root) {
                return Err(error(
                    &path,
                    &text,
                    Diagnostic::error(
                        "E1010",
                        span,
                        format!("module '{name}' resolves outside its package root"),
                    ),
                ));
            }
            let (file, source) = read_file(&source_path).map_err(|e| {
                error(
                    &path,
                    &text,
                    Diagnostic::error("E1010", span, format!("{}: {e}", source_path.display())),
                )
            })?;
            if !self.source_ids.insert(file) || self.manifest_ids.contains_key(&file) {
                return Err(error(
                    &path,
                    &text,
                    Diagnostic::error(
                        "E1010",
                        span,
                        format!("module '{name}' aliases another project input file"),
                    ),
                ));
            }
            let first_line = self.sources.last().map_or(2, |previous| {
                previous.first_line + previous.text.bytes().filter(|b| *b == b'\n').count() + 1
            });
            let module_id = self.modules.len();
            self.sources.push(Source {
                path: source_path,
                text: source,
                first_line,
            });
            let program = crate::syntax::parse_module(
                &self.sources[module_id].text,
                first_line,
                &mut self.next_parameter,
            )
            .map_err(|e| self.diagnostic(&path, &text, e))?;
            self.packages[id].modules.insert(name.clone(), module_id);
            self.modules.push(Module {
                package: id,
                path: name,
                program,
            });
        }
        for (alias, (location, _)) in manifest.dependencies {
            let dependency = self.package(&root.join(location), depth + 1)?;
            self.packages[id].dependencies.insert(alias, dependency);
        }
        Ok(id)
    }

    fn diagnostic(&self, path: &Path, text: &str, diagnostic: Diagnostic) -> ProjectError {
        source_error(&self.sources, diagnostic.clone())
            .unwrap_or_else(|| error(path, text, diagnostic))
    }

    fn scopes(&self) -> Result<Scopes, Diagnostic> {
        let mut scopes = Vec::new();
        let mut users = vec![Vec::new(); self.modules.len()];
        let mut remaining = vec![0; self.modules.len()];
        for (id, module) in self.modules.iter().enumerate() {
            let package = &self.packages[module.package];
            let mut imports = BTreeMap::new();
            let mut unique_targets = BTreeSet::new();
            for import in &module.program.imports {
                let origin = if import.package == "root" {
                    module.package
                } else {
                    *package.dependencies.get(&import.package).ok_or_else(|| {
                        Diagnostic::error(
                            "E1011",
                            import.span,
                            format!("unknown dependency alias '{}'", import.package),
                        )
                    })?
                };
                let target = *self.packages[origin]
                    .modules
                    .get(&import.module)
                    .ok_or_else(|| {
                        Diagnostic::error(
                            "E1011",
                            import.span,
                            format!("unknown module '{}::{}'", import.package, import.module),
                        )
                    })?;
                if imports.insert(import.alias.clone(), target).is_some() {
                    return Err(Diagnostic::error(
                        "E1011",
                        import.span,
                        format!("duplicate import alias '{}'", import.alias),
                    ));
                }
                if unique_targets.insert(target) {
                    users[target].push(id);
                    remaining[id] += 1;
                }
            }
            let mut types = BTreeMap::new();
            for declaration in &module.program.types {
                crate::resolve::validate_type_name(&declaration.name, declaration.span)?;
                if types
                    .insert(declaration.name.clone(), declaration.public)
                    .is_some()
                {
                    return Err(Diagnostic::error(
                        "E1001",
                        declaration.span,
                        format!("duplicate type-level name '{}'", declaration.name),
                    ));
                }
            }
            let mut values = BTreeMap::new();
            for function in &module.program.functions {
                if values
                    .insert(function.name.clone(), function.public)
                    .is_some()
                {
                    return Err(Diagnostic::error(
                        "E1001",
                        function.span,
                        format!("duplicate function '{}'", function.name),
                    ));
                }
            }
            scopes.push(Scope {
                first_line: self.sources[id].first_line,
                prefix: format!("{}::{}", module.package, module.path),
                imports,
                types,
                values,
            });
        }
        let mut ready: VecDeque<_> = remaining
            .iter()
            .enumerate()
            .filter_map(|(id, count)| (*count == 0).then_some(id))
            .collect();
        let mut checked = 0;
        while let Some(id) = ready.pop_front() {
            checked += 1;
            for user in &users[id] {
                remaining[*user] -= 1;
                if remaining[*user] == 0 {
                    ready.push_back(*user);
                }
            }
        }
        if checked != self.modules.len() {
            let member = remaining.iter().position(|count| *count != 0).unwrap();
            let span = self.modules[member]
                .program
                .imports
                .iter()
                .find(|import| remaining[scopes[member].imports[&import.alias]] != 0)
                .unwrap()
                .span;
            return Err(Diagnostic::error("E1011", span, "cyclic module imports"));
        }
        Ok(Scopes(scopes))
    }
}

struct Scope {
    first_line: usize,
    prefix: String,
    imports: BTreeMap<String, usize>,
    types: BTreeMap<String, bool>,
    values: BTreeMap<String, bool>,
}

impl Scope {
    fn qualified(&self, name: &str) -> String {
        // '$' cannot occur in a source name; an authored name cannot bypass
        // the public export lookup by spelling an internal identity.
        format!("$p{}::{name}", self.prefix)
    }
}

pub(crate) struct Scopes(Vec<Scope>);

impl Scopes {
    fn scope(&self, span: Span) -> &Scope {
        let index = self
            .0
            .partition_point(|scope| scope.first_line <= span.line);
        &self.0[index - 1]
    }

    pub fn function(&self, name: &mut String, span: Span) -> Result<(), Diagnostic> {
        self.name(name, span, |scope| &scope.values)
    }

    pub fn constructor(
        &self,
        name: &mut String,
        generics: &[GenericParam],
        span: Span,
    ) -> Result<(), Diagnostic> {
        if !generics.iter().any(|parameter| &parameter.name == name) {
            self.name(name, span, |scope| &scope.types)?;
        }
        Ok(())
    }

    fn name(
        &self,
        name: &mut String,
        span: Span,
        names: fn(&Scope) -> &BTreeMap<String, bool>,
    ) -> Result<(), Diagnostic> {
        let source = self.scope(span);
        if let Some((alias, item)) = name.split_once("::") {
            let scope = &self.0[*source.imports.get(alias).ok_or_else(|| {
                Diagnostic::error("E1011", span, format!("unknown import alias '{alias}'"))
            })?];
            match names(scope).get(item) {
                Some(true) => *name = scope.qualified(item),
                Some(false) => {
                    return Err(Diagnostic::error(
                        "E1012",
                        span,
                        format!("'{name}' is module-private"),
                    ))
                }
                None => {
                    return Err(Diagnostic::error(
                        "E1002",
                        span,
                        format!("unknown imported item '{name}'"),
                    ))
                }
            }
        } else if names(source).contains_key(name) {
            *name = source.qualified(name);
        }
        Ok(())
    }

    pub fn caps(&self, caps: &mut BTreeSet<String>, span: Span) -> Result<(), Diagnostic> {
        for mut cap in std::mem::take(caps) {
            self.name(&mut cap, span, |scope| &scope.types)?;
            if !caps.insert(cap) {
                return Err(Diagnostic::error(
                    "E2002",
                    span,
                    "duplicate capability via an import alias",
                ));
            }
        }
        Ok(())
    }

    pub fn ty(&self, ty: &mut Ty, generics: &[GenericParam], span: Span) -> Result<(), Diagnostic> {
        match ty {
            Ty::Resource(name, caps) => {
                if !generics.iter().any(|parameter| &parameter.name == name) {
                    self.name(name, span, |scope| &scope.types)?;
                }
                self.caps(caps, span)?;
            }
            Ty::Apply(name, args) => {
                if !generics.iter().any(|parameter| &parameter.name == name) {
                    self.name(name, span, |scope| &scope.types)?;
                }
                for arg in args.iter_mut() {
                    self.ty(arg, generics, span)?;
                }
                // The unqualified M0 spelling remains available in modules
                // without a local Option declaration. Imports resolve normally.
                if name == "Option" {
                    let [inner]: [Ty; 1] = std::mem::take(args).try_into().map_err(|_| {
                        Diagnostic::error("E2012", span, "'Option' requires 1 type argument")
                    })?;
                    *ty = Ty::Option(Box::new(inner), Cases::BOTH);
                }
            }
            Ty::SharedRef(inner) | Ty::MutRef(inner) | Ty::Slice(inner) | Ty::Option(inner, _) => {
                self.ty(inner, generics, span)?
            }
            _ => {}
        }
        Ok(())
    }

    fn merge(&self, modules: Vec<Module>) -> Result<Program, Diagnostic> {
        let mut output = Program {
            module_lines: self.0.iter().map(|scope| scope.first_line).collect(),
            records: Default::default(),
            types: Vec::new(),
            functions: Vec::new(),
            imports: Vec::new(),
        };
        for (id, module) in modules.into_iter().enumerate() {
            let base = output.functions.len();
            let scope = &self.0[id];
            for mut declaration in module.program.types {
                declaration.name = scope.qualified(&declaration.name);
                if let Some(destructor) = &mut declaration.destructor {
                    destructor.function += base;
                }
                for field in &mut declaration.fields {
                    self.ty(&mut field.ty, &declaration.generics, field.span)?;
                }
                output.types.push(declaration);
            }
            for mut function in module.program.functions {
                function.name = scope.qualified(&function.name);
                if let Some(owner) = &mut function.destructor {
                    *owner = scope.qualified(owner);
                }
                for param in &mut function.params {
                    self.ty(&mut param.ty, &function.generics, param.span)?;
                    self.caps(&mut param.consumed, param.span)?;
                }
                self.ty(&mut function.result, &function.generics, function.span)?;
                if let Some(clauses) = &mut function.ownership {
                    for clause in clauses {
                        if let crate::ownership::Clause::Consume { input, caps } = clause {
                            self.caps(caps, input.span)?;
                        }
                    }
                }
                output.functions.push(function);
            }
        }
        Ok(output)
    }
}

pub fn compile_project(path: &Path) -> Result<ProjectProgram, ProjectError> {
    crate::compiler_stack::run(|| Ok(compile_project_inner(path)))
        .map_err(|diagnostic| error(path, "", diagnostic))?
}

fn compile_project_inner(path: &Path) -> Result<ProjectProgram, ProjectError> {
    let mut loader = Loader::default();
    let root = loader.package(path, 0)?;
    let scopes = loader
        .scopes()
        .map_err(|e| loader.diagnostic(path, "", e))?;
    let entries = loader.packages[root]
        .modules
        .get("main")
        .map(|id| {
            let scope = &scopes.0[*id];
            scope
                .values
                .keys()
                .filter(|name| !name.starts_with('$'))
                .map(|name| (name.clone(), scope.qualified(name)))
                .collect()
        })
        .unwrap_or_default();
    let program = scopes
        .merge(std::mem::take(&mut loader.modules))
        .and_then(|program| crate::check_program(program, Some(&scopes)))
        .map_err(|e| loader.diagnostic(path, "", e))?;
    let mut program = program;
    program.project_entries = Some(entries);
    program.source_map = loader
        .sources
        .iter()
        .map(|source| {
            (
                source.first_line,
                source.path.to_string_lossy().into_owned(),
            )
        })
        .collect();
    let inputs = loader
        .source_ids
        .into_iter()
        .chain(loader.manifest_ids.into_keys())
        .collect();
    Ok(ProjectProgram {
        program,
        manifests: loader.manifests,
        inputs,
        sources: loader.sources,
    })
}

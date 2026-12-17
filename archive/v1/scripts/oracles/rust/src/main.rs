// A narrow source oracle for explicit self::function calls and unshadowed local functions.
// Macro expansions, conditional declarations, imports and nested items are outside this population.
use serde_json::json;
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    io,
};
use syn::{
    spanned::Spanned,
    visit::{self, Visit},
    Expr, ExprCall, File, Item, PatIdent,
};

#[derive(Default)]
struct Bindings {
    names: HashSet<String>,
}
impl<'a> Visit<'a> for Bindings {
    fn visit_pat_ident(&mut self, pat: &'a PatIdent) {
        self.names.insert(pat.ident.to_string());
        visit::visit_pat_ident(self, pat);
    }
    fn visit_item(&mut self, item: &'a Item) {
        if let Item::Fn(f) = item {
            self.names.insert(f.sig.ident.to_string());
        }
        visit::visit_item(self, item);
    }
}

struct Calls<'a> {
    file: &'a str,
    defs: &'a HashMap<String, usize>,
    bindings: &'a Bindings,
}
impl<'a, 'ast> Visit<'ast> for Calls<'a> {
    fn visit_item(&mut self, _: &'ast Item) {} // Nested items have a different scope.
    fn visit_expr_call(&mut self, c: &'ast ExprCall) {
        if let Expr::Path(p) = &*c.func {
            let names: Vec<_> = p
                .path
                .segments
                .iter()
                .map(|x| x.ident.to_string())
                .collect();
            if let Some(name) = names.last() {
                let plain = names.len() == 1 && !self.bindings.names.contains(name);
                if p.qself.is_none()
                    && p.path.leading_colon.is_none()
                    && (plain || (names.len() == 2 && names[0] == "self"))
                {
                    if let Some(line) = self.defs.get(name) {
                        let r = c.span().byte_range();
                        println!(
                            "{}",
                            json!([self.file, r.start, r.end, self.file, line, name])
                        );
                    }
                }
            }
        }
        visit::visit_expr_call(self, c)
    }
}

fn inspect(file: &str, tree: File) {
    let mut defs = HashMap::new();
    let mut duplicated = HashSet::new();
    for item in &tree.items {
        if let Item::Fn(f) = item {
            let name = f.sig.ident.to_string();
            if f.attrs
                .iter()
                .any(|attr| attr.path().is_ident("cfg") || attr.path().is_ident("cfg_attr"))
            {
                // The same name may bind to an import when a configured definition is absent.
                duplicated.insert(name);
                continue;
            }
            if defs
                .insert(name.clone(), f.sig.fn_token.span.start().line)
                .is_some()
            {
                duplicated.insert(name);
            }
        }
    }
    defs.retain(|k, _| !duplicated.contains(k));
    for item in &tree.items {
        let mut bound = Bindings::default();
        match item {
            Item::Fn(f) => {
                bound.visit_signature(&f.sig);
                bound.visit_block(&f.block);
                Calls {
                    file,
                    defs: &defs,
                    bindings: &bound,
                }
                .visit_block(&f.block);
            }
            Item::Impl(i) => {
                for member in &i.items {
                    if let syn::ImplItem::Fn(f) = member {
                        let mut bound = Bindings::default();
                        bound.visit_signature(&f.sig);
                        bound.visit_block(&f.block);
                        Calls {
                            file,
                            defs: &defs,
                            bindings: &bound,
                        }
                        .visit_block(&f.block);
                    }
                }
            }
            _ => {}
        }
    }
}
fn main() {
    let sources: BTreeMap<String, String> = serde_json::from_reader(io::stdin()).unwrap();
    for (path, source) in sources {
        if let Ok(tree) = syn::parse_file(&source) {
            inspect(&path, tree);
        }
    }
}

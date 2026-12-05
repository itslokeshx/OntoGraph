mod util;
use crate::util::clean_text;

struct Service;

impl Service {
    fn handle(&self, input: &str) -> usize {
        let cleaned = clean_text(input);
        shared_op(cleaned);
        external_rust_fn(cleaned);
        self.finish(cleaned)
    }

    fn finish(&self, n: usize) -> usize {
        n + 1
    }
}

fn entry() -> usize {
    let svc = Service;
    svc.handle("hello")
}

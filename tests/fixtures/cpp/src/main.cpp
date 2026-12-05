#include <vector>
#include "util.hpp"

int local_step(int x) {
    return x + 1;
}

int run_app(int x) {
    int c = clean_value(x);
    shared_op(c);
    external_fn(c);
    return local_step(c);
}

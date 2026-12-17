import json
from utils import clean
from pkg.sub import normalize


class Handler:
    def process(self, req):
        def inner(val):
            return clean(val)

        norm = normalize(req)
        shared_op(norm)
        json.dumps(norm)
        return self.finalize(inner(norm))

    def finalize(self, text):
        return unique_global_helper(text)


def dispatch(req):
    h = Handler()
    return h.process(req)

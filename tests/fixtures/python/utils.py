def clean(value):
    return _strip_spaces(value)


def _strip_spaces(value):
    return value.strip()


def recurse(n):
    if n <= 0:
        return 0
    return recurse(n - 1)

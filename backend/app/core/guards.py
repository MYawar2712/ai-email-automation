"""Small runtime guards (instead of `assert`, which is stripped under `python -O`)."""


class IntegrityViolationError(RuntimeError):
    """A row that must exist (by foreign key) is missing."""


def must[T](value: T | None, what: str) -> T:
    if value is None:
        raise IntegrityViolationError(f"{what} not found")
    return value

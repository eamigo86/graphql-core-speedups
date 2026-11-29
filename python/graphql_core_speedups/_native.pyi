"""Type stub for the compiled extension module."""

from typing import Any

__version__: str

class Plan:
    """A compiled completion plan for one field's return type and selection."""

    def __init__(
        self, spec: tuple[Any, ...], undefined: object, mapping: type, abort: object
    ) -> None:
        """Build a plan from the nested-tuple spec and the Python objects it needs."""
    def complete(
        self, value: object, executor: object, info: object, path: object, fdl: object
    ) -> object:
        """Complete ``value`` of the field described by ``info``, ``path`` and ``fdl``.

        Returns the response value, raises what graphql-core would propagate, or returns the
        ``abort`` object when the root is a list and ``value`` is not an exact list or tuple.
        """

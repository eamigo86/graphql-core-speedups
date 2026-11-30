"""Type stub for the compiled extension module."""

from typing import Any

__version__: str

class Plan:
    """A compiled completion plan for one field's return type and selection."""

    def __init__(
        self,
        spec: tuple[Any, ...],
        undefined: object,
        mapping: type,
        abort: object,
        glue: tuple[Any, ...],
    ) -> None:
        """Build a plan from the nested-tuple spec, the Python objects it needs and the glue."""
    def complete(
        self,
        value: object,
        executor: object,
        info: object,
        path: object,
        fdl: object,
        aw: object,
    ) -> object:
        """Complete ``value`` of the field described by ``info``, ``path`` and ``fdl``.

        Returns the response value, raises what graphql-core would propagate, or returns the
        ``abort`` object when the root is a list and ``value`` is not an exact list or tuple.
        """

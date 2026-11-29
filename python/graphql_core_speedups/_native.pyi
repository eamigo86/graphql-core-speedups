"""Type stub for the compiled extension module."""

from typing import Any

__version__: str

class Plan:
    """A compiled completion plan for one field's return type and selection."""

    def __init__(
        self, spec: tuple[Any, ...], undefined: object, mapping: type, abort: object
    ) -> None:
        """Build a plan from the nested-tuple spec and the Python objects it needs."""
    def complete(self, value: object) -> object:
        """Return the completed value, or the ``abort`` object when it cannot be handled."""

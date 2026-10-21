class CareerError(ValueError):
    """A recoverable private-profile input or import error."""


class CareerConflict(RuntimeError):
    """An observed profile or import changed; preserve the draft."""

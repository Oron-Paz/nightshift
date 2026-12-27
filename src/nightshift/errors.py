class NightshiftError(Exception):
    """A rule was broken. The message is safe to show and says what to do next."""


class NotFound(NightshiftError):
    pass


class Conflict(NightshiftError):
    pass


class Invalid(NightshiftError):
    pass

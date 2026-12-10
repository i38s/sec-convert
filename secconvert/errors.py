class UserError(Exception):
    """An error whose message is safe to show to the user."""


class Cancelled(Exception):
    """Raised inside a job when the user cancels it."""

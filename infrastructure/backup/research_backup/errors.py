"""What can stop a backup or a restore, in words an operator can act on."""


class BackupError(Exception):
    """The command failed. Exit status 1."""


class RefusedError(BackupError):
    """The command stopped before it changed anything. Exit status 2."""


class IncompleteError(BackupError):
    """The command finished, but something is missing or does not verify. Exit status 3."""

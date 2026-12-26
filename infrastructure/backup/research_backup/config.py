"""Settings of the backup tool. The database and the object store are the application's own
settings; what is here is only about the sets.

The *recipients* are public keys: a host that makes backups can encrypt them and cannot read them.
The *identity* is the private key. It is needed to check and to restore a set, belongs in a
password manager or a safe, and must not be kept on the backup host or next to the sets.
"""

import re
from pathlib import Path
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from research_backup.errors import RefusedError
from research_backup.retention import Retention

_RECIPIENT = re.compile(r"^age1[0-9a-z]{20,}$")


class BackupSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RESEARCH_BACKUP_",
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Where the sets are written. Copy it to another place as well: a backup on the disk it
    # protects is lost with the disk.
    dir: Path | None = None
    # One or more age public keys, separated by spaces or commas. Two keys, kept by two people or
    # in two places, mean that losing one does not lose the backups.
    recipients: str = ""
    # File with the age private key. Only for `check`, `restore` and the drill.
    identity_file: Path | None = None
    keep_daily: int = Field(default=7, ge=0)
    keep_weekly: int = Field(default=4, ge=0)
    keep_monthly: int = Field(default=6, ge=0)
    # The files are stored in parts of about this size.
    part_bytes: int = Field(default=512 * 1024 * 1024, ge=1024)
    # How long a deletion that is running gets to remove the record of a file that is already
    # gone, before the file is reported as lost.
    recheck_seconds: int = Field(default=60, ge=0)

    @model_validator(mode="after")
    def _not_the_private_key(self) -> Self:
        if "AGE-SECRET-KEY" in self.recipients.upper():
            raise ValueError(
                "RESEARCH_BACKUP_RECIPIENTS holds a private key; it takes the public key "
                "(age1...). Treat the private key as exposed and make a new pair"
            )
        return self

    @property
    def recipient_keys(self) -> tuple[str, ...]:
        keys = tuple(dict.fromkeys(self.recipients.replace(",", " ").split()))
        if not keys:
            raise RefusedError(
                "RESEARCH_BACKUP_RECIPIENTS is not set: without a public key a set would not be "
                "encrypted. Make a key pair with `age-keygen` and see "
                "docs/operations/backup-and-restore.md"
            )
        for key in keys:
            if not _RECIPIENT.fullmatch(key):
                raise RefusedError(f"not an age public key: {key[:12]}...")
        return keys

    @property
    def directory(self) -> Path:
        if self.dir is None:
            raise RefusedError("RESEARCH_BACKUP_DIR is not set: where should the sets be?")
        if not self.dir.is_dir():
            # Not created: an unmounted disk would silently fill the system disk instead.
            raise RefusedError(f"the backup folder {self.dir} does not exist; is it mounted?")
        return self.dir

    @property
    def identity(self) -> Path:
        if self.identity_file is None:
            raise RefusedError(
                "RESEARCH_BACKUP_IDENTITY_FILE is not set: the private key is needed to read a set"
            )
        if not self.identity_file.is_file():
            raise RefusedError(f"the key file {self.identity_file} does not exist")
        return self.identity_file

    @property
    def retention(self) -> Retention:
        return Retention(self.keep_daily, self.keep_weekly, self.keep_monthly)

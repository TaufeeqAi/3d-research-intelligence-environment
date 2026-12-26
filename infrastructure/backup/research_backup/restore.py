"""Restore one set, and prove that the result works.

Everything that can be refused is refused before the first change: a damaged set, a wrong key, a
target that is not empty, a schema newer than this code. After that the steps are the ones of the
runbook (docs/operations/backup-and-restore.md); each is timed.
"""

import hashlib
import json
import subprocess
import sys
from collections import Counter, deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError

import app
from app.composition import chunk_index, embedder
from app.core.config import Settings
from app.domain.retrieval.lexical import Bm25Encoder
from research_backup import database, installation
from research_backup.crypto import Cipher
from research_backup.database import Server
from research_backup.errors import BackupError, RefusedError
from research_backup.objects import ObjectStore
from research_backup.sets import (
    DUMP,
    FoundSet,
    Manifest,
    StoredFile,
    check_files,
    read_manifest,
    stored_files,
)

BACKEND = Path(app.__file__).resolve().parents[1]
# Files under this prefix are written once and never changed by the application. Anything else in
# the store, such as the ledger of deletions, may have changed since the backup.
IMMUTABLE_PREFIX = "tenants/"
# How many files are written at the same time. A store that waits for its disk on every write is
# about nine times faster this way (measured in the drill); more files at once cost memory.
WRITERS = 8


@dataclass(frozen=True, slots=True)
class Target:
    """What the operator allowed."""

    replace_database: str | None = None
    merge_objects: bool = False
    deletions_file: Path | None = None
    skip_communities: bool = False


@dataclass(slots=True)
class Report:
    set_id: str
    digest: str
    data_as_of: str
    started_at: datetime
    seconds: dict[str, float] = field(default_factory=dict)
    done: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    finished_at: datetime | None = None

    def as_json(self) -> dict[str, Any]:
        finished = self.finished_at or datetime.now(UTC)
        return {
            "set_id": self.set_id,
            "digest": self.digest,
            "recovery_point": self.data_as_of,
            "started_at": self.started_at.isoformat(),
            "finished_at": finished.isoformat(),
            "recovery_seconds": round((finished - self.started_at).total_seconds(), 1),
            "seconds": self.seconds,
            "ok": not self.problems,
            "problems": self.problems,
            "done": self.done,
            **self.details,
        }


def check_set(found: FoundSet, cipher: Cipher, *, expect_digest: str | None = None) -> Manifest:
    """Read the whole set and compare every checksum in it. Changes nothing anywhere."""
    if expect_digest is not None and found.digest != expect_digest.lower():
        raise RefusedError(
            f"the digest of the set is {found.digest}, not the expected one: this is not the set "
            "that was made"
        )
    check_files(found.path, found.header)
    manifest = read_manifest(found.path, found.header, cipher)
    try:
        for _ in stored_files(found.path, found.header, manifest, cipher):
            pass
        with cipher.decrypt(found.path / DUMP) as stream:
            database.read_dump(stream)
    except BackupError as error:
        raise RefusedError(str(error)) from error
    return manifest


class Restore:
    def __init__(
        self,
        found: FoundSet,
        settings: Settings,
        objects: ObjectStore,
        cipher: Cipher,
        target: Target,
        say: Callable[[str], None],
    ) -> None:
        self._found = found
        self._settings = settings
        self._objects = objects
        self._cipher = cipher
        self._target = target
        self._say = say
        self._server = Server.from_url(settings.effective_migration_database_url)
        self._runtime = Server.from_url(settings.database_url)
        started = datetime.now(UTC)
        self._since = started
        self.report = Report(
            found.header.set_id, found.digest, found.header.data_as_of, started_at=started
        )

    def _timed(self, name: str) -> None:
        now = datetime.now(UTC)
        self.report.seconds[name] = round((now - self._since).total_seconds(), 2)
        self._since = now
        self._say(f"{name}: {self.report.seconds[name]} s")

    def run(self, *, expect_digest: str | None = None) -> Report:
        report = self.report
        manifest = check_set(self._found, self._cipher, expect_digest=expect_digest)
        occupied = self._inspect(manifest)
        self._timed("check the set")

        # From here on the target changes.
        report.done += database.prepare_target(
            self._server, manifest.database, self._runtime, replace=self._target.replace_database
        )
        with self._cipher.decrypt(self._found.path / DUMP) as stream:
            database.load(self._server, stream)
        self._compare(manifest)
        self._timed("database")
        self._write_objects(manifest, occupied)
        self._timed("stored files")
        self._migrate(manifest.schema_revision)
        self._timed("migrations")
        self._reapply_deletions()
        self._timed("deletions")
        self._revoke_access()
        self._timed("access")

        if self._target.replace_database is not None:
            self._drop_search_index()
        communities = (
            frozenset[str]()
            if self._target.skip_communities
            else frozenset(manifest.community_workspaces)
        )
        with self._server.connect(autocommit=True) as owner:
            report.details["rebuilt"] = installation.rebuild(
                self._settings, owner, communities, self._timed
            )
        if report.details["rebuilt"].get("community_indexes_failed"):
            report.problems.append("a community index could not be built; see build-graphrag-index")

        checks = installation.verify(self._settings, self._objects)
        report.details["checks"] = [check.as_json() for check in checks]
        report.problems += [f"the check of {check.name} failed" for check in checks if not check.ok]
        self._timed("verification")
        if manifest.problems:
            report.problems.append(
                f"{len(manifest.problems)} stored files were already missing or damaged when the "
                "backup was made"
            )
        report.finished_at = datetime.now(UTC)
        return report

    # ---------------------------------------------------------------- before anything changes
    def _inspect(self, manifest: Manifest) -> bool:
        """Refuse what must be refused. Returns whether the object store holds files already."""
        script = ScriptDirectory.from_config(_alembic(self._settings))
        try:
            script.get_revision(manifest.schema_revision)
        except CommandError as error:
            raise RefusedError(
                f"the set has the schema revision {manifest.schema_revision}, which this version "
                "of the application does not know; restore it with the version that made it"
            ) from error
        with self._server.connect(autocommit=True) as connection:
            database.inspect_target(
                connection,
                self._server,
                manifest.database,
                self._runtime,
                replace=self._target.replace_database,
            )
        occupied = next(iter(self._objects.keys()), None) is not None
        if occupied and not self._target.merge_objects:
            raise RefusedError(
                f"{self._objects.name} is not empty. To keep what is there and add the files that "
                "are missing or damaged, add: --merge-objects"
            )
        return occupied

    # ------------------------------------------------------------------------------ the steps
    def _compare(self, manifest: Manifest) -> None:
        """The database is the one that was backed up: every row and every rule."""
        with self._server.connect(autocommit=True) as connection:
            connection.execute("ANALYZE")
        with self._server.connect() as connection:
            counts = database.row_counts(connection)
            rules = database.catalog(connection)
        expected: dict[str, int] = manifest.database["rows"]
        wrong = {
            name: {"backup": expected.get(name), "restored": counts.get(name)}
            for name in sorted({*expected, *counts})
            if expected.get(name) != counts.get(name)
        }
        changed = database.differences(manifest.database["catalog"], rules)
        self.report.details["database"] = {
            "rows": sum(counts.values()),
            "tables": len(counts),
            "rules": sum(len(items) for items in rules.values()),
            "different_counts": wrong,
            "different_rules": changed[: installation.LISTED],
        }
        if wrong:
            self.report.problems.append(f"{len(wrong)} tables do not have their row count")
        if changed:
            self.report.problems.append(
                f"{len(changed)} rules of the schema differ from the backup (security rules, "
                "constraints or privileges)"
            )

    def _write_objects(self, manifest: Manifest, occupied: bool) -> None:
        self._objects.prepare()
        outcomes: Counter[str] = Counter(
            {"written": 0, "already_there": 0, "replaced_because_damaged": 0,
             "kept_because_newer": 0}
        )  # fmt: skip
        with ThreadPoolExecutor(WRITERS, thread_name_prefix="stored-files") as pool:
            # Never more than WRITERS files in memory, however large the set is.
            running: deque[Future[str]] = deque()
            for item, data in stored_files(
                self._found.path, self._found.header, manifest, self._cipher
            ):
                if len(running) == WRITERS:
                    outcomes[running.popleft().result()] += 1
                running.append(pool.submit(self._write_object, item, data, occupied))
            outcomes.update(future.result() for future in running)
        self.report.details["stored_files"] = dict(outcomes)

    def _write_object(self, item: StoredFile, data: bytes, occupied: bool) -> str:
        present = self._objects.read(item.key) if occupied else None
        if present is None:
            outcome = "written"
        elif hashlib.sha256(present[0]).hexdigest() == item.sha256:
            return "already_there"
        elif not item.key.startswith(IMMUTABLE_PREFIX):
            return "kept_because_newer"
        else:
            outcome = "replaced_because_damaged"
        self._objects.write(item.key, data, item.media_type)
        return outcome

    def _migrate(self, revision: str) -> None:
        config = _alembic(self._settings)
        command.upgrade(config, "head")
        head = ScriptDirectory.from_config(config).get_current_head()
        if head != revision:
            self.report.done.append(f"migrated the schema from {revision} to {head}")
        self.report.details["schema"] = {"backup": revision, "now": head}

    def _reapply_deletions(self) -> None:
        """What people deleted after the backup was made comes back with the restore, and has to
        go again before anybody can see it (SEC-DP-6)."""
        program = [sys.executable, "-m", "app.cli", "reapply-deletions"]
        if self._target.deletions_file is not None:
            program += ["--ledger-file", str(self._target.deletions_file.resolve())]
        result = _call(program)
        # One line for each deletion, and a summary at the end.
        lines = result.stdout.strip().splitlines()
        self.report.details["deletions"] = json.loads(lines[-1]) if lines else None
        if result.returncode != 0:
            self.report.problems.append(
                "deletions could not all be applied again; run reapply-deletions by hand before "
                f"anybody uses the system: {result.stderr.strip()[-500:]}"
            )

    def _revoke_access(self) -> None:
        """API tokens that were revoked and sessions that were ended after the backup was made
        would work again. The backup cannot tell which, so all of them end: people sign in once
        more, and programs need new tokens (ADR-035)."""
        result = _call([sys.executable, "-m", "app.cli", "revoke-all-access"])
        lines = result.stdout.strip().splitlines()
        self.report.details["revoked_access"] = json.loads(lines[-1]) if lines else None
        if result.returncode != 0:
            self.report.problems.append(
                "sessions and API tokens from before the restore may still work; run "
                "revoke-all-access by hand before anybody uses the system: "
                f"{result.stderr.strip()[-500:]}"
            )

    def _drop_search_index(self) -> None:
        """The old index may hold passages of papers that the restored database does not know."""
        if self._settings.vector_backend != "qdrant":
            return
        from qdrant_client import QdrantClient

        identity = embedder(self._settings).identity
        collection = chunk_index(self._settings, identity, Bm25Encoder().version).collection
        key = self._settings.qdrant_api_key
        client = QdrantClient(
            url=self._settings.qdrant_url,
            api_key=key.get_secret_value() if key else None,
            timeout=self._settings.qdrant_timeout_seconds,
        )
        try:
            if client.collection_exists(collection):
                client.delete_collection(collection)
                self.report.done.append(f"removed the old search index {collection}")
        finally:
            client.close()


def _alembic(settings: Settings) -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    url = settings.effective_migration_database_url
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    config.attributes["configure_logger"] = False
    return config


def _call(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - this interpreter and a path of the operator
        arguments, cwd=BACKEND, capture_output=True, text=True, check=False
    )

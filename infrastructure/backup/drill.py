"""The restore drill: lose everything, and get it back.

    python infrastructure/backup/drill.py [--report DIR] [--no-build] [--keep]

It starts its own PostgreSQL, object store, search index, API and worker in containers, fills two
tenants through the API, makes a backup while a paper is being processed, destroys the volumes and
restores into empty containers. Then it compares what every tenant sees with what it saw before,
and prints the measured recovery time and recovery point. On the way it tries what has to be
refused: a changed set, a set with a missing file, the wrong key, a target that is not empty. At
the end a stored file is removed: the next backup has to report it, and a restore over the damaged
installation has to bring it back.

Nothing else on the machine is touched: every container, volume and network carries the label and
the name of this run, no port is published, and all of it is removed afterwards. (After a hard kill
the runbook says how to remove what is left.) Needs Docker and Python 3.11; no packages.

To drill with a real set instead, restore it into an empty installation by the runbook
(docs/operations/backup-and-restore.md); ``restore`` marks a set it could verify.
"""

import argparse
import json
import secrets
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPOSITORY = Path(__file__).resolve().parents[2]
POSTGRES = "postgres:18.7-alpine"
OBJECTS = "rustfs/rustfs:1.0.7"
QDRANT = "qdrant/qdrant:v1.20.3"
TOOL = "research-backup:drill"
LABEL = "research-restore-drill"
SERVICES = ("postgres", "objects", "qdrant", "api", "worker")
DATA = ("postgres-data", "object-data", "qdrant-data")
GRACE_SECONDS = 120
# Kept outside the system, like the sets.
DELETIONS = "/backups/deletions.jsonl"


class DrillError(Exception):
    """The drill did not show what it has to show."""


def expect(condition: bool, what: str) -> None:
    if not condition:
        raise DrillError(what)


class Drill:
    def __init__(self, *, keep: bool) -> None:
        self.name = f"research-drill-{secrets.token_hex(3)}"
        self._keep = keep
        self._started = time.monotonic()
        # Made for this run and gone with it.
        self._owner_password = secrets.token_urlsafe(18)
        self._app_password = secrets.token_urlsafe(18)
        self._store_key = secrets.token_hex(10)
        self._store_secret = secrets.token_urlsafe(24)
        self._provider_key = secrets.token_urlsafe(24)
        self._master_key = ""
        self._recipient = ""
        self.report: dict[str, Any] = {"steps": [], "refused": {}, "seconds": {}}

    # ------------------------------------------------------------------------------- docker
    def docker(
        self, *arguments: str, given: str | None = None, allowed: tuple[int, ...] = (0,)
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(  # noqa: S603 - docker with fixed arguments
            ["docker", *arguments],  # noqa: S607
            input=given,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if allowed and result.returncode not in allowed:
            shown = " ".join(arguments[:3])
            raise DrillError(
                f"docker {shown} ended with {result.returncode}:\n"
                f"{result.stdout[-3000:]}\n{result.stderr[-3000:]}"
            )
        return result

    def say(self, line: str) -> None:
        sys.stderr.write(f"[{time.monotonic() - self._started:7.1f} s] {line}\n")
        sys.stderr.flush()

    def done(self, line: str) -> None:
        self.report["steps"].append(line)
        self.say(line)

    def _named(self, part: str) -> str:
        return f"{self.name}-{part}"

    def _common(self) -> list[str]:
        return ["--label", f"{LABEL}={self.name}", "--network", self.name]

    def settings(self) -> dict[str, str]:
        database = "@postgres:5432/research"
        return {
            "RESEARCH_ENVIRONMENT": "local",
            "RESEARCH_LOG_FORMAT": "json",
            "RESEARCH_DATABASE_URL": f"postgresql+psycopg://research_app:{self._app_password}"
            + database,
            "RESEARCH_MIGRATION_DATABASE_URL": "postgresql+psycopg://research_owner:"
            + self._owner_password
            + database,
            "RESEARCH_STORAGE_BACKEND": "s3",
            "RESEARCH_S3_ENDPOINT_URL": "http://objects:9000",
            "RESEARCH_S3_ACCESS_KEY": self._store_key,
            "RESEARCH_S3_SECRET_KEY": self._store_secret,
            "RESEARCH_QDRANT_URL": "http://qdrant:6333",
            "RESEARCH_CREDENTIALS_KEY": self._master_key,
            "RESEARCH_BACKUP_RECIPIENTS": self._recipient,
            "RESEARCH_BACKUP_RECHECK_SECONDS": "5",
            # A person who deletes something here waits for it.
            "RESEARCH_DELETION_GRACE_DAYS": "0",
            "RESEARCH_DELETION_SETTLE_SECONDS": "0",
        }

    def tool(
        self,
        *arguments: str,
        entrypoint: str | None = None,
        key: str | None = None,
        user: str | None = None,
        mounts: tuple[str, ...] = (),
        extra: dict[str, str] | None = None,
        given: str | None = None,
        allowed: tuple[int, ...] = (0,),
    ) -> subprocess.CompletedProcess[str]:
        """Run the backup image once. ``key`` names the private key it gets to see, if any."""
        command = ["run", "--rm", "--interactive", *self._common()]
        for name, value in {**self.settings(), **(extra or {})}.items():
            command += ["--env", f"{name}={value}"]
        command += ["--volume", f"{self._named('sets')}:/backups"]
        if key is not None:
            command += ["--volume", f"{self._named('keys')}:/keys:ro"]
            command += ["--env", f"RESEARCH_BACKUP_IDENTITY_FILE=/keys/{key}"]
        for mount in mounts:
            command += ["--volume", mount]
        if user is not None:
            command += ["--user", user]
        if entrypoint is not None:
            command += ["--entrypoint", entrypoint]
        return self.docker(*command, TOOL, *arguments, given=given, allowed=allowed)

    def client(self, command: str, **given: Any) -> Any:
        """What a person does with the application, over its API."""
        here = Path(__file__).resolve().parent
        support = REPOSITORY / "backend" / "tests" / "support"
        result = self.docker(
            "run", "--rm", "--interactive", *self._common(),
            "--env", f"DRILL_PROVIDER_KEY={self._provider_key}",
            "--volume", f"{here / 'drill_client.py'}:/drill/drill_client.py:ro",
            "--volume", f"{support / 'pdf.py'}:/drill/pdf.py:ro",
            "--entrypoint", "python",
            TOOL, "/drill/drill_client.py", command,
            given=json.dumps(given),
        )  # fmt: skip
        return json.loads(result.stdout)

    # ------------------------------------------------------------------------------ services
    def start_stores(self, *, to_be_lost: bool = False) -> None:
        """Empty ones, set up as the compose file does it. A database that is ``to_be_lost`` does
        not wait for the disk, which saves minutes on a slow one. The one that is restored into
        does, or the measured recovery time would be too good."""
        hurry = ("-c", "fsync=off", "-c", "full_page_writes=off") if to_be_lost else ()
        docker_files = REPOSITORY / "infrastructure" / "docker" / "postgres"
        for volume in DATA:
            self.docker("volume", "create", "--label", f"{LABEL}={self.name}", self._named(volume))
        self.docker(
            "run", "--detach", "--name", self._named("postgres"), "--network-alias", "postgres",
            *self._common(),
            "--env", "POSTGRES_USER=research_owner",
            "--env", f"POSTGRES_PASSWORD={self._owner_password}",
            "--env", "POSTGRES_DB=research",
            "--env", f"RESEARCH_APP_DB_PASSWORD={self._app_password}",
            "--volume", f"{self._named('postgres-data')}:/var/lib/postgresql",
            "--volume", f"{docker_files / 'init'}:/docker-entrypoint-initdb.d:ro",
            "--volume", f"{docker_files / 'sql'}:/opt/research/sql:ro",
            POSTGRES, *hurry,
        )  # fmt: skip
        self.docker(
            "run", "--detach", "--name", self._named("objects"), "--network-alias", "objects",
            *self._common(),
            "--env", f"RUSTFS_ACCESS_KEY={self._store_key}",
            "--env", f"RUSTFS_SECRET_KEY={self._store_secret}",
            "--volume", f"{self._named('object-data')}:/data",
            OBJECTS,
        )  # fmt: skip
        self.docker(
            "run", "--detach", "--name", self._named("qdrant"), "--network-alias", "qdrant",
            *self._common(), "--volume", f"{self._named('qdrant-data')}:/qdrant/storage", QDRANT,
        )  # fmt: skip
        # Over TCP: while the image sets itself up, its server listens on a socket only.
        self._until("PostgreSQL", "postgres", "pg_isready", "-h", "127.0.0.1", "-U",
                    "research_owner", "-d", "research")  # fmt: skip

    def start_application(self) -> None:
        for name, command in (
            ("api", ("uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0",  # noqa: S104
                     "--port", "8000")),
            ("worker", ("python", "-m", "app.worker")),
        ):  # fmt: skip
            arguments = ["run", "--detach", "--name", self._named(name), "--network-alias", name]
            for key, value in self.settings().items():
                if not key.startswith(("RESEARCH_BACKUP_", "RESEARCH_MIGRATION_")):
                    arguments += ["--env", f"{key}={value}"]
            self.docker(*arguments, *self._common(), "--entrypoint", command[0], TOOL, *command[1:])
        ready = "import urllib.request as r; r.urlopen('http://127.0.0.1:8000/api/v1/health/ready')"
        self._until("the API", "api", "python", "-c", ready)

    def _until(self, what: str, service: str, *command: str, seconds: float = 600) -> None:
        end = time.monotonic() + seconds
        while self.docker("exec", self._named(service), *command, allowed=()).returncode != 0:
            if time.monotonic() > end:
                logs = self.docker("logs", "--tail", "30", self._named(service), allowed=())
                raise DrillError(f"{what} did not get ready:\n{logs.stdout}\n{logs.stderr}")
            time.sleep(0.5)

    def sql(self, statement: str) -> str:
        return self.docker(
            "exec", self._named("postgres"), "psql", "-U", "research_owner", "-d", "research",
            "-v", "ON_ERROR_STOP=1", "-Atc", statement,
        ).stdout.strip()  # fmt: skip

    def remove(self, *kinds: str) -> None:
        """What this run made, and nothing else."""
        mine = f"label={LABEL}={self.name}"
        if "containers" in kinds:
            found = self.docker("ps", "--all", "--quiet", "--filter", mine).stdout.split()
            if found:
                self.docker("rm", "--force", "--volumes", *found)
        if "data" in kinds:
            self.docker("volume", "rm", *(self._named(volume) for volume in DATA))
        if "everything" in kinds:
            found = self.docker("volume", "ls", "--quiet", "--filter", mine).stdout.split()
            if found:
                self.docker("volume", "rm", *found)
            self.docker("network", "rm", self.name, allowed=())

    # ------------------------------------------------------------------------------ the drill
    def run(self) -> None:
        try:
            self._prepare()
            labs, before = self._live()
            created = self._back_up(labs)
            self._disaster(labs)
            self._refusals(created)
            self._recover(created, labs, before)
            self._repair(self._lost_file())
        finally:
            if self._keep:
                self.say(f"kept: docker ps --filter label={LABEL}={self.name}")
            else:
                self.remove("containers", "everything")

    def _prepare(self) -> None:
        label = f"{LABEL}={self.name}"
        self.docker("network", "create", "--label", label, self.name)
        for volume in ("sets", "keys"):
            self.docker("volume", "create", "--label", label, self._named(volume))
        self.tool("-c", "chown 10001 /backups", entrypoint="sh", user="0")
        script = (
            "for key in right wrong; do age-keygen -o /keys/$key 2>/dev/null; done; "
            "chown 10001 /keys/*; age-keygen -y /keys/right"
        )
        keys = f"{self._named('keys')}:/keys"
        self._recipient = self.tool(
            "-c", script, entrypoint="sh", user="0", mounts=(keys,)
        ).stdout.strip()
        expect(self._recipient.startswith("age1"), "a key pair was made")
        made = self.tool("-m", "app.cli", "generate-credentials-key", entrypoint="python")
        self._master_key = json.loads(made.stdout)["credentials_key"]
        self.start_stores(to_be_lost=True)
        self.tool("upgrade", "head", entrypoint="alembic")
        self.done("started an empty installation")

    def _live(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        tenants = []
        for name in ("Aster Lab", "Birch Lab"):
            slug = name.split()[0].lower()
            made = self.tool(
                "-m", "app.cli", "create-tenant", "--name", name, "--slug", slug,
                "--admin-subject", f"{slug}-admin", "--admin-name", f"{name} admin",
                entrypoint="python",
            )  # fmt: skip
            tenants.append({**json.loads(made.stdout), "name": name, "admin": f"{slug}-admin"})
        here = Path(__file__).resolve().parent
        pdf = REPOSITORY / "backend" / "tests" / "support" / "pdf.py"
        self.docker(
            "run", "--detach", "--name", self._named("provider"), "--network-alias", "provider",
            *self._common(), "--env", f"DRILL_PROVIDER_KEY={self._provider_key}",
            "--volume", f"{here / 'drill_client.py'}:/drill/client.py:ro",
            "--volume", f"{pdf}:/drill/pdf.py:ro",
            "--entrypoint", "python", TOOL, "/drill/client.py", "provider",
        )  # fmt: skip
        self.start_application()
        labs = self.client("seed", tenants=tenants)
        # As an administrator who tightened the privileges would have left it. A restore into a
        # freshly set up database must not hand them out again.
        self.sql("REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM research_app")
        self.done("two tenants uploaded papers, reviewed claims and got answers")

        # SIGTERM in the middle of the work: nothing is lost, and the worker ends by itself.
        self.client("upload", lab=labs[1], kinds=["table", "second"], marker="stopped")
        since = time.monotonic()
        self.docker("stop", "--time", str(GRACE_SECONDS), self._named("worker"))
        seconds = time.monotonic() - since
        state = self.docker(
            "inspect", "--format", "{{.State.ExitCode}}", self._named("worker")
        ).stdout.strip()
        expect(state == "0" and seconds < GRACE_SECONDS, "the worker stopped by itself")
        held = self.sql(
            "SELECT string_agg(state, ', ') FROM ingestion_jobs WHERE lease_owner IS NOT NULL"
        )
        expect(not held, f"a stopped worker holds no job, but it holds some in {held}")
        self.docker("start", self._named("worker"))
        states = self.client("wait", labs=labs)
        expect(set(states[labs[1]["name"]].values()) == {"COMPLETED"}, "the jobs were finished")
        self.report["seconds"]["worker stops after SIGTERM"] = round(seconds, 1)
        self.done("a worker that was stopped in the middle of its work handed it back")
        return labs, self.client("describe", labs=labs)

    def _back_up(self, labs: list[dict[str, Any]]) -> dict[str, Any]:
        # Some papers are in the middle of ingestion while the backup runs.
        self.unfinished = self.client(
            "upload", lab=labs[0], kinds=["sample", "second", "table"], marker="unfinished"
        )
        self.asked_at = datetime.now(UTC)
        since = time.monotonic()
        result = self.tool("create")
        created: dict[str, Any] = json.loads(result.stdout)
        self.report["seconds"]["backup"] = round(time.monotonic() - since, 1)
        self.report["backup"] = created
        expect(created["complete"] is True, "the backup is complete")
        listed = json.loads(self.tool("list").stdout)["sets"]
        expect([item["verified"] for item in listed] == [None], "a new set is not verified yet")
        checked = json.loads(self.tool("check", "latest", key="right").stdout)
        expect(checked["intact"] and checked["complete"], "the set can be read back")
        self.done(f"made and checked the set {created['set_id']}")

        # The API and the worker still run. Even an operator who names the database must not be
        # able to delete it under them.
        busy = self.tool(
            "restore", "latest", "--replace-database", "research", "--merge-objects", key="right",
            allowed=(2,),
        )  # fmt: skip
        self._refused("a target that is in use", busy, "other connections use the database")
        return created

    def _disaster(self, labs: list[dict[str, Any]]) -> None:
        self.client("wait", labs=labs)
        self.late = self.client("upload", lab=labs[0], kinds=["table"], marker="too late")
        # The backup holds a workspace that is deleted afterwards. The list of deletions is kept
        # outside the system, because its copy in the object storage is about to be lost.
        self.withdrawn = labs[0]
        self.withdrawn_files = self._files_of_the_deleted_workspace()
        expect(self.withdrawn_files > 0, "the workspace that is deleted has files")
        self.client("delete", lab=labs[0])
        listed = self.tool("-m", "app.cli", "list-deletions", entrypoint="python").stdout
        self.tool("-c", f"cat > {DELETIONS}", entrypoint="sh", given=listed)
        self.done("deleted a workspace that is in the backup, and kept the list of deletions")
        self.destroyed_at = datetime.now(UTC)
        self.docker("rm", "--force", *(self._named(service) for service in SERVICES))
        self.remove("data")
        self.done("destroyed the database, the stored files and the search index")

    def _refusals(self, created: dict[str, Any]) -> None:
        self.start_stores()
        good = f"/backups/{created['set_id']}"
        # Copies under other names, each damaged in one way.
        damage = {
            "20000101T000000Z-aaaaaa": "printf '\\125' | dd of=objects-00000.tar.age bs=1 "
            "seek=5000 conv=notrunc 2>/dev/null",
            "20000102T000000Z-bbbbbb": "rm objects-00000.tar.age",
            "20000103T000000Z-cccccc": "true",
        }
        for name, command in damage.items():
            script = (
                f"cp -r {good} /backups/{name} && cd /backups/{name} && rm -f verified.json && "
                f"sed -i s/{created['set_id']}/{name}/ set.json && {command}"
            )
            self.tool("-c", script, entrypoint="sh")
        attempts = {
            "a changed file": (
                "20000101T000000Z-aaaaaa", "right", (), "does not have its recorded checksum"),
            "a missing file": ("20000102T000000Z-bbbbbb", "right", (), "is missing"),
            "a header that was written by somebody else": (
                "20000103T000000Z-cccccc", "right", (), "do not belong together"),
            "the wrong key": (created["set_id"], "wrong", (), "cannot be decrypted"),
            "a set with another digest": (
                created["set_id"], "right", ("--expect-digest", "0" * 64), "not the expected one"),
        }  # fmt: skip
        for what, (name, key, more, reason) in attempts.items():
            result = self.tool("restore", name, *more, key=key, allowed=(2,))
            tables = self.sql(
                "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace"
            )
            expect(tables == "0", f"{what}: the target was not touched")
            self._refused(what, result, reason)
        self.tool("-c", "rm -r /backups/2000*", entrypoint="sh")

    def _refused(self, what: str, result: subprocess.CompletedProcess[str], reason: str) -> None:
        """It was refused, and for the reason that is tried here: another one proves nothing."""
        message = result.stderr.strip().splitlines()[-1]
        expect(
            reason in message, f"{what} is refused for its own reason ({reason}), not: {message}"
        )
        self.report["refused"][what] = message
        self.done(f"refused {what}")

    def _recover(
        self, created: dict[str, Any], labs: list[dict[str, Any]], before: dict[str, Any]
    ) -> None:
        since = time.monotonic()
        result = self.tool(
            "restore", created["set_id"], "--expect-digest", created["digest"],
            "--deletions-file", DELETIONS, key="right", allowed=(0, 3),
        )  # fmt: skip
        restored: dict[str, Any] = json.loads(result.stdout)
        self.report["restore"] = restored
        expect(result.returncode == 0, f"the restore verified: {result.stderr[-3000:]}")
        self.start_application()
        # The time to notice the loss and to start empty services is a person's; it is not here.
        recovery = time.monotonic() - since
        self.done("restored the set, and started the API and a worker on it")

        after = self.client(
            "describe", labs=labs, leave_out=[item["paper"] for item in self.unfinished]
        )
        for name in before:
            for part, seen in before[name].items():
                expect(after[name][part] == seen, f"{name} sees the same {part} as before")
        self.client("gone", lab=labs[0])
        self._still_deleted(restored)
        self.done("what was deleted after the backup stayed deleted")
        ended_access = restored["revoked_access"]
        expect(ended_access["people"] > 0, f"every earlier session has ended: {ended_access}")
        states = self.client("wait", labs=labs)
        mine = states[labs[0]["name"]]
        # Papers that were in the middle of ingestion at the backup are finished by the worker.
        ended = [mine.get(item["job"]) for item in self.unfinished]
        expect(set(ended) == {"COMPLETED"}, f"interrupted papers are finished: {ended}")
        expect(self.late[0]["job"] not in mine, "a paper uploaded after the backup is gone")
        self.report["search"] = self.client("search", labs=labs)
        listed = json.loads(self.tool("list").stdout)["sets"]
        expect(listed[-1]["verified"]["how"] == "restore", "the set is marked as verified")
        self.done("every tenant sees what it saw before; interrupted papers were finished")

        self.report["recovery_seconds"] = round(recovery, 1)
        point = datetime.fromisoformat(restored["recovery_point"])
        self.report["recovery_point"] = {
            "data_as_of": restored["recovery_point"],
            "seconds_after_the_backup_was_asked_for": round(
                (point - self.asked_at).total_seconds(), 1
            ),
            "lost_seconds": round((self.destroyed_at - point).total_seconds(), 1),
        }

    def _files_of_the_deleted_workspace(self) -> int:
        look = (
            "import sys; from app.core.config import get_settings; "
            "from research_backup.objects import S3Objects; "
            "keys = S3Objects(get_settings()).keys(); "
            "print(sum(key.startswith(sys.argv[1]) for key in keys))"
        )
        prefix = f"tenants/{self.withdrawn['tenant_id']}/workspaces/{self.withdrawn['withdrawn']}/"
        return int(self.tool("-c", look, prefix, entrypoint="python").stdout)

    def _still_deleted(self, restored: dict[str, Any]) -> None:
        """The backup brought the deleted workspace back, and the restore removed it again."""
        applied = restored["deletions"]
        expect(applied["deleted"] == 1, f"one deletion was applied again: {applied}")
        workspace = self.withdrawn["withdrawn"]
        rows = self.sql(f"SELECT count(*) FROM papers WHERE workspace_id = '{workspace}'")  # noqa: S608
        expect(rows == "0", "no paper of the deleted workspace is in the database")
        left = self._files_of_the_deleted_workspace()
        expect(left == 0, f"no file of the deleted workspace is stored, but {left} are")

    def _lost_file(self) -> str:
        """A stored file disappears. The next backup must say so, and must not count as good.
        Returns the last good set."""
        key = self.sql(
            "SELECT storage_key FROM document_assets a WHERE EXISTS "
            "(SELECT 1 FROM ingestion_jobs j WHERE j.asset_id = a.id) ORDER BY id LIMIT 1"
        )
        remove = (
            "import sys; from app.core.config import get_settings; "
            "from research_backup.objects import S3Objects; s = S3Objects(get_settings()); "
            "s._client.delete_object(Bucket=s._bucket, Key=sys.argv[1])"
        )
        self.tool("-c", remove, key, entrypoint="python")
        found = self.tool("verify", allowed=(3,))
        checks = {item["check"]: item for item in json.loads(found.stdout)["checks"]}
        expect(checks["stored files"]["missing"] == 1, "verify reports the missing file")
        good = json.loads(self.tool("list").stdout)["sets"][-1]["set_id"]
        made = self.tool("create", allowed=(3,))
        self.report["lost_file"] = made.stderr.strip().splitlines()
        status = json.loads(self.tool("/backups/status.json", entrypoint="cat").stdout)
        expect(status["last_attempt"]["ok"] is False, "the status file shows the failure")
        expect(status["last_success"]["set_id"] == good, "the last good set stays the last good")
        self.report["status_file"] = status
        self.done("a stored file that is missing is reported by verify and by the next backup")
        return str(good)

    def _repair(self, good: str) -> None:
        """Restore over an installation that is damaged and still has data, as an operator would:
        only when the database is named, and without touching the files that are intact."""
        for service in ("api", "worker"):
            self.docker("stop", "--time", str(GRACE_SECONDS), self._named(service))
        occupied = self.tool("restore", good, key="right", allowed=(2,))
        self._refused("a target that is not empty", occupied, "is not empty")
        result = self.tool(
            "restore", good, "--replace-database", "research", "--merge-objects", key="right",
            allowed=(0, 3),
        )  # fmt: skip
        expect(result.returncode == 0, f"the repair verified: {result.stderr[-3000:]}")
        restored = json.loads(result.stdout)
        files = restored["stored_files"]
        # The set is older than the deletion, so the files of the deleted workspace come back too.
        # Nobody names a list of deletions this time: the one next to the stored files is enough.
        expect(
            files["written"] == 1 + self.withdrawn_files and not files["replaced_because_damaged"],
            f"only the files that were not there were written: {files}",
        )
        self._still_deleted(restored)
        self.report["repair"] = {**files, "deletions": restored["deletions"]}
        self.done("restored over the damaged installation: only the missing file is back")


def markdown(report: dict[str, Any]) -> str:
    restore = report["restore"]
    backup = report["backup"]
    rows = [
        ("Set", f"`{backup['set_id']}`, schema {backup['schema_revision']}"),
        ("Rows / stored files", f"{restore['database']['rows']} / {backup['stored_files']}"),
        ("Encrypted size", f"{backup['encrypted_bytes'] / 1024:.0f} KiB"),
        ("Backup", f"{report['seconds']['backup']} s"),
        ("Recovery time (restore command to working API)", f"{report['recovery_seconds']} s"),
        ("Recovery point", f"{report['recovery_point']['data_as_of']}; "
         f"{report['recovery_point']['lost_seconds']} s of work lost"),
    ]  # fmt: skip
    lines = ["# Restore drill", "", "| Measured | |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in rows]
    lines += ["", "| Step of the restore | Seconds |", "|---|---|"]
    lines += [f"| {name} | {seconds} |" for name, seconds in restore["seconds"].items()]
    lines += ["", "| Check | Passed | Detail |", "|---|---|---|"]
    for check in restore["checks"]:
        detail = {
            key: value
            for key, value in check.items()
            if key not in {"check", "ok", "problems", "example"}
        }
        shown = ", ".join(f"{key.replace('_', ' ')}: {value}" for key, value in detail.items())
        lines.append(f"| {check['check']} | {'yes' if check['ok'] else 'NO'} | {shown} |")
    lines += ["", "| Refused, with the target untouched | Message |", "|---|---|"]
    lines += [f"| {what} | {message} |" for what, message in report["refused"].items()]
    lines += ["", "Steps:", ""]
    lines += [f"{number}. {step}" for number, step in enumerate(report["steps"], 1)]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--report", type=Path, metavar="DIR", help="also write the report there")
    parser.add_argument("--no-build", action="store_true", help=f"use the image {TOOL} as it is")
    parser.add_argument("--keep", action="store_true", help="leave the containers for a look")
    arguments = parser.parse_args()

    # A cancelled CI job or a service manager ends it this way; it still has to clean up.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    drill = Drill(keep=arguments.keep)
    started = datetime.now(UTC)
    try:
        if not arguments.no_build:
            drill.say(f"building {TOOL}")
            dockerfile = REPOSITORY / "infrastructure" / "backup" / "Dockerfile"
            drill.docker("build", "--file", str(dockerfile), "--tag", TOOL, str(REPOSITORY))
        drill.run()
    except DrillError as failure:
        sys.stderr.write(f"\nTHE DRILL FAILED: {failure}\n")
        drill.report["failed"] = str(failure)
    report = {
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        **drill.report,
    }
    text = markdown(report) if "failed" not in report else f"The drill failed: {report['failed']}\n"
    if arguments.report is not None:
        arguments.report.mkdir(parents=True, exist_ok=True)
        (arguments.report / "drill.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        (arguments.report / "drill.md").write_text(text, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stdout.write(text)
    return 1 if "failed" in report else 0


if __name__ == "__main__":
    raise SystemExit(main())

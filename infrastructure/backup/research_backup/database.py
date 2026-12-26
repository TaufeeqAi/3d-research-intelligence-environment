"""The PostgreSQL side: a consistent dump, what the restored database must look like, and the
load itself.

``pg_dump`` and ``pg_restore`` do the copying. What is added here is the comparison: the row
counts and every security rule of the schema (row-level security, policies, triggers, privileges)
are written down when the backup is made and compared after the restore, because a database can
come back with all its rows and without one of its rules.
"""

import os
import re
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import IO, Any

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from sqlalchemy import make_url

from research_backup.errors import BackupError, RefusedError

# Computed from the other tables and the stored files, and built again after a restore: the
# passages of the search index, the knowledge graph and the community index. Nothing else in
# the schema refers to them (tested), so a dump without their rows loads.
DERIVED_TABLES = (
    "document_chunks",
    "graphrag_communities",
    "graphrag_community_members",
    "graphrag_indexes",
    "kg_edges",
    "kg_nodes",
    "projection_versions",
)
# The schemas the migrations make (tested). Only these are emptied and compared: a managed server
# can have others that belong to its operator.
SCHEMAS = ("public", "purge_guard")
# Taken by a running backup, so that a second one started meanwhile stops at once.
_LOCK = 0x7265_7365_6172_6362
_BLOCK = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Server:
    """How to reach a database, without its password in what is shown or logged."""

    conninfo: str
    password: str | None
    user: str
    database: str

    @classmethod
    def from_url(cls, url: str) -> Server:
        parsed = make_url(url)
        if not parsed.username or not parsed.database:
            raise RefusedError("the database URL needs a user and a database name")
        parameters: dict[str, Any] = {key: str(value) for key, value in parsed.query.items()}
        parameters |= {
            "host": parsed.host or "127.0.0.1",
            "port": parsed.port or 5432,
            "user": parsed.username,
            "dbname": parsed.database,
        }
        password = str(parsed.password) if parsed.password is not None else None
        return cls(make_conninfo("", **parameters), password, parsed.username, parsed.database)

    def connect(self, *, autocommit: bool = False) -> psycopg.Connection[tuple[Any, ...]]:
        try:
            return psycopg.connect(
                self.conninfo, password=self.password, autocommit=autocommit, connect_timeout=10
            )
        except psycopg.OperationalError as error:
            raise RefusedError(f"the database {self.database!r} cannot be reached: {error}") from (
                error
            )

    def environment(self) -> dict[str, str]:
        """For the PostgreSQL programs. The password is not a command line argument: those can
        be read by every user of the machine."""
        environment = dict(os.environ)
        if self.password is not None:
            environment["PGPASSWORD"] = self.password
        return environment


# ------------------------------------------------------------------------------ the snapshot
@dataclass(frozen=True, slots=True)
class Snapshot:
    """One moment of the database. Everything read through it is from that moment."""

    connection: psycopg.Connection[tuple[Any, ...]]
    id: str
    taken_at: datetime
    schema_revision: str


@contextmanager
def snapshot(server: Server) -> Iterator[Snapshot]:
    with server.connect(autocommit=True) as holder:
        row = holder.execute("SELECT pg_try_advisory_lock(%s)", [_LOCK]).fetchone()
        if row is None or not row[0]:
            raise RefusedError("another backup of this database is running")
        with server.connect() as connection:
            connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            connection.read_only = True
            found = connection.execute("SELECT pg_export_snapshot(), clock_timestamp()").fetchone()
            assert found is not None  # noqa: S101 - a SELECT without FROM has one row
            revision = schema_revision(connection)
            if revision is None:
                raise RefusedError(f"{server.database!r} holds no schema of this application")
            yield Snapshot(connection, found[0], found[1], revision)
            connection.rollback()


def schema_revision(connection: psycopg.Connection[tuple[Any, ...]]) -> str | None:
    exists = connection.execute("SELECT to_regclass('public.alembic_version')").fetchone()
    if exists is None or exists[0] is None:
        return None
    row = connection.execute("SELECT version_num FROM public.alembic_version").fetchone()
    return str(row[0]) if row else None


# Written in the queries below: ACL(column) for the privileges in a fixed order, one text for the
# same meaning, and OURS for the schemas of the application. ACL(column, kind, owner) does the same
# where an empty column stands for the default privileges of that kind of object: a dump leaves out
# a list that says no more than the default.
_ACL = re.compile(r"ACL\(([\w.]+)\)")
_ACL_OR_DEFAULT = re.compile(r"ACL\(([\w.]+),\s+(.+?),\s+([\w.]+)\)", re.DOTALL)
_WITH_DEFAULT = r'coalesce(\1, acldefault((\2)::"char", \3))'
_SORTED = r"(SELECT string_agg(item::text, ',' ORDER BY item::text) FROM unnest(\1) item)"
_OURS = f"(SELECT oid FROM pg_namespace WHERE nspname IN {SCHEMAS})"  # noqa: S608 - the constant


def _written_out(query: str) -> bytes:
    query = _ACL_OR_DEFAULT.sub(_SORTED.replace(r"\1", _WITH_DEFAULT), query)
    return _ACL.sub(_SORTED, query).replace(" IN OURS", f" IN {_OURS}").encode()


def tables(connection: psycopg.Connection[tuple[Any, ...]]) -> dict[str, sql.Identifier]:
    """The tables of the application by name; those outside ``public`` with their schema."""
    query = (
        "SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.oid IN OURS AND c.relkind IN ('r', 'p') ORDER BY n.nspname, c.relname"
    )
    return {
        name if schema == "public" else f"{schema}.{name}": sql.Identifier(schema, name)
        for schema, name in connection.execute(_written_out(query))
    }


def row_counts(connection: psycopg.Connection[tuple[Any, ...]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, table in tables(connection).items():
        if name in DERIVED_TABLES:
            continue
        row = connection.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()
        counts[name] = row[0] if row else 0
    return counts


# -------------------------------------------------------------------- the rules of the schema
_CATALOG: Mapping[str, str] = {
    # Row-level security is a flag of the table; a table without it shows every tenant's rows.
    "tables": """
        SELECT c.oid::regclass || ' ' || c.relkind::text || ' owner=' || pg_get_userbyid(c.relowner)
          || ' row_security=' || c.relrowsecurity || ' forced=' || c.relforcerowsecurity
          || ' acl=' || coalesce(ACL(c.relacl, CASE c.relkind WHEN 'S' THEN 's' ELSE 'r' END,
                                     c.relowner), '-')
        FROM pg_class c WHERE c.relnamespace IN OURS
          AND c.relkind IN ('r', 'p', 'v', 'm', 'S')""",
    "columns": """
        SELECT c.oid::regclass || '.' || a.attname || ' ' || format_type(a.atttypid, a.atttypmod)
          || ' not_null=' || a.attnotnull || ' acl=' || coalesce(ACL(a.attacl), '-')
          || ' default=' || coalesce(pg_get_expr(d.adbin, d.adrelid), '-')
        FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
        LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
        WHERE c.relnamespace IN OURS AND c.relkind IN ('r', 'p', 'v')
          AND a.attnum > 0 AND NOT a.attisdropped""",
    "policies": """
        SELECT concat_ws(' ', schemaname, tablename, policyname, permissive, roles::text, cmd,
                         'using', qual, 'check', with_check)
        FROM pg_policies WHERE schemaname::regnamespace IN OURS""",
    "triggers": """
        SELECT pg_get_triggerdef(t.oid) || ' enabled=' || t.tgenabled::text
        FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
        WHERE c.relnamespace IN OURS AND NOT t.tgisinternal""",
    "constraints": """
        SELECT c.conrelid::regclass || ' ' || c.conname || ' ' || pg_get_constraintdef(c.oid)
          || ' valid=' || c.convalidated
        FROM pg_constraint c WHERE c.connamespace IN OURS""",
    "indexes": "SELECT indexdef FROM pg_indexes WHERE schemaname::regnamespace IN OURS",
    "functions": """
        SELECT p.oid::regprocedure || ' owner=' || pg_get_userbyid(p.proowner)
          || ' definition=' || md5(pg_get_functiondef(p.oid))
          || ' acl=' || coalesce(ACL(p.proacl, 'f', p.proowner), '-')
        FROM pg_proc p WHERE p.pronamespace IN OURS AND p.prokind = 'f'""",
    "privileges": """
        SELECT 'schema ' || nspname || ' ' || coalesce(ACL(nspacl, 'n', nspowner), '-')
        FROM pg_namespace WHERE oid IN OURS
        UNION ALL
        SELECT 'default ' || defaclnamespace::regnamespace || ' ' || pg_get_userbyid(defaclrole)
          || ' ' || defaclobjtype::text || ' ' || coalesce(ACL(defaclacl), '-')
        FROM pg_default_acl WHERE defaclnamespace IN OURS""",
}


def catalog(connection: psycopg.Connection[tuple[Any, ...]]) -> dict[str, list[str]]:
    """Every rule of the schema as text, independent of object ids."""
    # With an empty path every name in a definition is written with its schema.
    connection.execute("SET LOCAL search_path = pg_catalog")
    found = {
        kind: sorted(str(row[0]) for row in connection.execute(_written_out(query)))
        for kind, query in _CATALOG.items()
    }
    connection.execute("SET LOCAL search_path = public, pg_catalog")
    return found


def differences(
    expected: Mapping[str, Sequence[str]], found: Mapping[str, Sequence[str]]
) -> list[str]:
    """What is missing from or added to the rules, one line each."""
    lines: list[str] = []
    for kind in sorted({*expected, *found}):
        before, after = set(expected.get(kind, ())), set(found.get(kind, ()))
        lines += [f"{kind}: missing: {item}" for item in sorted(before - after)]
        lines += [f"{kind}: unexpected: {item}" for item in sorted(after - before)]
    return lines


def roles(connection: psycopg.Connection[tuple[Any, ...]]) -> list[dict[str, Any]]:
    """The roles that own or were granted something here. Never their passwords."""
    query = """
        WITH named AS (
          SELECT relowner AS role FROM pg_class WHERE relnamespace IN OURS
          UNION SELECT a.grantee FROM pg_class c, aclexplode(c.relacl) a
            WHERE c.relnamespace IN OURS
          UNION SELECT a.grantee FROM pg_proc p, aclexplode(p.proacl) a
            WHERE p.pronamespace IN OURS
          UNION SELECT a.grantee FROM pg_default_acl d, aclexplode(d.defaclacl) a
          UNION SELECT a.grantee FROM pg_database d, aclexplode(d.datacl) a
            WHERE d.datname = current_database())
        SELECT r.rolname, r.rolcanlogin, r.rolsuper, r.rolbypassrls,
               pg_get_userbyid((SELECT datdba FROM pg_database WHERE datname = current_database()))
                 = r.rolname,
               coalesce(has_database_privilege(r.oid, current_database(), 'CONNECT'), false)
        FROM named n JOIN pg_roles r ON r.oid = n.role ORDER BY r.rolname
        """
    cursor = connection.execute(_written_out(query))
    return [
        {
            "name": row[0],
            "login": row[1],
            "superuser": row[2],
            "bypasses_row_security": row[3],
            "owns_database": row[4],
            "may_connect": row[5],
        }
        for row in cursor
    ]


def describe(snapshot: Snapshot) -> dict[str, Any]:
    connection = snapshot.connection
    owner = connection.execute(
        "SELECT pg_get_userbyid(relowner), current_setting('server_version') FROM pg_class "
        "WHERE oid = 'public.alembic_version'::regclass"
    ).fetchone()
    assert owner is not None  # noqa: S101 - the revision was just read from this table
    return {
        "owner": owner[0],
        "server_version": owner[1],
        "rows": row_counts(connection),
        "derived": list(DERIVED_TABLES),
        "roles": roles(connection),
        "catalog": catalog(connection),
    }


# --------------------------------------------------------------------------- dump and restore
def dump(server: Server, snapshot_id: str, target: IO[bytes]) -> None:
    """``pg_dump`` of the snapshot, written to ``target``."""
    command = [
        "pg_dump",
        "--format=custom",
        f"--snapshot={snapshot_id}",
        "--no-password",
        *(f"--exclude-table-data=public.{table}" for table in DERIVED_TABLES),
        f"--dbname={server.conninfo}",
    ]
    process = _start(command, server, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    assert process.stdout is not None  # noqa: S101 - opened with a pipe
    try:
        while block := process.stdout.read(_BLOCK):
            target.write(block)
    except BaseException:
        process.kill()
        process.wait()
        raise
    _finish(process, "pg_dump")


def read_dump(source: IO[bytes]) -> None:
    """Read the whole archive and throw the result away: it proves that it can be restored."""
    command = ["pg_restore", "--file=-"]
    process = _start(command, None, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    _feed(process, source, "pg_restore")


def load(server: Server, source: IO[bytes]) -> None:
    """Restore the archive in one transaction: all of it, or nothing."""
    command = [
        "pg_restore",
        "--no-password",
        "--no-owner",
        "--exit-on-error",
        "--single-transaction",
        f"--dbname={server.conninfo}",
    ]
    process = _start(command, server, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    _feed(process, source, "pg_restore")


def _start(
    command: list[str], server: Server | None, *, stdin: int, stdout: int
) -> subprocess.Popen[bytes]:
    try:
        return subprocess.Popen(  # noqa: S603 - fixed programs, settings of the operator
            command,
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.PIPE,
            env=server.environment() if server else None,
        )
    except FileNotFoundError as error:
        raise BackupError(f"{command[0]} is not installed (PostgreSQL client programs)") from error


def _feed(process: subprocess.Popen[bytes], source: IO[bytes], name: str) -> None:
    assert process.stdin  # noqa: S101 - opened with a pipe
    try:
        while block := source.read(_BLOCK):
            process.stdin.write(block)
        process.stdin.close()
    except BrokenPipeError, ConnectionResetError, OSError:
        # The program stopped early; its own message says why.
        process.stdin = None
    except BaseException:
        process.kill()
        process.wait()
        raise
    _finish(process, name)


def _finish(process: subprocess.Popen[bytes], name: str) -> None:
    assert process.stderr  # noqa: S101 - opened with a pipe
    said = process.stderr.read().decode("utf-8", "replace").strip()
    if process.wait() != 0:
        raise BackupError(f"{name} failed: {said[-2000:]}")


# ------------------------------------------------------------------------- the empty target
def prepare_target(
    server: Server, manifest: Mapping[str, Any], runtime: Server, *, replace: str | None
) -> list[str]:
    """Roles and an empty schema, ready for :func:`load`. Returns what was done.

    Everything that can be refused is refused before the first change.
    """
    done: list[str] = []
    with server.connect(autocommit=True) as connection:
        inspect_target(connection, server, manifest, runtime, replace=replace)
        for role in manifest["roles"]:
            name = role["name"]
            if name == manifest["owner"] or _role(connection, name) is not None:
                continue
            _create_role(connection, name, runtime if name == runtime.user else None)
            done.append(f"created the role {name}")
        if tables(connection):
            for schema in SCHEMAS:
                connection.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
                )
            # The others come with the dump.
            connection.execute("CREATE SCHEMA public AUTHORIZATION pg_database_owner")
            connection.execute("GRANT USAGE ON SCHEMA public TO PUBLIC")
            done.append("removed the previous content of the database")
        # A database prepared for a new installation grants the runtime role everything on every
        # table to come. Loaded on top of that, a table whose privileges had been narrowed would
        # silently get all of them back. The dump brings its own default privileges.
        for statement in _default_privileges(connection):
            connection.execute(statement)
        database = sql.Identifier(server.database)
        connection.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database))
        for role in manifest["roles"]:
            if role["may_connect"] and role["name"] != manifest["owner"]:
                connection.execute(
                    sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                        database, sql.Identifier(role["name"])
                    )
                )
    return done


def inspect_target(
    connection: psycopg.Connection[tuple[Any, ...]],
    server: Server,
    manifest: Mapping[str, Any],
    runtime: Server,
    *,
    replace: str | None,
) -> None:
    """Raise RefusedError when the set must not be loaded here. Changes nothing."""
    if server.user != manifest["owner"]:
        raise RefusedError(
            f"the schema of this set belongs to the role {manifest['owner']!r}; connect as that "
            f"role (RESEARCH_MIGRATION_DATABASE_URL uses {server.user!r})"
        )
    major = int(str(manifest["server_version"]).split(".")[0])
    if connection.info.server_version // 10000 < major:
        raise RefusedError(f"the set comes from PostgreSQL {major}; this server is older")
    names = {role["name"] for role in manifest["roles"]}
    if runtime.user not in names or runtime.user == manifest["owner"]:
        raise RefusedError(
            f"RESEARCH_DATABASE_URL uses the role {runtime.user!r}, which the set gives no "
            f"privileges; expected one of {sorted(names - {manifest['owner']})}"
        )
    for role in manifest["roles"]:
        found = _role(connection, role["name"])
        if found is not None and role["name"] != manifest["owner"] and (found[0] or found[1]):
            raise RefusedError(
                f"the role {role['name']!r} is a superuser or bypasses row-level security here; "
                "tenant isolation would not hold. Fix the role first"
            )
    occupied = tables(connection)
    if occupied and replace != server.database:
        raise RefusedError(
            f"the database {server.database!r} is not empty ({len(occupied)} tables). To delete "
            f"everything in it and restore, add: --replace-database {server.database}"
        )
    busy = connection.execute(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
        "AND pid <> pg_backend_pid() AND backend_type = 'client backend'"
    ).fetchone()
    if busy and busy[0]:
        raise RefusedError(
            f"{busy[0]} other connections use the database {server.database!r}; stop the API and "
            "the workers first"
        )


def _role(connection: psycopg.Connection[tuple[Any, ...]], name: str) -> tuple[Any, ...] | None:
    return connection.execute(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s", [name]
    ).fetchone()


def _create_role(
    connection: psycopg.Connection[tuple[Any, ...]], name: str, login: Server | None
) -> None:
    """A role that can never see past row-level security. Only the runtime role of the settings
    can log in; passwords are not part of a set, so another role gets one from the operator."""
    limits = sql.SQL("NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION")
    role = sql.Identifier(name)
    try:
        if login is not None and login.password:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} {}").format(
                    role, sql.Literal(login.password), limits
                )
            )
        else:
            connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN {}").format(role, limits))
    except psycopg.errors.InsufficientPrivilege as error:
        raise RefusedError(
            f"the role {name!r} does not exist and this connection may not create it; create it "
            "as an administrator (docs/operations/backup-and-restore.md, step 4)"
        ) from error


def _default_privileges(connection: psycopg.Connection[tuple[Any, ...]]) -> list[sql.Composed]:
    kinds = {"r": "TABLES", "S": "SEQUENCES", "f": "FUNCTIONS", "T": "TYPES"}
    rows = connection.execute(
        "SELECT DISTINCT d.defaclobjtype::text, CASE WHEN a.grantee = 0 THEN NULL "
        "ELSE pg_get_userbyid(a.grantee) END "
        "FROM pg_default_acl d, aclexplode(d.defaclacl) a "
        "WHERE d.defaclnamespace = 'public'::regnamespace "
        "AND pg_get_userbyid(d.defaclrole) = current_user"
    ).fetchall()
    return [
        sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON {} FROM {}").format(
            sql.SQL(kinds[kind]), sql.Identifier(grantee) if grantee else sql.SQL("PUBLIC")
        )
        for kind, grantee in rows
        if kind in kinds
    ]

"""Disposable PostgreSQL verification harness (V12).

Provides isolated, ephemeral-schema PostgreSQL connections for real database
transaction, rollback, and concurrent locking verification without Django
application models, production migrations, or SQLite fallbacks.
"""

import re
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import django
import psycopg
from django.conf import settings
from psycopg import sql

ALLOWED_TEST_DB_NAME = "paced_test"
ALLOWED_TEST_DB_NAMES = frozenset({"paced_test", "test_paced_test"})
ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
REQUIRED_POSTGRES_ENGINE = "django.db.backends.postgresql"
ISOLATED_SCHEMA_PATTERN = re.compile(r"^verify_[0-9a-f]{16}$")

DEFAULT_STATEMENT_TIMEOUT_MS = 10_000
DEFAULT_LOCK_TIMEOUT_MS = 5_000


class UnsafeDatabaseTargetError(RuntimeError):
    """Raised when the harness refuses to touch an unsafe database target."""


@dataclass(frozen=True, slots=True)
class DisposablePostgresConfig:
    dbname: str
    host: str
    port: int
    user: str
    password: str

    def conninfo_kwargs(self) -> dict[str, Any]:
        return {
            "dbname": self.dbname,
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": self.password,
        }


@dataclass(frozen=True, slots=True)
class PostgresVerificationEvidence:
    database_name: str
    schema_name: str
    postgres_server_version: str
    postgres_server_version_num: int
    postgres_full_version: str
    django_version: str
    psycopg_version: str
    backend_pids: tuple[int, int]


def generate_isolated_schema_name() -> str:
    return f"verify_{uuid4().hex[:16]}"


def validate_isolated_schema_name(schema_name: object) -> str:
    if not isinstance(schema_name, str) or not ISOLATED_SCHEMA_PATTERN.match(
        schema_name
    ):
        raise UnsafeDatabaseTargetError(
            "Schema name must match '^verify_[0-9a-f]{16}$'; refusing to "
            f"operate on '{schema_name}'."
        )
    return schema_name


def validate_disposable_postgres_target(
    db_config: Mapping[str, Any],
) -> DisposablePostgresConfig:
    """Fail-closed guard preventing accidental production or SQLite access."""
    if not isinstance(db_config, Mapping):
        raise UnsafeDatabaseTargetError("Database configuration must be a mapping.")

    engine = db_config.get("ENGINE")
    if engine != REQUIRED_POSTGRES_ENGINE:
        raise UnsafeDatabaseTargetError(
            f"Verification harness requires PostgreSQL ({REQUIRED_POSTGRES_ENGINE}); "
            f"refusing engine '{engine}' (no SQLite or mock fallback)."
        )

    dbname = db_config.get("NAME")
    if dbname not in ALLOWED_TEST_DB_NAMES:
        raise UnsafeDatabaseTargetError(
            f"Verification harness requires disposable database "
            f"'{ALLOWED_TEST_DB_NAME}'; refusing '{dbname}'."
        )

    host = db_config.get("HOST")
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise UnsafeDatabaseTargetError(
            f"Verification harness requires a loopback host; refusing '{host}'."
        )

    raw_port = db_config.get("PORT")
    if isinstance(raw_port, bool):
        raise UnsafeDatabaseTargetError("Database port must be a valid integer.")
    try:
        port = int(raw_port)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise UnsafeDatabaseTargetError(
            f"Database port must be numeric; got '{raw_port}'."
        ) from exc
    if not (1 <= port <= 65535):
        raise UnsafeDatabaseTargetError(f"Database port out of range: {port}.")

    user = db_config.get("USER")
    password = db_config.get("PASSWORD")
    if not isinstance(user, str) or not user.strip():
        raise UnsafeDatabaseTargetError("Database USER must be non-empty.")
    if not isinstance(password, str) or not password.strip():
        raise UnsafeDatabaseTargetError("Database PASSWORD must be non-empty.")

    return DisposablePostgresConfig(
        dbname=dbname,
        host=host,
        port=port,
        user=user,
        password=password,
    )


def resolve_test_postgres_config() -> DisposablePostgresConfig:
    default_db = settings.DATABASES.get("default")
    if default_db is None:
        raise UnsafeDatabaseTargetError("Django DATABASES['default'] is missing.")
    return validate_disposable_postgres_target(default_db)


def _open_scoped_connection(
    config: DisposablePostgresConfig,
    schema_name: str,
    *,
    statement_timeout_ms: int,
    lock_timeout_ms: int,
) -> psycopg.Connection[Any]:
    conn = psycopg.connect(**config.conninfo_kwargs(), autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            row = cur.fetchone()
            if row is None or row[0] not in ALLOWED_TEST_DB_NAMES:
                raise UnsafeDatabaseTargetError(
                    f"Connected to unexpected database '{row[0] if row else None}'; "
                    "aborting immediately."
                )
            cur.execute(
                sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
            )
            cur.execute(
                "SELECT set_config('statement_timeout', %s, false)",
                (f"{statement_timeout_ms}ms",),
            )
            cur.execute(
                "SELECT set_config('lock_timeout', %s, false)",
                (f"{lock_timeout_ms}ms",),
            )
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


class PostgresVerificationHarness:
    """Manages an isolated PostgreSQL schema and two independent connections."""

    def __init__(
        self,
        *,
        config: DisposablePostgresConfig,
        schema_name: str,
        admin_conn: psycopg.Connection[Any],
        conn_a: psycopg.Connection[Any],
        conn_b: psycopg.Connection[Any],
    ) -> None:
        self.config = config
        self.schema_name = schema_name
        self._admin_conn = admin_conn
        self.conn_a = conn_a
        self.conn_b = conn_b
        self._closed = False
        self.initial_public_tables: frozenset[str] = self.public_table_names()
        self.initial_public_table_count: int = len(self.initial_public_tables)

    def backend_pid(self, conn: psycopg.Connection[Any]) -> int:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_backend_pid()")
            row = cur.fetchone()
            assert row is not None
            return int(row[0])

    def collect_evidence(self) -> PostgresVerificationEvidence:
        pid_a = self.backend_pid(self.conn_a)
        pid_b = self.backend_pid(self.conn_b)
        with self._admin_conn.cursor() as cur:
            cur.execute("SELECT current_database(), version()")
            db_row = cur.fetchone()
            assert db_row is not None
            cur.execute("SHOW server_version")
            sv_row = cur.fetchone()
            assert sv_row is not None
            cur.execute("SHOW server_version_num")
            svn_row = cur.fetchone()
            assert svn_row is not None

        return PostgresVerificationEvidence(
            database_name=str(db_row[0]),
            schema_name=self.schema_name,
            postgres_server_version=str(sv_row[0]),
            postgres_server_version_num=int(svn_row[0]),
            postgres_full_version=str(db_row[1]),
            django_version=django.get_version(),
            psycopg_version=psycopg.__version__,
            backend_pids=(pid_a, pid_b),
        )

    def create_aggregate_probe_table(self, table_name: str = "aggregate_probe") -> None:
        """Create a disposable test-only table inside the isolated schema."""
        if not re.match(r"^[a-z][a-z0-9_]{0,62}$", table_name):
            raise ValueError(f"Invalid probe table name: {table_name!r}")
        with self._admin_conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    CREATE TABLE {}.{} (
                        id UUID PRIMARY KEY,
                        label TEXT NOT NULL,
                        version BIGINT NOT NULL CHECK (version >= 1)
                    )
                    """
                ).format(
                    sql.Identifier(self.schema_name),
                    sql.Identifier(table_name),
                )
            )
        self._admin_conn.commit()

    def wait_until_lock_waiting(
        self,
        blocked_pid: int,
        *,
        timeout_seconds: float = 3.0,
        poll_interval_seconds: float = 0.02,
    ) -> bool:
        """Deterministically observe via pg_stat_activity when a peer backend is
        blocked waiting on a PostgreSQL lock.
        """
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            with self._admin_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT wait_event_type, wait_event
                    FROM pg_stat_activity
                    WHERE pid = %s
                    """,
                    (blocked_pid,),
                )
                row = cur.fetchone()
            self._admin_conn.rollback()
            if row is not None and row[0] == "Lock":
                return True
            time.sleep(poll_interval_seconds)
        return False

    def public_table_names(self) -> frozenset[str]:
        with self._admin_conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                """
            )
            return frozenset(str(row[0]) for row in cur.fetchall())

    def public_table_count(self) -> int:
        return len(self.public_table_names())

    def public_schema_unchanged(self) -> bool:
        return self.public_table_names() == self.initial_public_tables

    def schema_exists(self, schema_name: str | None = None) -> bool:
        target = schema_name or self.schema_name
        with self._admin_conn.cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM information_schema.schemata
                    WHERE schema_name = %s
                )
                """,
                (target,),
            )
            row = cur.fetchone()
            assert row is not None
            return bool(row[0])

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for conn in (self.conn_a, self.conn_b):
            try:
                if not conn.closed:
                    conn.rollback()
            except Exception:
                pass
            finally:
                if not conn.closed:
                    conn.close()
        try:
            if not self._admin_conn.closed:
                with self._admin_conn.cursor() as cur:
                    cur.execute(
                        sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                            sql.Identifier(self.schema_name)
                        )
                    )
                self._admin_conn.commit()
        finally:
            if not self._admin_conn.closed:
                self._admin_conn.close()


@contextmanager
def open_postgres_verification_harness(
    *,
    db_config: Mapping[str, Any] | None = None,
    schema_name: str | None = None,
    statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
    lock_timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS,
) -> Iterator[PostgresVerificationHarness]:
    """Open an isolated, self-cleaning PostgreSQL verification harness."""
    config = (
        validate_disposable_postgres_target(db_config)
        if db_config is not None
        else resolve_test_postgres_config()
    )
    resolved_schema = validate_isolated_schema_name(
        schema_name if schema_name is not None else generate_isolated_schema_name()
    )

    admin_conn = psycopg.connect(**config.conninfo_kwargs(), autocommit=False)
    conn_a: psycopg.Connection[Any] | None = None
    conn_b: psycopg.Connection[Any] | None = None
    harness: PostgresVerificationHarness | None = None

    try:
        with admin_conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            row = cur.fetchone()
            if row is None or row[0] not in ALLOWED_TEST_DB_NAMES:
                raise UnsafeDatabaseTargetError(
                    f"Connected to unexpected database '{row[0] if row else None}'."
                )
            cur.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(resolved_schema))
            )
        admin_conn.commit()

        conn_a = _open_scoped_connection(
            config,
            resolved_schema,
            statement_timeout_ms=statement_timeout_ms,
            lock_timeout_ms=lock_timeout_ms,
        )
        conn_b = _open_scoped_connection(
            config,
            resolved_schema,
            statement_timeout_ms=statement_timeout_ms,
            lock_timeout_ms=lock_timeout_ms,
        )
        harness = PostgresVerificationHarness(
            config=config,
            schema_name=resolved_schema,
            admin_conn=admin_conn,
            conn_a=conn_a,
            conn_b=conn_b,
        )
        yield harness
    finally:
        if harness is not None:
            harness.close()
        else:
            for c in (conn_a, conn_b):
                if c is not None and not c.closed:
                    c.close()
            if not admin_conn.closed:
                try:
                    admin_conn.rollback()
                    with admin_conn.cursor() as cur:
                        cur.execute(
                            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                                sql.Identifier(resolved_schema)
                            )
                        )
                    admin_conn.commit()
                finally:
                    admin_conn.close()

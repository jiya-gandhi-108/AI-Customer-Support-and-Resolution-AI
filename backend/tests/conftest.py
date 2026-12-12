import os

import pytest
from sqlalchemy import create_engine, text

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("LOG_JSON", "false")
os.environ.setdefault("SLA_SWEEP_INTERVAL_SECONDS", "0")  # tests run sweeps explicitly
os.environ.setdefault("STORAGE_DIR", "/tmp/resolveai-test-storage")

# A dedicated, disposable database. CI points this at a pgvector/pgvector:pg16 service.
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://resolveai:resolveai@localhost:5432/resolveai_test"
)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL


def _sync_url(url: str) -> str:
    return url.replace("+asyncpg", "+psycopg")


def _admin_url(url: str) -> str:
    base, _, _ = _sync_url(url).rpartition("/")
    return f"{base}/postgres"


@pytest.fixture(scope="session")
def database_available() -> bool:
    try:
        eng = create_engine(_admin_url(TEST_DATABASE_URL), isolation_level="AUTOCOMMIT")
        with eng.connect() as c:
            c.execute(text("SELECT 1"))
        eng.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def pgvector_available(database_available: bool) -> bool:
    if not database_available:
        return False
    eng = create_engine(_admin_url(TEST_DATABASE_URL), isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        ok = c.execute(text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).scalar()
    eng.dispose()
    return bool(ok)


@pytest.fixture(scope="session")
def migrated_db(pgvector_available: bool):
    """Fresh database with all migrations applied. Skipped when Postgres+pgvector is unavailable."""
    if not pgvector_available:
        pytest.skip("PostgreSQL with the pgvector extension is required (run via docker compose or CI)")
    from alembic import command
    from alembic.config import Config

    from app.core.config import get_settings

    db_name = TEST_DATABASE_URL.rsplit("/", 1)[1]
    admin = create_engine(_admin_url(TEST_DATABASE_URL), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{db_name}"'))
    admin.dispose()

    get_settings.cache_clear()
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")
    yield cfg


# ----------------------------------------------------------------------------- API test infrastructure

os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")

_AUDIT_TRIGGER_SQL = [
    """CREATE OR REPLACE FUNCTION audit_logs_block_mutation() RETURNS trigger AS $$
    BEGIN RAISE EXCEPTION USING MESSAGE = 'audit_logs is append-only: ' || TG_OP || ' rejected'; END;
    $$ LANGUAGE plpgsql""",
    "CREATE TRIGGER audit_logs_no_update_delete BEFORE UPDATE OR DELETE ON audit_logs "
    "FOR EACH ROW EXECUTE FUNCTION audit_logs_block_mutation()",
]


def _install_vector_shim(eng) -> None:
    """TEST-ONLY stand-in for pgvector in sandboxes where the extension can't be installed.

    `vector` becomes a text domain holding '[x,y,...]' (pgvector's wire format) and `<=>` a SQL cosine-distance
    function, so retrieval code runs unchanged. The HNSW index is skipped. CI always uses real pgvector and the real
    migrations (skips are forbidden there), so production behaviour is still verified.
    """
    from pgvector.sqlalchemy import Vector
    from sqlalchemy.ext.compiler import compiles

    from app.models.knowledge import Embedding

    @compiles(Vector, "postgresql")
    def _compile_vector(element, compiler, **kw):  # noqa: ARG001
        return "vector"

    for idx in list(Embedding.__table__.indexes):
        if idx.name == "ix_embeddings_vector_hnsw":
            Embedding.__table__.indexes.discard(idx)
    with eng.begin() as c:
        c.execute(text("CREATE DOMAIN vector AS text"))
        c.execute(
            text(
                "CREATE FUNCTION _vec(text) RETURNS float8[] LANGUAGE sql IMMUTABLE AS "
                "$$ SELECT string_to_array(trim(both '[]' from $1), ',')::float8[] $$"
            )
        )
        c.execute(
            text(
                "CREATE FUNCTION _vec_cosine_distance(a text, b text) RETURNS float8 LANGUAGE sql IMMUTABLE AS $$ "
                "SELECT 1 - (SELECT sum(x * y) FROM unnest(_vec(a), _vec(b)) AS t(x, y)) / "
                "NULLIF(sqrt((SELECT sum(x * x) FROM unnest(_vec(a)) AS u(x))) * "
                "sqrt((SELECT sum(y * y) FROM unnest(_vec(b)) AS w(y))), 0) $$"
            )
        )
        c.execute(text("CREATE OPERATOR <=> (LEFTARG = text, RIGHTARG = text, FUNCTION = _vec_cosine_distance)"))


@pytest.fixture(scope="session")
def app_db(database_available: bool, pgvector_available: bool, request):
    """Database for API tests.

    With pgvector (CI, docker compose) this is the real migrated schema. Without it (minimal sandboxes) the
    schema is built from the models with a test-only pgvector shim (see `_install_vector_shim`). CI forbids skips,
    so the real migration path is always exercised there.
    """
    if pgvector_available:
        return request.getfixturevalue("migrated_db")
    if not database_available:
        pytest.skip("PostgreSQL is required for API tests")
    import uuid as _uuid

    import app.models  # noqa: F401
    from app.core.config import get_settings
    from app.core.permissions import SYSTEM_ROLE_PERMISSIONS
    from app.db.base import Base

    db_name = TEST_DATABASE_URL.rsplit("/", 1)[1]
    admin = create_engine(_admin_url(TEST_DATABASE_URL), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{db_name}"'))
    admin.dispose()
    get_settings.cache_clear()
    eng = create_engine(_sync_url(TEST_DATABASE_URL))
    _install_vector_shim(eng)
    Base.metadata.create_all(eng)
    with eng.begin() as c:
        for stmt in _AUDIT_TRIGGER_SQL:
            c.execute(text(stmt))
        for name, spec in SYSTEM_ROLE_PERMISSIONS.items():
            c.execute(
                text("INSERT INTO roles (id, name, description, permissions, is_system) VALUES (:i, :n, :d, :p, true)"),
                {
                    "i": _uuid.uuid5(_uuid.NAMESPACE_URL, f"resolveai:role:{name}"),
                    "n": name,
                    "d": spec["description"],
                    "p": sorted(spec["permissions"]),
                },
            )
    eng.dispose()
    return None


@pytest.fixture
async def client(app_db):
    import httpx

    from app.core.ratelimit import close_redis, get_redis
    from app.db.session import dispose_engine
    from app.main import create_app

    await close_redis()
    for key in await get_redis().keys("rl:*"):
        await get_redis().delete(key)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await dispose_engine()
    await close_redis()


@pytest.fixture(autouse=True)
def _offline_dns(monkeypatch):
    """Tests run without network: integration hosts resolve to a public documentation address, except names under
    .internal, which resolve to a private one (used by the SSRF tests)."""
    from app.integrations import netguard

    monkeypatch.setattr(
        netguard, "_resolve", lambda host: ["10.0.0.5"] if host.endswith(".internal") else ["93.184.216.34"]
    )
    # No real HTTP from integrations in tests: unmocked calls get a 503 (tests that need answers install a mock).
    import httpx

    from app.integrations import providers

    providers.set_transport(httpx.MockTransport(lambda request: httpx.Response(503, json={"error": "offline test"})))
    yield
    providers.set_transport(None)

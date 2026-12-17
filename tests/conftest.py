"""
Test infrastructure for the Oráculo API.

Uses an in-memory SQLite database (shared-cache, ver nota mas abajo) so tests
son herméticos y rápidos. All routers/servicios import SessionCloud at module
level, so we patch each namespace.
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from unittest.mock import patch
from fastapi.testclient import TestClient

# ─── In-memory test database ────────────────────────────────────────────────
#
# Fase AAA-Ola3 (3b): "sqlite:///:memory:" + StaticPool fuerza a que TODAS las
# Session (sin importar cuántas SessionCloud() distintas se abran) compartan
# la MISMA conexión DBAPI física. Eso rompe cualquier código real que abra una
# sesión anidada mientras otra tiene un SAVEPOINT activo (ej.
# purgatory.py::run_match_bulk_task hace db.begin_nested() y, dentro,
# LogisticsService.get_landing_price abre su propio "with SessionCloud()") -
# provoca "OperationalError: no such savepoint" solo en el entorno de test,
# nunca en producción (Postgres da una conexión física real por sesión).
#
# El fix estándar de SQLAlchemy/SQLite para esto: modo "shared cache" con URI,
# que da a cada Session su PROPIA conexión física real (como en producción)
# mientras todas siguen viendo los mismos datos en memoria. Se usa NullPool
# (nunca reutiliza/una sola conexión) + una conexión "keepalive" mantenida
# abierta durante toda la sesión de tests, porque una DB en memoria con
# shared-cache se destruye en cuanto se cierra su ÚLTIMA conexión — sin la
# keepalive, cualquier hueco entre checkouts de conexión borraría los datos.

TEST_DB_URI = "file:oraculo_test_db?mode=memory&cache=shared&uri=true"
TEST_ENGINE = create_engine(
    f"sqlite:///{TEST_DB_URI}",
    connect_args={"check_same_thread": False, "uri": True},
    poolclass=NullPool,
)
_TEST_DB_KEEPALIVE_CONN = TEST_ENGINE.connect()  # nunca se cierra hasta el fin de la suite

_TestSession = sessionmaker(bind=TEST_ENGINE, autocommit=False, autoflush=False)

# Every router namespace that calls SessionCloud() directly
_SESSION_TARGETS = [
    "src.interfaces.api.routers.admin.SessionCloud",
    "src.interfaces.api.routers.products.SessionCloud",
    "src.interfaces.api.routers.collection.SessionCloud",
    "src.interfaces.api.routers.purgatory.SessionCloud",
    "src.interfaces.api.routers.dashboard.SessionCloud",
    "src.interfaces.api.routers.users.SessionCloud",
    "src.interfaces.api.routers.system.SessionCloud",
    "src.interfaces.api.routers.vault.SessionCloud",
    "src.interfaces.api.routers.logistics.SessionCloud",
    "src.interfaces.api.routers.auth.SessionCloud",
    "src.interfaces.api.routers.showcase.SessionCloud",
    "src.interfaces.api.routers.scrapers.SessionCloud",
    "src.interfaces.api.routers.wallapop_jobs.SessionCloud",
    "src.interfaces.api.deps.SessionCloud",
    "src.application.services.logistics_service.SessionCloud",
    "src.application.services.vault_service.SessionCloud",
    "src.application.services.nexus_service.SessionCloud",
    "src.application.services.excel_manager.SessionCloud",
    "src.infrastructure.scrapers.pipeline.SessionCloud",
    "src.infrastructure.scrapers.wallapop_manual_importer.SessionCloud",
    "src.application.services.vinted_hunter_service.SessionCloud",
    "src.application.services.oci_retail_scheduler.SessionCloud",
    "src.application.services.market_analytics_service.SessionCloud",
    "src.application.services.budget_optimizer_service.SessionCloud",
    "src.application.services.github_quota_service.SessionCloud",
    "src.application.services.nexus_vintage_service.SessionCloud",
    "src.application.services.telegram_oracle_ai.SessionCloud",
    "src.infrastructure.services.telegram_listener.SessionCloud",
    "src.application.jobs.daily_scan.SessionLocal",
    "scripts.seed_logistics.SessionCloud",
    # Grimorio MOTU: evita que /api/lore, el lifespan y la replica dual toquen la BD real.
    "src.interfaces.api.routers.lore.SessionCloud",
    # El lifespan importa SessionCloud desde database_cloud en cada arranque: sin este parche
    # el auto-sembrado del Grimorio escribiria en la BD real. (main.SessionCloud NO se parchea:
    # `_resolve_session_cloud` lo usa para detectar parches propios de cada test.)
    "src.infrastructure.database_cloud.SessionCloud",
    "src.infrastructure.database.SessionLocal",
]

# ─── Shared constants ────────────────────────────────────────────────────────

from src.core.config import settings

API_KEY = settings.ORACULO_API_KEY
EXTENSION_KEY = settings.EXTENSION_API_KEY

ADMIN_HEADERS = {
    "X-API-Key": API_KEY,
    "X-Device-ID": "test-device-admin",
    "X-Device-Name": "Test Runner",
}

# Headers de un dispositivo que TODAVÍA no ha sido aprobado manualmente.
# Úsalo para probar el camino "pendiente de aprobación" (403).
DEVICE_HEADERS = {
    "X-Device-ID": "test-device-user",
    "X-Device-Name": "Test Runner",
}


# ─── Session-scoped fixtures ─────────────────────────────────────────────────

@pytest.fixture(scope="session")
def client():
    """
    FastAPI TestClient backed by an in-memory SQLite database.
    Patches are started before the app is imported so that startup code
    (ensure_scrapers_registered) already uses the test DB.
    """
    import src.domain.models
    from src.domain.models import Base
    from datetime import datetime, timedelta
    from src.application.services.currency_service import CurrencyService

    # Pre-calentar caché de divisas para hermeticidad offline
    CurrencyService._cache = {
        "rate": 0.92,
        "expiry": datetime.max
    }

    Base.metadata.create_all(bind=TEST_ENGINE)

    active = []
    for target in _SESSION_TARGETS:
        p = patch(target, _TestSession)
        p.start()
        active.append(p)

    from scripts.seed_logistics import seed_logistics
    with _TestSession() as db:
        seed_logistics(db)

    # Suppress init_cloud_db so it doesn't touch any SQLite file
    p_init = patch("src.infrastructure.database_cloud.init_cloud_db", return_value=None)
    p_init.start()
    active.append(p_init)

    # Hermetic isolation: prevent live Telegram polling (409 Conflict) and VintedSentinel background loop during tests
    from unittest.mock import AsyncMock
    p_tg = patch(
        "src.infrastructure.services.telegram_listener.TelegramListener.start_polling",
        new=AsyncMock(return_value=None),
    )
    p_tg.start()
    active.append(p_tg)

    p_vs = patch(
        "src.application.services.vinted_sentinel_service.VintedSentinelService.start",
        return_value=None,
    )
    p_vs.start()
    active.append(p_vs)

    p_oci = patch(
        "src.application.services.oci_retail_scheduler.OciRetailSchedulerService.start",
        return_value=None,
    )
    p_oci.start()
    active.append(p_oci)

    from src.interfaces.api.main import app
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c

    for p in active:
        p.stop()
    Base.metadata.drop_all(bind=TEST_ENGINE)


@pytest.fixture(scope="session")
def test_user(client):
    """Register a viewer user once and return its credentials."""
    payload = {"username": "testviewer", "email": "viewer@test.com", "password": "viewer-pass-123"}
    resp = client.post("/api/auth/register", json=payload)
    assert resp.status_code == 200, resp.text
    return payload


@pytest.fixture(scope="session")
def viewer_token(client, test_user):
    """JWT token for the viewer test user."""
    resp = client.post("/api/auth/login", json={"email": test_user["email"], "password": test_user["password"]})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


@pytest.fixture(scope="session")
def bearer(viewer_token):
    """Authorization header with viewer JWT."""
    return {"Authorization": f"Bearer {viewer_token}"}


@pytest.fixture(scope="session")
def admin_user(client):
    """Create an admin-role user via the service-to-service admin endpoint."""
    payload = {"username": "testadmin", "email": "admin@test.com", "password": "admin-pass-789", "role": "admin"}
    resp = client.post("/api/admin/users/create", headers={"X-API-Key": API_KEY}, json=payload)
    assert resp.status_code == 200, resp.text
    return payload


@pytest.fixture(scope="session")
def admin_bearer(client, admin_user):
    """Authorization header with an admin JWT (real login, not the API-key bypass)."""
    resp = client.post("/api/auth/login", json={"email": admin_user["email"], "password": admin_user["password"]})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture(scope="session")
def authorized_device_headers(client):
    """
    Headers for a device that has gone through the REAL approval flow:
    1. First request registers it as pending (is_authorized=False).
    2. An admin (service API key) approves it via /api/admin/devices/{id}/authorize.
    No API key is embedded in the returned headers — device auth alone is enough
    afterwards, matching what a real browser sends post-approval.
    """
    device_id = "test-device-approved"
    headers = {"X-Device-ID": device_id, "X-Device-Name": "Test Runner"}

    # 1. Trigger registration (expected 403 — pending approval)
    client.get("/api/dashboard/stats", headers=headers)

    # 2. Approve it as an admin would (service-to-service API key)
    resp = client.post(
        f"/api/admin/devices/{device_id}/authorize",
        headers={"X-API-Key": API_KEY},
    )
    assert resp.status_code == 200, resp.text

    return headers

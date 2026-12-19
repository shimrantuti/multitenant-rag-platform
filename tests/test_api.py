import io
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.main import app
from app.db.session import engine
from app.db.base import Base
from app.models import tenant, document  # noqa: F401


@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_database():
    # ASGITransport does not run the app lifespan, so create the schema here.
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    yield


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def get_token(client: AsyncClient, org_name: str, email: str, password: str) -> str:
    """Sign up (ignored if the user already exists), then log in and return the JWT."""
    signup = await client.post(
        "/auth/signup",
        json={"org_name": org_name, "email": email, "password": password},
    )
    assert signup.status_code in (200, 201, 400)
    login = await client.post(
        "/auth/login",
        data={"username": email, "password": password},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


@pytest.mark.asyncio
async def test_health_check(client: AsyncClient):
    res = await client.get("/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "healthy"
    assert data["database"] == "connected"
    assert data["redis"] == "connected"


@pytest.mark.asyncio
async def test_unauthenticated_access_blocked(client: AsyncClient):
    res_docs = await client.get("/documents/")
    assert res_docs.status_code == 401

    res_chat = await client.post("/chat/ask", json={"question": "What is WFH?", "top_k": 3})
    assert res_chat.status_code == 401

@pytest.mark.asyncio
async def test_upload_rejects_invalid_extension(client: AsyncClient):
    token = await get_token(
        client, "Test Org Upload", "upload_test@example.com", "StrongPassword123!"
    )

    fake_exe = io.BytesIO(b"MZ fake binary")
    res = await client.post(
        "/documents/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("malware.exe", fake_exe, "application/octet-stream")},
    )
    assert res.status_code == 400
    assert "Only .pdf and .txt" in res.json()["detail"]
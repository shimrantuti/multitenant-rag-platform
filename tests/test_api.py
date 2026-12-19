import io
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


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
    signup = await client.post(
        "/auth/signup",
        json={
            "org_name": "Test Org Upload",
            "email": "upload_test@example.com",
            "password": "StrongPassword123!",
        },
    )
    if signup.status_code == 400:
        login = await client.post(
            "/auth/login",
            data={"username": "upload_test@example.com", "password": "StrongPassword123!"},
        )
        token = login.json()["access_token"]
    else:
        assert signup.status_code in (200, 201)
        token = signup.json()["access_token"]

    fake_exe = io.BytesIO(b"MZ fake binary")
    res = await client.post(
        "/documents/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("malware.exe", fake_exe, "application/octet-stream")},
    )
    assert res.status_code == 400
    assert "Only .pdf and .txt" in res.json()["detail"]


@pytest.mark.asyncio
async def test_tenant_isolation_between_two_orgs(client: AsyncClient):
    org_a_signup = await client.post(
        "/auth/signup",
        json={"org_name": "Acme HR", "email": "hr_a@example.com", "password": "Password123!"},
    )
    token_a = (
        org_a_signup.json()["access_token"]
        if False
        else (
            await client.post(
                "/auth/login",
                data={"username": "hr_a@example.com", "password": "Password123!"},
            )
        ).json()["access_token"]
    )

    org_b_signup = await client.post(
        "/auth/signup",
        json={"org_name": "Beta IT", "email": "it_b@example.com", "password": "Password123!"},
    )
    token_b = (
        org_b_signup.json()["access_token"]
        if False
        else (
            await client.post(
                "/auth/login",
                data={"username": "it_b@example.com", "password": "Password123!"},
            )
        ).json()["access_token"]
    )

    policy_a = io.BytesIO(b"WFH Policy at Acme: Employees get 3 days work from home per week.")
    up_res = await client.post(
        "/documents/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files={"file": ("acme_wfh.txt", policy_a, "text/plain")},
    )
    assert up_res.status_code == 201

    list_b = await client.get(
        "/documents/",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert list_b.status_code == 200
    filenames_b = [d["filename"] for d in list_b.json()]
    assert "acme_wfh.txt" not in filenames_b


@pytest.mark.asyncio
async def test_rate_limit_returns_429(client: AsyncClient):
    signup = await client.post(
        "/auth/signup",
        json={"org_name": "RateLimit Org", "email": "rl_test@example.com", "password": "Password123!"},
    )
    token = (
        signup.json()["access_token"]
        if signup.status_code in (200, 201)
        else (
            await client.post(
                "/auth/login",
                data={"username": "rl_test@example.com", "password": "Password123!"},
            )
        ).json()["access_token"]
    )

    statuses = []
    for _ in range(12):
        r = await client.post(
            "/chat/ask",
            headers={"Authorization": f"Bearer {token}"},
            json={"question": "What is SSO?", "top_k": 1},
        )
        statuses.append(r.status_code)

    assert 429 in statuses


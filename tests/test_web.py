"""Serving the built web app, using a throwaway dist folder."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from twiggy.app import create_app

BROWSER = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


@pytest.fixture
def dist(tmp_path):
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<title>the web app</title>", encoding="utf8")
    (folder / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf8")
    (folder / "favicon.svg").write_text("<svg/>", encoding="utf8")
    (tmp_path / "secret.txt").write_text("outside dist", encoding="utf8")
    return folder


@pytest.fixture
def settings(settings, dist):
    """The shared settings, pointed at the throwaway dist. Also used by the `server` fixture."""
    return dataclasses.replace(settings, web_dist=str(dist))


@pytest.mark.parametrize("path", ["/", "/index.html", "/orders", "/orders/abc123", "/profile?x=1"])
def test_pages(client, path):
    response = client.get(path, headers=BROWSER)
    assert response.status_code == 200 and "the web app" in response.text
    assert response.headers["cache-control"] == "no-cache"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    for rule in ("default-src 'self'", "object-src 'none'", "base-uri 'self'", "form-action 'self'"):
        assert rule in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "same-origin"


def test_the_root_needs_no_accept_header_and_answers_head(client):
    assert "the web app" in client.get("/").text
    assert client.head("/").status_code == 200


def test_assets_and_public_files(client):
    script = client.get("/assets/index-abc123.js")
    assert script.text == "console.log(1)" and "immutable" in script.headers["cache-control"]
    assert "javascript" in script.headers["content-type"]
    assert script.headers["x-content-type-options"] == "nosniff"
    icon = client.get("/favicon.svg")
    assert icon.status_code == 200 and icon.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("path", [
    "/assets/missing.js", "/assets/missing", "/assets", "/missing.png",
    "/..%2Fsecret.txt", "/assets/..%2F..%2Fsecret.txt", "/%2e%2e/secret.txt", "/..%5Csecret.txt",
    "/assets/%00", "/mcp/anything", "/.well-known/anything",
])  # fmt: skip
def test_no_page_and_nothing_outside_dist(client, path):
    response = client.get(path, headers=BROWSER)
    assert response.status_code == 404
    assert "the web app" not in response.text and "outside dist" not in response.text


def test_a_request_that_does_not_want_a_page_gets_404(client):
    assert client.get("/orders", headers={"accept": "application/json"}).status_code == 404
    assert client.post("/orders", headers=BROWSER).status_code == 404


@pytest.mark.parametrize("path", ["/api", "/api/", "/api/nothing", "/api/cart/nothing"])
def test_unknown_api_paths_are_json_404s(client, path):
    for response in (client.get(path, headers=BROWSER), client.post(path)):
        assert response.status_code == 404
        assert response.json()["code"] == "NOT_FOUND"


def test_known_api_paths_still_work(client):
    assert client.get("/api/cart", headers=BROWSER).status_code == 401
    assert client.get("/api/health").json()["status"] == "ok"


@pytest.mark.parametrize(("path", "status"), [("/api/health", 200), ("/api/cart", 401), ("/api/nothing", 404)])
def test_api_answers_are_not_stored(client, path, status):
    response = client.get(path)
    assert response.status_code == status and response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "same-origin"


@pytest.mark.parametrize("path", ["/docs", "/redoc"])
def test_there_are_no_docs_pages(client, path):
    assert "swagger" not in client.get(path, headers=BROWSER).text.lower()
    assert client.get(path).status_code == 404


def test_health_without_data(settings, tmp_path):
    empty = dataclasses.replace(settings, database_url=f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    app = create_app(empty)
    response = TestClient(app).get("/api/health")
    assert response.status_code == 503 and response.json() == {"status": "unavailable"}
    app.state.sessions.kw["bind"].dispose()


@pytest.mark.parametrize("folder", ["nothing-here", "."])
def test_without_a_built_web_app(settings, dist, folder):
    app = create_app(dataclasses.replace(settings, web_dist=str(dist.parent / folder)))
    client = TestClient(app, base_url="https://testserver")
    for path in ("/", "/orders", "/secret.txt"):
        assert client.get(path, headers=BROWSER).status_code == 404
    assert client.get("/api/nothing").json()["code"] == "NOT_FOUND"
    app.state.sessions.kw["bind"].dispose()


def test_mcp_is_untouched(server, eval_token, mcp_calls):
    """Over a real server: the 401s, the OAuth metadata and a tool call, with the web app present."""
    import httpx

    for headers in (BROWSER, {**BROWSER, "authorization": "Bearer made-up"}):
        for response in (httpx.get(f"{server}/mcp", headers=headers), httpx.post(f"{server}/mcp", headers=headers)):
            assert response.status_code == 401 and "the web app" not in response.text
            assert "content-security-policy" not in response.headers
    metadata = httpx.get(f"{server}/.well-known/oauth-protected-resource/mcp", headers=BROWSER)
    assert metadata.status_code == 200 and metadata.json()["resource"].endswith("/mcp")
    (cart,) = mcp_calls(eval_token(), [("view_cart", {})])
    assert cart.structured_content["total"] == 0

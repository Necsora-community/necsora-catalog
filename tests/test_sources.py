"""GitHub source against a fake GitHub API (no network)."""

import httpx

from catalog.sources import GitHubSource, LocalSource, Release, normalize_path

FILES = {
    ("identity", "abc123", "component.yaml"): "kind: Component\n",
    ("identity", "abc123", "api/openapi.yaml"): "openapi: 3.1.0\n",
}


def fake_github(request: httpx.Request) -> httpx.Response:
    path, params = request.url.path, request.url.params
    assert request.headers["authorization"] == "Bearer token-1"
    if path == "/orgs/necsora/repos":
        page = int(params["page"])
        if page == 1:
            repos = [{"name": f"repo-{i:03d}", "archived": False} for i in range(99)]
            repos.append({"name": "old", "archived": True})
            return httpx.Response(200, json=repos)
        return httpx.Response(200, json=[{"name": "identity", "archived": False}])
    if path.startswith("/repos/necsora/") and path.endswith("/tags"):
        if "/identity/" in path:
            return httpx.Response(
                200,
                json=[
                    {"name": "v0.1.0", "commit": {"sha": "abc123"}},
                    {"name": "nightly", "commit": {"sha": "fff000"}},
                ],
            )
        return httpx.Response(200, json=[])
    if path.startswith("/repos/necsora/identity/contents/"):
        file = path.removeprefix("/repos/necsora/identity/contents/")
        text = FILES.get(("identity", params["ref"], file))
        assert request.headers["accept"] == "application/vnd.github.raw+json"
        return httpx.Response(200, text=text) if text else httpx.Response(404, json={})
    return httpx.Response(404, json={})


def make_source() -> GitHubSource:
    client = httpx.Client(
        base_url="https://api.github.test", transport=httpx.MockTransport(fake_github)
    )
    return GitHubSource("necsora", "token-1", client=client)


def test_github_lists_semver_releases_across_pages():
    releases = make_source().list_releases()
    assert releases == [Release("identity", "v0.1.0", "0.1.0", "abc123")]


def test_github_reads_files_at_the_release_commit():
    source = make_source()
    release = Release("identity", "v0.1.0", "0.1.0", "abc123")
    assert source.read_text(release, "./api/openapi.yaml") == "openapi: 3.1.0\n"
    assert source.read_text(release, "missing.json") is None
    assert source.read_text(release, "../../etc/passwd") is None


def test_paths_cannot_escape_the_repository():
    assert normalize_path("./api/openapi.yaml") == "api/openapi.yaml"
    assert normalize_path("events/../api/x.yaml") == "api/x.yaml"
    assert normalize_path("../secret") is None


def test_local_source_commit_changes_with_content(tmp_path):
    folder = tmp_path / "identity" / "v1.0.0"
    folder.mkdir(parents=True)
    (folder / "component.yaml").write_text("a")
    source = LocalSource(tmp_path)
    before = source.list_releases()[0].commit
    (folder / "component.yaml").write_text("b")
    assert source.list_releases()[0].commit != before

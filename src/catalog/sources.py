"""Where component releases come from: GitHub in production, a local folder for development
and tests. Both expose the same small interface used by the indexer."""

from __future__ import annotations

import hashlib
import logging
import posixpath
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx
from necsora_conventions import normalize_tag

logger = logging.getLogger(__name__)

MANIFEST = "component.yaml"


@dataclass(frozen=True)
class Release:
    repository: str
    tag: str
    version: str  # tag without the leading "v"
    commit: str


def normalize_path(ref: str) -> str | None:
    """'./api/openapi.yaml' -> 'api/openapi.yaml'; paths escaping the repository -> None."""
    path = posixpath.normpath(ref.lstrip("/"))
    if path.startswith("..") or path == ".":
        return None
    return path


class ComponentSource(Protocol):
    def list_releases(self, repository: str | None = None) -> list[Release]:
        """Semver-tagged releases, of one repository or of all of them."""
        ...

    def read_text(self, release: Release, path: str) -> str | None:
        """A file at the release commit, or None when it does not exist."""
        ...


class LocalSource:
    """Releases laid out on disk as ``<root>/<repository>/<tag>/<files>``.

    The commit of a release is a hash of its files, so editing a release folder is seen
    as a moved tag, like on GitHub."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _commit(self, folder: Path) -> str:
        digest = hashlib.sha1()
        for file in sorted(p for p in folder.rglob("*") if p.is_file()):
            digest.update(str(file.relative_to(folder)).encode())
            digest.update(file.read_bytes())
        return digest.hexdigest()

    def list_releases(self, repository: str | None = None) -> list[Release]:
        if not self.root.is_dir():
            return []
        repos = [self.root / repository] if repository else sorted(self.root.iterdir())
        releases = []
        for repo in repos:
            if not repo.is_dir():
                continue
            for tag_dir in sorted(repo.iterdir()):
                version = normalize_tag(tag_dir.name)
                if tag_dir.is_dir() and version:
                    releases.append(
                        Release(repo.name, tag_dir.name, version, self._commit(tag_dir))
                    )
        return releases

    def read_text(self, release: Release, path: str) -> str | None:
        clean = normalize_path(path)
        if clean is None:
            return None
        file = self.root / release.repository / release.tag / clean
        return file.read_text(encoding="utf-8") if file.is_file() else None


class GitHubSource:
    """Releases from the repositories of a GitHub organization (semver tags only)."""

    def __init__(
        self,
        organization: str,
        token: str | None = None,
        *,
        api_url: str = "https://api.github.com",
        client: httpx.Client | None = None,
    ) -> None:
        self.organization = organization
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.client = client or httpx.Client(base_url=api_url, headers=headers, timeout=20)
        if client is not None:
            self.client.headers.update(headers)

    def _paginate(self, url: str) -> list[dict]:
        items: list[dict] = []
        page = 1
        while True:
            response = self.client.get(url, params={"per_page": 100, "page": page})
            response.raise_for_status()
            batch = response.json()
            items.extend(batch)
            if len(batch) < 100:
                return items
            page += 1

    def _repositories(self) -> list[str]:
        repos = self._paginate(f"/orgs/{self.organization}/repos")
        return sorted(r["name"] for r in repos if not r.get("archived") and not r.get("disabled"))

    def list_releases(self, repository: str | None = None) -> list[Release]:
        releases = []
        for repo in [repository] if repository else self._repositories():
            try:
                tags = self._paginate(f"/repos/{self.organization}/{repo}/tags")
            except httpx.HTTPStatusError as exc:
                logger.warning("Cannot list tags", extra={"repository": repo, "error": str(exc)})
                continue
            for tag in tags:
                version = normalize_tag(tag["name"])
                if version:
                    releases.append(Release(repo, tag["name"], version, tag["commit"]["sha"]))
        return releases

    def read_text(self, release: Release, path: str) -> str | None:
        clean = normalize_path(path)
        if clean is None:
            return None
        response = self.client.get(
            f"/repos/{self.organization}/{release.repository}/contents/{clean}",
            params={"ref": release.commit},
            headers={"Accept": "application/vnd.github.raw+json"},
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.text

"""Optional real sources, off by default: this machine's vital signs and a GitHub repository's commits.

Both only read. GitHub is contacted with GET requests alone, so a read-only token (or none, for public repos) is enough.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from .world import metric

TIMEOUT_S = 3  # a slow or absent source must never hold up a demo

log = logging.getLogger("cairn.live")


class HostMetrics:
    every = 15

    def __init__(self):
        import psutil
        self.ps, self.name = psutil, "host-" + re.sub(r"[^a-z0-9-]", "-", socket.gethostname().lower())[:40]
        psutil.cpu_percent()  # the first reading only sets the reference point

    def describe(self): return f"host metrics from {self.name}"

    def read(self, now: datetime) -> dict:
        ps = self.ps
        return {"sources": [{"service": self.name, "origin": "LIVE", "detail": "psutil on this machine"}],
                "metrics": [metric(now, self.name, "cpu_percent", ps.cpu_percent()), metric(now, self.name, "memory_percent", ps.virtual_memory().percent),
                            metric(now, self.name, "disk_percent", ps.disk_usage("/").percent)]}


class GitHubCommits:
    every = 120

    def __init__(self, repo: str, token="", service="", client=None):
        import httpx
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo): raise ValueError("CAIRN_GITHUB_REPO must look like owner/name")
        self.repo, self.service, self.seen = repo, service or repo.split("/")[1], set()
        head = {"Accept": "application/vnd.github+json"} | ({"Authorization": f"Bearer {token}"} if token else {})
        self.http = client or httpx.Client(base_url="https://api.github.com", headers=head, timeout=TIMEOUT_S)
        self.etag = ""

    def describe(self): return f"commits from github.com/{self.repo}"

    def _get(self, path, **params):
        r = self.http.get(path, params=params)
        r.raise_for_status()
        return r.json()

    def read(self, now: datetime) -> dict:
        rows = []
        r = self.http.get(f"/repos/{self.repo}/commits", params={"per_page": 5}, headers={"If-None-Match": self.etag} if self.etag else {})
        if r.status_code == 304: return {}  # nothing new, and it does not count against the rate limit
        r.raise_for_status(); self.etag = r.headers.get("etag", "")
        for c in r.json():
            if c["sha"] in self.seen: continue
            files = self._get(f"/repos/{self.repo}/commits/{c['sha']}").get("files", [])[:20]
            rows.append({"ts": datetime.fromisoformat(c["commit"]["committer"]["date"].replace("Z", "+00:00")), "sha": c["sha"][:10], "author": c["commit"]["author"]["name"],
                         "service": self.service, "message": c["commit"]["message"][:500], "files": [f["filename"] for f in files],
                         "diff": "\n".join(f.get("patch", "") for f in files)[:8000], "origin": "LIVE"})
            self.seen.add(c["sha"])
        own = [{"service": self.service, "origin": "LIVE", "detail": f"github.com/{self.repo}"}] if self.service == self.repo.split("/")[1] else []
        return {"commits": rows, "sources": own} if rows else {}


def origin_repo(root: Path = Path(__file__).resolve().parents[2]) -> str:
    """owner/name of this checkout's GitHub remote, or an empty string."""
    try: text = (root / ".git" / "config").read_text()
    except OSError: return ""
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?\s*$", text, re.M)
    return m[1] if m else ""


class LiveSources:
    def __init__(self, sources):
        self.sources, self.due = sources, {id(s): 0.0 for s in sources}
        self.kept: deque[tuple[str, dict]] = deque(maxlen=20_000)

    @classmethod
    def from_env(cls):
        out = []
        if os.getenv("CAIRN_LIVE_HOST", "0") == "1": out.append(HostMetrics())
        repo = os.getenv("CAIRN_GITHUB_REPO", "").strip()
        if repo == "auto": repo = origin_repo()
        if repo: out.append(GitHubCommits(repo, os.getenv("CAIRN_GITHUB_TOKEN", ""), os.getenv("CAIRN_GITHUB_SERVICE", "")))
        return cls(out) if out else None

    def describe(self): return [s.describe() for s in self.sources]

    async def collect(self, now: datetime) -> dict:
        batch: dict[str, list] = {}
        for s in self.sources:
            if time.monotonic() < self.due[id(s)]: continue
            self.due[id(s)] = time.monotonic() + s.every
            try: got = await asyncio.wait_for(asyncio.to_thread(s.read, now), TIMEOUT_S * 2)
            except Exception as e:  # a source that is down must not stop the pipeline
                log.warning("%s unavailable: %s", s.describe(), type(e).__name__); continue
            for t, rows in got.items():
                batch.setdefault(t, []).extend(rows)
                self.kept.extend((t, r) for r in rows)
        return batch

    def replay(self) -> dict:
        out: dict[str, list] = {}
        for t, r in self.kept: out.setdefault(t, []).append(r)
        return out

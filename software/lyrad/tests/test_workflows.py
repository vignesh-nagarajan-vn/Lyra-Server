import json

import httpx
import pytest
from test_tools import OWNER, make_lyra

from lyrad.config import NotesDigestCfg, RepoWatcherCfg
from lyrad.workflows import NotesDigest, RepoWatcher

pytestmark = pytest.mark.anyio


class FakeGitHub:
    def __init__(self):
        self.commits = [{"sha": "c1", "commit": {"message": "first"}}]
        self.prs = []
        self.diff_requests = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if req.headers.get("accept") == "application/vnd.github.diff":
            self.diff_requests.append(p)
            return httpx.Response(200, text=f"diff for {p}\n+print('x')\n")
        if p == "/repos/o/r":
            return httpx.Response(200, json={"default_branch": "main"})
        if p == "/repos/o/r/commits":
            return httpx.Response(200, json=list(reversed(self.commits)))  # newest first
        if p == "/repos/o/r/pulls":
            return httpx.Response(200, json=self.prs)
        return httpx.Response(404)


async def test_repo_watcher(tmp_path, example_cfg):
    review = {"summary": "looks fine", "findings": []}
    lyra, provider = make_lyra(tmp_path, example_cfg)
    provider.replies = [json.dumps(review)] * 10
    gh = FakeGitHub()
    w = RepoWatcher(lyra, RepoWatcherCfg(enabled=True, repos=["o/r"], max_reviews_per_poll=5),
                    "ghp_x", transport=httpx.MockTransport(gh))
    assert await w.poll_once() == 1  # first poll: latest commit only
    assert provider.calls[-1]["key"] == "sk-bg" and provider.calls[-1]["model"] == "lyra-main"
    assert await w.poll_once() == 0
    gh.commits += [{"sha": "c2", "commit": {"message": "second"}},
                   {"sha": "c3", "commit": {"message": "third\n\nbody"}}]
    gh.prs = [{"number": 7, "title": "Add search", "head": {"sha": "p1"}}]
    assert await w.poll_once() == 3
    assert gh.diff_requests[-3:] == ["/repos/o/r/commits/c2", "/repos/o/r/commits/c3",
                                     "/repos/o/r/pulls/7"]
    got = lyra.reviews(OWNER, "o/r")["reviews"]
    assert [r["title"] for r in got][:1] == ["#7 Add search"]
    assert {r["sha"] for r in got} == {"c1", "c2", "c3", "p1"}
    gh.prs[0]["head"]["sha"] = "p2"  # new push to the PR
    assert await w.poll_once() == 1


async def test_notes_digest(tmp_path, example_cfg):
    notes = tmp_path / "notes"
    (notes / "algo").mkdir(parents=True)
    (notes / "algo" / "dijkstra.md").write_text("Dijkstra uses a priority queue.")
    (notes / "todo.txt").write_text("buy fans")
    (notes / ".obsidian").mkdir()
    (notes / ".obsidian" / "x.md").write_text("ignored")
    (notes / "img.png").write_bytes(b"\x89PNG")
    lyra, provider = make_lyra(tmp_path, example_cfg)
    provider.replies = [json.dumps({"summary": "Shortest paths with a heap.",
                                    "key_terms": ["Dijkstra", "priority queue"]}),
                        json.dumps({"summary": "A todo list.", "key_terms": ["fans"]})]
    d = NotesDigest(lyra, NotesDigestCfg(enabled=True, path=str(notes)))
    assert await d.scan_once() == 2
    assert all(c.get("model") in ("lyra-bulk", "lyra-embed") for c in provider.calls)
    assert await d.scan_once() == 0  # unchanged files are skipped
    hits = (await lyra.search(OWNER, "dijkstra priority queue", "notes", k=1))["results"]
    assert hits[0]["source"] == "algo/dijkstra.md"
    (notes / "todo.txt").unlink()
    await d.scan_once()
    assert lyra.store.note_paths() == ["algo/dijkstra.md"]

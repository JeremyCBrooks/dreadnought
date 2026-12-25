"""Which commit a running game was built from, and where that is shown."""

import asyncio
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import build_info
import web.db as db
from engine.game_state import Engine
from tests.test_title_state import FakeConsole
from ui.title_state import TitleState

ROOT = Path(__file__).resolve().parent.parent
COMMIT = "0123456789abcdef0123456789abcdef01234567"
OTHER = "f" * 40


@pytest.fixture(autouse=True)
def _no_build_argument(monkeypatch):
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    build_info.commit.cache_clear()
    yield
    build_info.commit.cache_clear()


def _git_dir(root: Path, head: str, **files: str) -> Path:
    git = root / ".git"
    git.mkdir()
    (git / "HEAD").write_text(f"{head}\n")
    for name, content in files.items():
        path = git / name.replace("__", "/").replace("packed_refs", "packed-refs")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


class TestCommit:
    def test_it_is_where_the_checked_out_branch_points(self, tmp_path):
        root = _git_dir(tmp_path, "ref: refs/heads/main", refs__heads__main=f"{COMMIT}\n", refs__heads__x=OTHER)
        assert build_info.read_commit(root) == COMMIT

    def test_a_branch_can_be_packed(self, tmp_path):
        packed = (
            f"# pack-refs with: peeled fully-peeled sorted\n{OTHER} refs/heads/not/main\n{COMMIT} refs/heads/main\n"
        )
        root = _git_dir(tmp_path, "ref: refs/heads/main", packed_refs=packed)
        assert build_info.read_commit(root) == COMMIT

    def test_a_loose_branch_is_newer_than_a_packed_one(self, tmp_path):
        root = _git_dir(
            tmp_path, "ref: refs/heads/main", refs__heads__main=COMMIT, packed_refs=f"{OTHER} refs/heads/main\n"
        )
        assert build_info.read_commit(root) == COMMIT

    def test_a_commit_can_be_checked_out_directly(self, tmp_path):
        assert build_info.read_commit(_git_dir(tmp_path, COMMIT)) == COMMIT

    def test_without_a_repository_it_is_unknown(self, tmp_path):
        assert build_info.read_commit(tmp_path) is None

    def test_a_branch_without_a_commit_is_unknown(self, tmp_path):
        assert build_info.read_commit(_git_dir(tmp_path, "ref: refs/heads/main")) is None

    def test_a_worktree_is_unknown_rather_than_an_error(self, tmp_path):
        (tmp_path / ".git").write_text("gitdir: elsewhere\n")
        assert build_info.read_commit(tmp_path) is None

    def test_a_build_argument_settles_it(self, monkeypatch):
        monkeypatch.setenv("GIT_COMMIT", COMMIT)
        assert build_info.commit() == COMMIT

    @pytest.mark.parametrize("argument", ["", "main", "<b>"])
    def test_a_build_argument_that_is_no_commit_is_passed_over(self, argument, monkeypatch):
        monkeypatch.setattr(build_info, "read_commit", lambda root: OTHER)
        monkeypatch.setenv("GIT_COMMIT", argument)
        assert build_info.commit() == OTHER


class TestLabel:
    def test_it_is_the_short_commit(self, monkeypatch):
        monkeypatch.setenv("GIT_COMMIT", COMMIT)
        assert build_info.label() == "build 0123456"

    def test_it_says_when_the_commit_is_unknown(self, monkeypatch):
        monkeypatch.setattr(build_info, "read_commit", lambda root: None)
        assert build_info.label() == "build unknown"


class TestWhereItIsShown:
    @pytest.fixture
    def client(self, tmp_path, monkeypatch):
        monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
        asyncio.run(db.init_db())
        from web.server import app

        with TestClient(app) as c:
            yield c

    def test_the_server_reports_it(self, client, monkeypatch):
        monkeypatch.setenv("GIT_COMMIT", COMMIT)
        response = client.get("/version")
        assert response.json() == {"commit": COMMIT, "label": "build 0123456"}
        assert response.headers["cache-control"] == "no-store"  # or a page could show the build before this one

    @pytest.mark.parametrize("page", ["index", "portal", "play", "watch"])
    def test_every_page_shows_it(self, page, client):
        html = client.get(f"/{page}.html").text
        assert 'id="version"' in html
        assert '<script src="version.js"></script>' in html
        assert "/version" in client.get("/version.js").text

    def test_the_title_screen_shows_it(self, monkeypatch):
        monkeypatch.setenv("GIT_COMMIT", COMMIT)
        console, engine = FakeConsole(), Engine()
        TitleState().on_render(console, engine)
        shown = next(p for p in console.prints if p["string"] == "build 0123456")
        assert 0 <= shown["y"] < engine.CONSOLE_HEIGHT


class TestImage:
    def test_only_what_names_the_commit_is_let_into_the_image(self):
        lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        kept = {line for line in lines if line.startswith("!")}
        assert ".git/*" in lines and ".git/" not in lines
        assert kept == {"!.git/HEAD", "!.git/packed-refs", "!.git/refs/heads"}  # no history, no config
        assert lines.index(".git/*") < min(lines.index(line) for line in kept)

    def test_the_build_argument_reaches_the_game(self):
        runtime_stage = (ROOT / "Dockerfile").read_text(encoding="utf-8").split(" AS runtime")[1].splitlines()
        assert 'ARG GIT_COMMIT=""' in runtime_stage
        assert "ENV GIT_COMMIT=$GIT_COMMIT" in runtime_stage

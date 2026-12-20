"""!version: where the commit comes from, and what the reply says."""
import subprocess

import pytest

import config


def test_env_sha_wins():
    assert config._read_commit_sha(env={"COMMIT_SHA": " abc1234def \n"}) == "abc1234def"


@pytest.mark.parametrize("env", [{}, {"COMMIT_SHA": ""}, {"COMMIT_SHA": "unknown"}])
def test_falls_back_to_git_checkout(tmp_path, env):
    run = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True,  # noqa: E731
                                    capture_output=True, text=True)
    run("init", "-q")
    run("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
        "commit", "-q", "--allow-empty", "-m", "x")
    head = run("rev-parse", "HEAD").stdout.strip()
    assert config._read_commit_sha(env=env, root=str(tmp_path)) == head


def test_unknown_without_env_or_git(tmp_path, monkeypatch):
    # GIT_CEILING_DIRECTORIES stops git walking up into a real repo above tmp.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert config._read_commit_sha(env={}, root=str(tmp_path)) == "unknown"


def test_build_time(tmp_path):
    assert config._read_build_time(root=str(tmp_path)) is None
    (tmp_path / ".build_time").write_text("1766200000\n")
    assert config._read_build_time(root=str(tmp_path)) == 1766200000
    (tmp_path / ".build_time").write_text("garbage")
    assert config._read_build_time(root=str(tmp_path)) is None


def test_format_version():
    pytest.importorskip("discord")
    from admin import format_version

    sha = "0d88574aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    out = format_version(sha, 1766200000, boot_time=1000.0, now=1000.0 + 3725)
    assert "`0d88574`" in out
    assert f"<{config.REPO_URL}/commit/{sha}>" in out
    assert "Built <t:1766200000:F> (<t:1766200000:R>)" in out
    assert "1 hour, 2 minutes, 5 seconds" in out

    out = format_version("unknown", None, boot_time=0.0, now=60.0)
    assert "unknown" in out and "/commit/" not in out and "Built" not in out

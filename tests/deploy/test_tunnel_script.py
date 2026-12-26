import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
DOCKER = r"""#!/bin/sh
echo "$NIGHTSHIFT_PUBLIC_URL $*" >>"$CALLS"
case "$*" in
*logs*)
    echo 'INF |  https://old-stale-name.trycloudflare.com  |'
    echo 'INF |  https://calm-river-tree.trycloudflare.com  |'
    echo 'ERR failed to request https://api.trycloudflare.com/tunnel'
    ;;
*config*) echo '          "published": "9000",' ;;
esac
"""


@pytest.fixture
def run(tmp_path: Path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "bin").mkdir()
    shutil.copy(ROOT / "scripts/tunnel.sh", tmp_path / "scripts")
    docker = tmp_path / "bin/docker"
    docker.write_text(DOCKER)
    docker.chmod(0o755)

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        path = f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"
        env = {"PATH": path, "CALLS": str(tmp_path / "calls")}
        return subprocess.run([tmp_path / "scripts/tunnel.sh", *args], capture_output=True, text=True, env=env)

    return run


def test_start_and_stop_keep_the_public_url_in_step(run, tmp_path):
    env = tmp_path / ".env"
    env.write_text("NIGHTSHIFT_PUBLIC_URL=http://localhost:9000\nNIGHTSHIFT_OWNER_PASSWORD='a|b&c'\n")

    started = run()
    assert "MCP URL: https://calm-river-tree.trycloudflare.com/mcp" in started.stdout
    assert env.read_text() == (
        "NIGHTSHIFT_PUBLIC_URL=https://calm-river-tree.trycloudflare.com\nNIGHTSHIFT_OWNER_PASSWORD='a|b&c'\n"
    )
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert (tmp_path / "calls").read_text().splitlines()[-1].strip() == "compose up -d --wait app"

    assert run("stop").returncode == 0
    assert "NIGHTSHIFT_PUBLIC_URL=http://localhost:9000\n" in env.read_text()


def test_refuses_to_replace_a_permanent_address(run, tmp_path):
    settings = "NIGHTSHIFT_PUBLIC_URL=https://nightshift.example.com\n"
    (tmp_path / ".env").write_text(settings)
    assert run().returncode == 1
    assert (tmp_path / ".env").read_text() == settings
    assert not (tmp_path / "calls").exists()


def test_needs_settings_first(run):
    result = run()
    assert result.returncode == 1
    assert "init.sh" in result.stderr

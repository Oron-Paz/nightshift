import json
import os
import pty
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[2]
FAKES = ("docker", "curl", "uname", "sleep", "open", "pmset", "df")
TOOLS = (
    *("sh", "awk", "basename", "cat", "chmod", "cp", "cut", "date", "dirname", "git", "grep", "head", "ls", "mkdir"),
    *("mktemp", "mv", "od", "rm", "sed", "sort", "stty", "tail", "tr"),
)


class Machine:
    def __init__(self, tmp_path: Path):
        self.home = tmp_path / "fake"
        self.bin = self.home / "bin"
        self.bin.mkdir(parents=True)
        self.project = tmp_path / "project"
        self.use(self.project)
        for name in TOOLS:
            path = shutil.which(name, path="/usr/bin:/bin")
            assert path, name
            (self.bin / name).symlink_to(path)
        main = (
            f"import sys\nsys.path.append({str(Path(__file__).parent)!r})\nimport fake_programs\nfake_programs.main()\n"
        )
        for name in FAKES:
            (self.bin / name).write_text(f"#!{sys.executable} -IS\n{main}")
            (self.bin / name).chmod(0o755)
        (self.home / "calls").touch()
        self.state: dict[str, Any] = {
            "system": "Linux",
            "docker": "",
            "compose_version": "2.39.1",
            "memory": 8_000_000_000,
            "free_mb": 50_000,
            "folder": "",
            "volume": False,
            "image": "",
            "previous_image": None,
            "app_version": None,
            "app_url": "",
            "app_log": "",
            "services": {},
            "databases": {},
            "database_password": None,
            "tunnel_log": "",
            "next_tunnel": "https://calm-river-tree.trycloudflare.com",
            "tailscale": {
                "signed_in": False,
                "approves": True,
                "funnel": False,
                "funnel_approved": True,
                "name": "nightshift.tail1234.ts.net",
                "expiry": "",
            },
            "web": {"offline": False, "dns": True, "answers": True, "here": 0},
            "busy_ports": [],
            "sleep_minutes": 0,
            "failures": {},
        }

    def use(self, project: Path) -> None:
        (project / "scripts").mkdir(parents=True)
        for name in ("nightshift", "scripts/init.sh", "scripts/tunnel.sh", ".env.example", ".gitignore"):
            shutil.copy(ROOT / name, project / name)
        (project / "version.txt").write_text("one\n")

    def run(self, *args: str, script: str = "nightshift", typed: str | None = None, stdin: str = ""):
        (self.home / "state.json").write_text(json.dumps(self.state))
        env = {"PATH": str(self.bin), "FAKE_HOME": str(self.home), "TMPDIR": str(self.home)}
        command = [os.environ.get("NIGHTSHIFT_TEST_SHELL", "sh"), str(self.project / script), *args]
        if typed is None:
            result = subprocess.run(command, input=stdin, capture_output=True, text=True, env=env, timeout=60)
        else:
            ours, theirs = pty.openpty()
            os.write(ours, typed.encode())
            result = subprocess.run(command, stdin=theirs, capture_output=True, text=True, env=env, timeout=60)
            os.close(ours)
            os.close(theirs)
        self.state = json.loads((self.home / "state.json").read_text())
        assert not list(self.home.glob("tmp*")), "temporary files were left behind"
        return result

    @property
    def env(self) -> dict[str, str]:
        lines = (self.project / ".env").read_text().splitlines()
        return {name: value.strip("'") for name, _, value in (line.partition("=") for line in lines)}

    @property
    def calls(self) -> list[str]:
        return (self.home / "calls").read_text().splitlines()

    @property
    def backups(self) -> list[Path]:
        return sorted((self.project / "backups").glob("*"))


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


@pytest.fixture
def running(machine: Machine) -> Machine:
    assert machine.run("start").returncode == 0
    machine.state["databases"]["nightshift"] = "goals"
    return machine

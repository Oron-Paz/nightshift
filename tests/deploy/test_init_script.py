import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from nightshift.config import Settings

ROOT = Path(__file__).parents[2]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts/init.sh", tmp_path / "scripts")
    shutil.copy(ROOT / ".env.example", tmp_path)
    return tmp_path


def run(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([project / "scripts/init.sh", *args], capture_output=True, text=True)


def read(project: Path) -> dict[str, str]:
    lines = (project / ".env").read_text().splitlines()
    return {name: value.strip("'") for name, _, value in (line.partition("=") for line in lines)}


def test_writes_private_random_settings_the_app_accepts(project, monkeypatch):
    for name in ("PUBLIC_URL", "OWNER_PASSWORD", "SECRET_KEY"):
        monkeypatch.delenv(f"NIGHTSHIFT_{name}", raising=False)
    result = run(project)
    values = read(project)
    settings = Settings(_env_file=project / ".env")  # pyright: ignore[reportCallIssue]

    assert result.returncode == 0
    assert stat.S_IMODE((project / ".env").stat().st_mode) == 0o600
    assert settings.public_url == "http://localhost:8000"
    assert settings.owner_password.get_secret_value() in result.stdout
    assert values["NIGHTSHIFT_SECRET_KEY"] not in result.stdout
    assert len(values["NIGHTSHIFT_DB_PASSWORD"]) == 48
    assert values["COMPOSE_PROFILES"] == ""

    (project / ".env").unlink()
    run(project)
    again = read(project)
    for name in ("NIGHTSHIFT_OWNER_PASSWORD", "NIGHTSHIFT_SECRET_KEY", "NIGHTSHIFT_DB_PASSWORD"):
        assert values[name] != again[name]


def test_https_address_turns_on_the_https_profile(project):
    assert run(project, "https://nightshift.example.com/").returncode == 0
    values = read(project)
    assert values["NIGHTSHIFT_PUBLIC_URL"] == "https://nightshift.example.com"
    assert values["COMPOSE_PROFILES"] == "https"


def test_never_overwrites_existing_settings(project):
    (project / ".env").write_text("KEEP=me\n")
    result = run(project)
    assert result.returncode == 1
    assert "already exists" in result.stderr
    assert (project / ".env").read_text() == "KEEP=me\n"


@pytest.mark.parametrize("address", ["nightshift.example.com", "https://example.com/path", "https://a|b", "ftp://a"])
def test_rejects_an_unusable_address(project, address):
    assert run(project, address).returncode == 1
    assert not (project / ".env").exists()

import stat

import pytest

from nightshift.config import Settings

SECRETS = ("NIGHTSHIFT_OWNER_PASSWORD", "NIGHTSHIFT_SECRET_KEY", "NIGHTSHIFT_DB_PASSWORD")
INIT = "scripts/init.sh"
TUNNEL = "scripts/tunnel.sh"


def test_init_writes_private_random_settings_the_app_accepts(machine, monkeypatch):
    for name in ("PUBLIC_URL", "OWNER_PASSWORD", "SECRET_KEY"):
        monkeypatch.delenv(f"NIGHTSHIFT_{name}", raising=False)
    result = machine.run(script=INIT)
    path, values = machine.project / ".env", machine.env
    settings = Settings(_env_file=path)  # pyright: ignore[reportCallIssue]

    assert result.returncode == 0
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert settings.public_url == "http://localhost:8000"
    assert len(values["NIGHTSHIFT_DB_PASSWORD"]) == 48
    assert values["COMPOSE_PROFILES"] == ""
    assert not any(values[name] in result.stdout for name in SECRETS)

    path.unlink()
    machine.run(script=INIT)
    assert all(values[name] != machine.env[name] for name in SECRETS)


def test_init_with_an_address(machine):
    assert machine.run("https://nightshift.example.com/", script=INIT).returncode == 0
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == "https://nightshift.example.com"
    assert machine.env["COMPOSE_PROFILES"] == "https"

    (machine.project / ".env").unlink()
    machine.run("http://localhost:9000", script=INIT)
    assert machine.env["NIGHTSHIFT_PORT"] == "9000"


def test_init_never_overwrites_existing_settings(machine):
    (machine.project / ".env").write_text("KEEP=me\n")
    result = machine.run(script=INIT)
    assert result.returncode == 1
    assert "already exists" in result.stderr
    assert (machine.project / ".env").read_text() == "KEEP=me\n"


@pytest.mark.parametrize("address", ["nightshift.example.com", "https://example.com/path", "https://a|b", "ftp://a"])
def test_init_rejects_an_unusable_address(machine, address):
    assert machine.run(address, script=INIT).returncode == 1
    assert not (machine.project / ".env").exists()


def test_tunnel_commands_still_work(machine):
    machine.run(script=INIT)
    started = machine.run(script=TUNNEL)
    assert "MCP URL:  https://calm-river-tree.trycloudflare.com/mcp" in started.stdout

    assert machine.run("tailscale", script=TUNNEL).returncode == 0
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == "https://nightshift.tail1234.ts.net"
    assert machine.env["COMPOSE_PROFILES"] == "tailscale"
    assert machine.run(script=TUNNEL).returncode == 1

    assert machine.run("stop", script=TUNNEL).returncode == 0
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == "http://localhost:8000"
    assert machine.env["COMPOSE_PROFILES"] == ""
    assert set(machine.state["services"]) == {"db", "app"}
    assert machine.run("nonsense", script=TUNNEL).returncode == 1

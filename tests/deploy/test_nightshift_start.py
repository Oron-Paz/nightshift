import stat

import pytest

LOCAL = "http://localhost:8000"
TAILSCALE = "https://nightshift.tail1234.ts.net"
QUICK = "https://calm-river-tree.trycloudflare.com"


def test_first_start_sets_everything_up_and_a_second_changes_nothing(machine):
    first = machine.run("start")
    settings = (machine.project / ".env").read_text()
    assert first.returncode == 0, first.stderr
    assert machine.state["services"] == {"db": "healthy", "app": "healthy"}
    assert LOCAL in first.stdout
    assert machine.env["NIGHTSHIFT_OWNER_PASSWORD"] not in first.stdout + first.stderr

    second = machine.run("start")
    assert second.returncode == 0
    assert (machine.project / ".env").read_text() == settings
    assert sum("compose build" in call for call in machine.calls) == 1


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"docker": "Cannot connect to the Docker daemon"}, "sudo systemctl start docker"),
        ({"docker": "permission denied while trying to connect"}, "usermod -aG docker"),
        ({"compose_version": "v2.17.3"}, "too old"),
        ({"free_mb": 900}, "disk space"),
        ({"folder": "/"}, "another folder"),
        ({"volume": True}, "put your saved .env back"),
    ],
)
def test_explains_what_is_in_the_way_and_starts_nothing(machine, change, message):
    machine.state.update(change)
    result = machine.run("start")
    assert result.returncode == 1
    assert message in result.stderr
    assert "Fix:" in result.stderr
    assert machine.state["services"] == {}
    if "free_mb" not in change:
        assert not (machine.project / ".env").exists()


def test_says_how_to_install_docker(machine):
    (machine.bin / "docker").unlink()
    assert "docs.docker.com/engine/install" in machine.run("start").stderr
    machine.state["system"] = "Darwin"
    assert "Docker Desktop" in machine.run("start").stderr


def test_opens_docker_on_a_mac(machine):
    machine.state.update(system="Darwin", docker="opening")
    result = machine.run("start")
    assert result.returncode == 0, result.stderr
    assert "docker-opened" in machine.calls


def test_picks_another_port_when_8000_is_taken(machine):
    machine.state["busy_ports"] = [8000, 8001]
    result = machine.run("start")
    assert result.returncode == 0
    assert "uses 8002" in result.stdout
    assert machine.env["NIGHTSHIFT_PORT"] == "8002"
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == "http://localhost:8002"


def test_a_taken_port_later_is_explained(running):
    running.state["busy_ports"] = [8000]
    assert running.run("start").returncode == 0
    running.run("stop")
    result = running.run("start")
    assert result.returncode == 1
    assert "using port 8000" in result.stderr


@pytest.mark.parametrize(
    ("output", "message"),
    [
        ("Bind for 127.0.0.1:8000 failed: port is already allocated", "using a port"),
        ("invalid pool request: Pool overlaps with other one on this address space", "NIGHTSHIFT_SUBNET_PREFIX"),
        ("write /x: no space left on device", "disk is full"),
        ("lookup registry-1.docker.io: no such host", "internet connection"),
        ("something new", "something new"),
    ],
)
def test_explains_a_failed_start(machine, output, message):
    machine.state["failures"] = {"compose up": output}
    result = machine.run("start")
    assert result.returncode == 1
    assert message in result.stderr
    assert "NightShift is running" not in result.stdout


def test_shows_which_setting_is_wrong(machine):
    machine.state["failures"] = {"compose up": "unhealthy"}
    machine.state["app_log"] = "INFO x\nNightShift can't start. Fix these settings:\n  NIGHTSHIFT_SECRET_KEY: too short"
    assert "NIGHTSHIFT_SECRET_KEY: too short" in machine.run("start").stderr


def test_new_settings_work_with_existing_data(running):
    running.run("stop")
    (running.project / ".env").unlink()
    refused = running.run("start")
    assert refused.returncode == 1
    assert "scripts/init.sh" in refused.stderr

    running.run(script="scripts/init.sh")
    running.state["database_password"] = "older"
    assert running.run("start").returncode == 0
    assert running.state["databases"] == {"nightshift": "goals"}


@pytest.mark.parametrize(
    ("typed", "address"),
    [
        ("\n", TAILSCALE),
        ("2\n", QUICK),
        ("3\nnightshift.example.com\n", "https://nightshift.example.com"),
        ("what\n4\n", LOCAL),
    ],
)
def test_asks_how_agents_reach_it(machine, typed, address):
    result = machine.run("start", typed=typed)
    assert result.returncode == 0, result.stderr
    assert "Choose 1, 2, 3 or 4" in result.stdout
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == address
    assert machine.state["app_url"] == address


def test_tailscale_shows_the_link_and_survives_a_restart(machine):
    result = machine.run("start", "tailscale")
    assert "https://login.tailscale.com/a/abc123" in result.stdout
    assert f"{TAILSCALE}/mcp" in result.stdout
    machine.run("stop")
    machine.run("start")
    assert machine.state["services"]["tailscale"] == "healthy"
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == TAILSCALE


@pytest.mark.parametrize("missing", ["approves", "funnel_approved"])
def test_tailscale_changes_nothing_until_approved(machine, missing):
    machine.state["tailscale"][missing] = False
    result = machine.run("start", "tailscale")
    assert result.returncode == 1
    assert "./nightshift start tailscale" in result.stderr
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == LOCAL
    machine.state["tailscale"][missing] = True
    assert machine.run("start", "tailscale").returncode == 0


def test_a_working_quick_tunnel_is_kept_and_a_dead_one_replaced(machine):
    machine.run("start", "quick")
    machine.state["next_tunnel"] = "https://brand-new-name.trycloudflare.com"
    machine.run("start")
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == QUICK

    machine.state["tunnel_log"] += "\nERR Register tunnel error: Unauthorized: Tunnel not found"
    result = machine.run("start")
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == "https://brand-new-name.trycloudflare.com"
    assert "Give every agent the new one: https://brand-new-name.trycloudflare.com/mcp" in result.stdout


def test_going_local_turns_every_public_address_off(machine):
    machine.run("start", "tailscale")
    assert machine.run("start", "local").returncode == 0
    assert set(machine.state["services"]) == {"db", "app"}
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == LOCAL
    assert machine.env["COMPOSE_PROFILES"] == ""


def test_stays_as_it_is_when_a_tunnel_cannot_be_closed(machine):
    machine.run("start", "tailscale")
    machine.state["failures"] = {"rm --stop": "daemon error"}
    assert machine.run("start", "local").returncode == 1
    assert machine.env["NIGHTSHIFT_PUBLIC_URL"] == TAILSCALE


def test_own_domain_needs_its_ports_and_is_never_replaced(machine):
    machine.state["busy_ports"] = [443]
    taken = machine.run("start", "https://nightshift.example.com")
    assert taken.returncode == 1
    assert "port 443" in taken.stderr

    machine.state["busy_ports"] = []
    assert machine.run("start").returncode == 0
    assert machine.state["services"]["caddy"] == "running"
    settings = (machine.project / ".env").read_text()
    for choice in ("quick", "tailscale", "local", "https://other.example.com"):
        assert machine.run("start", choice).returncode == 1
    assert (machine.project / ".env").read_text() == settings


@pytest.mark.parametrize("choice", ["nonsense", "http://example.com", "https://example.com/path", "https://a|b.c"])
def test_rejects_an_unusable_choice(machine, choice):
    assert machine.run("start", choice).returncode == 1
    assert machine.calls == []


def test_password(running):
    before = running.env["NIGHTSHIFT_OWNER_PASSWORD"]
    assert before not in running.run("password").stdout
    assert running.run("password", "show").stdout == f"{before}\n"

    result = running.run("password", "change", stdin='a|b&c $HOME #"é\n')
    assert result.returncode == 0, result.stderr
    assert "NIGHTSHIFT_OWNER_PASSWORD='a|b&c $HOME #\"é'\n" in (running.project / ".env").read_text()
    assert stat.S_IMODE((running.project / ".env").stat().st_mode) == 0o600
    assert "a|b" not in result.stdout + result.stderr

    for bad in ("short", "it's a long password", "back\\slash password"):
        assert running.run("password", "change", stdin=f"{bad}\n").returncode == 1
    assert running.run("password", "show").stdout == 'a|b&c $HOME #"é\n'


def test_password_typed_twice(running):
    before = running.env["NIGHTSHIFT_OWNER_PASSWORD"]
    assert running.run("password", "change", typed="first password\nother password\n").returncode == 1
    assert running.env["NIGHTSHIFT_OWNER_PASSWORD"] == before
    assert running.run("password", "change", typed="same password\nsame password\n").returncode == 0
    assert running.env["NIGHTSHIFT_OWNER_PASSWORD"] == "same password"
    result = running.run("password", "change", typed="\n")
    assert len(running.env["NIGHTSHIFT_OWNER_PASSWORD"]) == 24
    assert running.env["NIGHTSHIFT_OWNER_PASSWORD"] not in result.stdout


def test_stop_keeps_the_data(running):
    assert running.run("stop").returncode == 0
    assert set(running.state["services"].values()) == {"exited"}
    assert running.state["databases"] == {"nightshift": "goals"}


def test_help_and_unknown_commands(machine):
    assert "Usage" in machine.run().stdout
    assert machine.run("explode").returncode == 1

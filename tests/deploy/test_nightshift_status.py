from datetime import date, timedelta

import pytest


@pytest.fixture
def quick(machine):
    machine.run("start", "quick")
    return machine


@pytest.fixture
def tailscale(machine):
    machine.run("start", "tailscale")
    return machine


def test_all_is_well(running):
    running.run("backup")
    result = running.run("status")
    assert result.returncode == 0
    assert "problem" not in result.stdout
    assert "note" not in result.stdout


def test_before_setup_and_when_off(machine):
    assert "./nightshift start" in machine.run("status").stderr
    machine.run("start")
    machine.run("stop")
    result = machine.run("status")
    assert result.returncode == 1
    assert "turned off" in result.stdout


def test_app_that_keeps_failing(running):
    running.state["services"]["app"] = "restarting"
    running.state["app_log"] = "NightShift can't start. Fix these settings:"
    assert "Fix these settings" in running.run("status").stdout


def test_changed_address_that_is_not_in_use(running):
    path = running.project / ".env"
    path.write_text(path.read_text().replace("localhost:8000", "localhost:9000"))
    result = running.run("status")
    assert result.returncode == 1
    assert "doesn't use yet" in result.stdout


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"tunnel_log": "https://calm-river-tree.trycloudflare.com\nERR Tunnel not found"}, "gone for good"),
        ({"tunnel_log": "https://another-new-name.trycloudflare.com"}, "new address"),
        ({"services": {"db": "healthy", "app": "healthy", "tunnel": "exited"}}, "has stopped"),
    ],
)
def test_dead_quick_tunnel(quick, change, message):
    assert quick.run("status").returncode == 0
    quick.state.update(change)
    result = quick.run("status")
    assert result.returncode == 1
    assert message in result.stdout
    assert "Fix: ./nightshift start quick" in result.stdout


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"signed_in": False}, "isn't signed in"),
        ({"funnel": False}, "Funnel, which makes the address public, isn't approved"),
        ({"name": "nightshift-1.tail1234.ts.net"}, "isn't the one in .env"),
    ],
)
def test_tailscale_problems(tailscale, change, message):
    tailscale.state["tailscale"].update(change)
    result = tailscale.run("status")
    assert result.returncode == 1
    assert message in result.stdout
    assert "Fix: ./nightshift start tailscale" in result.stdout


def test_tailscale_sign_in_that_ends_soon(tailscale):
    tailscale.state["tailscale"]["expiry"] = f"{date.today() + timedelta(days=170)}T10:00:00Z"
    assert "Disable key expiry" not in tailscale.run("status").stdout
    tailscale.state["tailscale"]["expiry"] = f"{date.today() + timedelta(days=5)}T10:00:00Z"
    result = tailscale.run("status")
    assert result.returncode == 0
    assert "Disable key expiry" in result.stdout


@pytest.mark.parametrize(
    ("web", "code", "message"),
    [
        ({"here": 6}, 0, "still remembers that it didn't exist"),
        ({"here": 35}, 0, "VPN or firewall"),
        ({"dns": False}, 1, "isn't public yet"),
        ({"answers": False}, 1, "doesn't answer yet"),
        ({"offline": True}, 1, "offline"),
    ],
)
def test_reachability(tailscale, web, code, message):
    tailscale.state["web"].update(web)
    result = tailscale.run("status")
    assert result.returncode == code
    assert message in result.stdout


def test_dns_cache_fix_fits_the_system(tailscale):
    tailscale.state["web"]["here"] = 6
    assert "resolvectl" in tailscale.run("status").stdout
    tailscale.state["system"] = "Darwin"
    assert "dscacheutil -flushcache" in tailscale.run("status").stdout


def test_start_never_looks_up_a_new_address_here_before_it_is_public(machine):
    machine.state["web"]["dns"] = False
    result = machine.run("start", "tailscale")
    assert result.returncode == 0
    assert "A new one can take 10 minutes" in result.stdout
    assert not any(call.endswith("-o /dev/null https://nightshift.tail1234.ts.net/healthz") for call in machine.calls)


def test_works_without_curl(tailscale):
    (tailscale.bin / "curl").unlink()
    result = tailscale.run("status")
    assert result.returncode == 0
    assert "curl isn't installed" in result.stdout


def test_a_mac_that_sleeps(tailscale):
    tailscale.state.update(system="Darwin", sleep_minutes=10)
    assert "goes to sleep after 10 minutes" in tailscale.run("status").stdout
    tailscale.state["sleep_minutes"] = 0
    assert "goes to sleep" not in tailscale.run("status").stdout


def test_a_domain_without_caddy_or_dns(machine):
    machine.run("start", "https://nightshift.example.com")
    machine.state["web"]["dns"] = False
    assert "add a DNS A record" in machine.run("status").stdout
    machine.state["services"]["caddy"] = "exited"
    assert "Caddy" in machine.run("status").stdout


def test_backup_age_disk_and_private_settings(running):
    assert "no backup yet" in running.run("status").stdout
    old = running.project / "backups/2020-01-01-101010"
    old.mkdir(parents=True)
    (old / "nightshift.dump").touch()
    (running.project / ".env").chmod(0o644)
    running.state["free_mb"] = 100
    result = running.run("status")
    assert "last backup is from 2020-01-01" in result.stdout
    assert "chmod 600 .env" in result.stdout
    assert "Only 100 MB" in result.stdout
    assert running.env["NIGHTSHIFT_OWNER_PASSWORD"] not in result.stdout

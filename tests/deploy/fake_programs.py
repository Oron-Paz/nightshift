import json
import os
import re
import sys
from pathlib import Path

HOME = Path(os.environ["FAKE_HOME"])
STATE = HOME / "state.json"
CALLS = HOME / "calls"
state = json.loads(STATE.read_text())
program, args = Path(sys.argv[0]).name, sys.argv[1:]
line = " ".join(args)


def done(output: str = "", code: int = 0) -> None:
    STATE.write_text(json.dumps(state))
    if output:
        print(output)
    sys.exit(code)


def settings() -> dict[str, str]:
    lines = Path(".env").read_text().splitlines()
    return {name: value.strip("'") for name, _, value in (entry.partition("=") for entry in lines)}


def start(service: str) -> None:
    states = state["services"]
    if service not in states and service == "tunnel":
        state["tunnel_log"] = f"INF |  {state['next_tunnel']}  |"
    states[service] = "running" if service == "caddy" else "healthy"
    if service == "db":
        state["volume"] = True
        state["databases"].setdefault("nightshift", "")
    if service == "app":
        version = state["image"]
        state["app_url"] = settings()["NIGHTSHIFT_PUBLIC_URL"]
        state["app_version"] = version
        if version == "broken":
            state["databases"]["nightshift"] += "+halfway"
            states["app"] = "unhealthy"
            done("container nightshift-app-1 is unhealthy", 1)
        if state["database_password"] not in (None, settings()["NIGHTSHIFT_DB_PASSWORD"]):
            states["app"] = "restarting"
            state["app_log"] = "password authentication failed for user"
            done("container nightshift-app-1 is unhealthy", 1)


def database(command: list[str]) -> None:
    databases, name = state["databases"], command[-1]
    match command[0]:
        case "pg_dump":
            done("DUMP " + databases[name])
        case "pg_restore":
            text = sys.stdin.read().strip()
            if not text.startswith("DUMP"):
                done("not a valid archive", 1)
            if "--list" not in command:
                databases[command[command.index("-d") + 1]] = text[5:]
            done()
        case "dropdb":
            databases.pop(name, None)
            done()
        case "createdb":
            databases[name] = ""
            done()
        case "sh":
            state["database_password"] = None
            done()
        case "psql" if "to_regclass" in name:
            done("goals" if databases["nightshift"] else "")
        case "psql":
            for old, new in re.findall(r"ALTER DATABASE (\w+) RENAME TO (\w+)", name):
                assert new not in databases
                databases[new] = databases.pop(old)
            done()


def tailscale(command: list[str]) -> None:
    tail = state["tailscale"]
    match command:
        case ["up", *_]:
            if not tail["signed_in"]:
                print("To authenticate, visit:\n\n\thttps://login.tailscale.com/a/abc123\n", file=sys.stderr)
                tail["signed_in"] = tail["approves"]
            done(code=0 if tail["signed_in"] else 1)
        case ["funnel", "status"]:
            done("# Funnel on:" if tail["funnel"] else "No serve config")
        case ["funnel", *_]:
            tail["funnel"] = tail["funnel_approved"]
            done()
        case ["status", *_]:
            backend = "Running" if tail["signed_in"] else "NeedsLogin"
            text = f'{{\n  "BackendState": "{backend}",\n  "Self": {{\n    "DNSName": "{tail["name"]}.",'
            done(text + (f'\n    "KeyExpiry": "{tail["expiry"]}",' if tail["expiry"] else ""))


def compose(command: list[str]) -> None:
    while command[0] == "--profile":
        command = command[2:]
    services = state["services"]
    names = [name for name in ("db", "app", "caddy", "tunnel", "tailscale") if name in command]
    match command:
        case ["version", *_]:
            done(state["compose_version"])
        case ["build", *_]:
            state["image"] = Path("version.txt").read_text().strip()
            done()
        case ["up", *_]:
            profile = settings().get("COMPOSE_PROFILES", "")
            extra = {"https": ["caddy"], "tailscale": ["tailscale"]}.get(profile, [])
            for service in names or ["db", "app", *extra]:
                start(service)
            done()
        case ["stop", *_]:
            for service in names or list(services):
                services[service] = "exited"
            done()
        case ["rm", *_]:
            for service in names:
                services.pop(service, None)
            done()
        case ["ps", *_]:
            done(f"id-{names[0]}" if names[0] in services else "")
        case ["logs", *_]:
            done(state["tunnel_log"] if names == ["tunnel"] else state["app_log"])
        case ["exec", "-T", "app", *_]:
            done(state["app_url"])
        case ["exec", "-T", "db", *rest]:
            database(rest)
        case ["exec", "-T", "tailscale", "tailscale", *rest]:
            tailscale(rest)
    raise AssertionError(command)


def docker() -> None:
    match args:
        case ["info"]:
            if state["docker"] == "opening" and "docker-opened" in CALLS.read_text():
                state["docker"] = ""
            done(state["docker"], 1 if state["docker"] else 0)
        case ["info", "--format", what]:
            done({"{{.ServerVersion}}": "29.1.0", "{{.MemTotal}}": state["memory"]}.get(what, "/nowhere"))
        case ["ps", *_]:
            done(state["folder"])
        case ["volume", *_]:
            done(code=0 if state["volume"] else 1)
        case ["image", "inspect", "-f", *_]:
            done(state["image"])
        case ["image", "inspect", *_]:
            done(code=0 if state["image"] else 1)
        case ["image", "rm", *_]:
            state["previous_image"] = None
            done()
        case ["tag", source, _]:
            if source.endswith(":previous"):
                state["image"] = state["previous_image"]
            else:
                state["previous_image"] = state["image"]
            done()
        case ["inspect", "-f", "{{.Image}}", _]:
            done(state["app_version"])
        case ["inspect", "-f", _, name]:
            done(state["services"][name.removeprefix("id-")])
        case ["compose", *rest]:
            compose(rest)
    raise AssertionError(args)


def curl() -> None:
    web = state["web"]
    if "dns-query" in line or "resolve?name" in line:
        if web["offline"]:
            done(code=6)
        done('{"Answer":[{"type":1,"data":"203.0.113.7"}]}' if web["dns"] else '{"Status":3}')
    if "http://127.0.0.1:" in line:
        done(code=0 if int(line.rsplit(":", 1)[1].strip("/")) in state["busy_ports"] else 7)
    if "--resolve" in args:
        done('{"status":"ok"}' if web["answers"] else "", 0 if web["answers"] else 22)
    done(code=web["here"])


def main() -> None:
    with CALLS.open("a") as calls:
        calls.write(f"{program} {line}\n")
    for part, output in state["failures"].items():
        if program == "docker" and part in line:
            print(output, file=sys.stderr)
            done(code=1)
    match program:
        case "docker":
            docker()
        case "curl":
            curl()
        case "uname":
            done(state["system"])
        case "pmset":
            done(
                f" disksleep            10\n sleep                {state['sleep_minutes']} (sleep prevented by powerd)"
            )
        case "open" if args == ["-a", "Docker"]:
            CALLS.write_text(CALLS.read_text() + "docker-opened\n")
            done()
        case "df":
            done(f"Filesystem 1024-blocks Used Available Capacity Mounted\n/dev/x 9 9 {state['free_mb'] * 1024} 9% /")
    done()

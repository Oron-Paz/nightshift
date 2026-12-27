import stat
import subprocess

import pytest


def git(folder, *args):
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-c", "commit.gpgsign=false", *args]
    result = subprocess.run(command, cwd=folder, capture_output=True, text=True, check=True)
    return result.stdout.strip()


@pytest.fixture
def published(running, tmp_path):
    remote, author = tmp_path / "remote.git", tmp_path / "author"
    git(running.project, "init", "-q", "-b", "main")
    git(running.project, "add", ".")
    git(running.project, "commit", "-qm", "one")
    git(tmp_path, "clone", "-q", "--bare", str(running.project), str(remote))
    git(running.project, "remote", "add", "origin", str(remote))
    git(running.project, "fetch", "-q")
    git(running.project, "branch", "-q", "-u", "origin/main")
    git(tmp_path, "clone", "-q", str(remote), str(author))

    def publish(version: str) -> None:
        (author / "version.txt").write_text(f"{version}\n")
        git(author, "commit", "-qam", version)
        git(author, "push", "-q")

    running.publish = publish
    return running


def test_backup_is_private_complete_and_repeatable(running):
    first = running.run("backup")
    assert first.returncode == 0, first.stderr
    assert running.run("backup").returncode == 0
    assert len(running.backups) == 2
    folder = running.backups[0]
    assert (folder / "nightshift.dump").read_text() == "DUMP goals\n"
    assert (folder / "env").read_text() == (running.project / ".env").read_text()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert {stat.S_IMODE(path.stat().st_mode) for path in folder.iterdir()} == {0o600}


def test_failed_backup_leaves_nothing_that_looks_like_one(running):
    running.state["failures"] = {"pg_dump": "no space left on device"}
    result = running.run("backup")
    assert result.returncode == 1
    assert "no space left" in result.stderr
    assert running.backups == []


def test_backup_works_while_nightshift_is_off(running):
    running.run("stop")
    assert running.run("backup").returncode == 0
    assert running.state["services"]["app"] == "exited"


def test_restore_brings_back_a_backup_and_saves_what_was_there(running):
    running.run("backup")
    running.state["databases"]["nightshift"] = "newer goals"
    settings = (running.project / ".env").read_text()

    listed = running.run("restore")
    assert running.backups[0].name in listed.stdout
    assert running.run("restore", "latest").returncode == 1
    assert running.run("restore", "latest", typed="no\n").returncode == 1
    assert running.state["databases"] == {"nightshift": "newer goals"}

    result = running.run("restore", "latest", typed="yes\n")
    assert result.returncode == 0, result.stderr
    assert running.state["databases"] == {"nightshift": "goals"}
    assert (running.project / ".env").read_text() == settings
    (safety,) = (path for path in running.backups if path.name.endswith("-before-restore"))
    assert (safety / "nightshift.dump").read_text() == "DUMP newer goals\n"

    running.state["databases"]["nightshift"] = "again"
    running.run("restore", "latest", "--yes")
    assert running.state["databases"] == {"nightshift": "goals"}


@pytest.mark.parametrize("failure", ["pg_dump", "pg_restore -U", "createdb", "compose stop", "psql -q"])
def test_a_restore_that_fails_keeps_the_data(running, failure):
    running.run("backup")
    running.state["databases"]["nightshift"] = "newer goals"
    running.state["failures"] = {failure: "broken"}
    assert running.run("restore", "latest", "--yes").returncode == 1
    assert running.state["databases"]["nightshift"] == "newer goals"
    assert running.state["services"]["app"] == "healthy"


def test_a_backup_that_does_not_start_is_undone(running):
    running.run("backup")
    running.state["databases"]["nightshift"] = "newer goals"
    running.state["image"] = "broken"
    result = running.run("restore", "latest", "--yes")
    assert result.returncode == 1
    assert "Going back" in result.stdout
    assert running.state["databases"]["nightshift"].startswith("newer goals")


def test_restore_refuses_what_is_not_a_backup(running):
    (running.project / "notes.txt").write_text("hello")
    assert "isn't a backup" in running.run("restore", "notes.txt", "--yes").stderr
    assert "no backup called" in running.run("restore", "missing", "--yes").stderr
    assert running.state["databases"] == {"nightshift": "goals"}


def test_restore_on_a_new_computer(running, tmp_path):
    running.run("backup")
    settings = running.env
    new = tmp_path / "new"
    running.use(new)
    (tmp_path / "project/backups").rename(new / "backups")
    running.project = new
    running.state.update(services={}, databases={}, volume=False, image="")
    result = running.run("restore", "latest", "--yes")
    assert result.returncode == 0, result.stderr
    assert running.env == settings
    assert stat.S_IMODE((new / ".env").stat().st_mode) == 0o600
    assert running.state["databases"] == {"nightshift": "goals"}
    assert len(running.backups) == 1


def test_update_backs_up_and_starts_the_new_version(published):
    published.publish("two")
    result = published.run("update")
    assert result.returncode == 0, result.stderr
    assert published.state["app_version"] == "two"
    assert (published.backups[0] / "nightshift.dump").read_text() == "DUMP goals\n"

    again = published.run("update")
    assert "already have the newest" in again.stdout
    assert len(published.backups) == 1


def test_update_that_does_not_start_goes_back(published):
    before = git(published.project, "rev-parse", "HEAD")
    published.publish("broken")
    result = published.run("update")
    assert result.returncode == 1
    assert "Nothing was lost" in result.stderr
    assert published.state["app_version"] == "one"
    assert published.state["services"]["app"] == "healthy"
    assert published.state["databases"] == {"nightshift": "goals"}
    assert git(published.project, "rev-parse", "HEAD") == before

    published.publish("three")
    assert published.run("update").returncode == 0
    assert published.state["app_version"] == "three"


@pytest.mark.parametrize("failure", ["compose build", "pg_dump"])
def test_update_that_fails_early_goes_back(published, failure):
    before = git(published.project, "rev-parse", "HEAD")
    published.publish("two")
    published.state["failures"] = {failure: "broken"}
    assert published.run("update").returncode == 1
    assert published.state["app_version"] == "one"
    assert published.state["services"]["app"] == "healthy"
    assert git(published.project, "rev-parse", "HEAD") == before


def test_update_refuses_changed_files_and_unpublished_copies(published):
    published.publish("two")
    (published.project / "version.txt").write_text("mine\n")
    assert "git stash" in published.run("update").stderr
    assert (published.project / "version.txt").read_text() == "mine\n"
    git(published.project, "checkout", "-q", "version.txt")
    git(published.project, "branch", "-q", "--unset-upstream")
    assert "can't update itself" in published.run("update").stderr
    assert published.backups == []

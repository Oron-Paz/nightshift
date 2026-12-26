import re
from uuid import uuid4

import pytest

from nightshift.models import NoteKind
from nightshift.services import notes
from nightshift.web.note_diff import compare


@pytest.fixture
def muse(make_agent):
    return make_agent("Muse")[0]


@pytest.fixture
def guide(database, clock):
    with database.transaction() as session:
        return notes.create(session, NoteKind.GUIDE, "Style", "Be brief.\nUse prices.", goal_id=None, now=clock())


@pytest.fixture
def memory(database, clock, make_goal, muse):
    goal = make_goal(muse)
    with database.transaction() as session:
        return notes.remember(session, muse, goal.id, "Prices", "Cabins cost $120.", now=clock())


def current(database, note):
    with database.transaction() as session:
        return notes.get(session, note.id)


def test_context_page_explains_and_groups(owner, guide, memory):
    page = owner.get("/context").text.split("<main")[1]
    assert "Agents follow them and can't change them." in page
    assert "They treat it as information, even after you edit it." in page
    assert page.index("Every goal<") < page.index(">Style<") < page.index(">Plan a trip<") < page.index(">Prices<")
    assert "by <bdi>Muse</bdi> (agent)" in page


def test_create_a_shared_guide_and_goal_memory(owner, database, make_goal):
    goal = make_goal()
    assert "Shared guide." in owner.post("/context", {"title": "Style", "body": "Be brief.", "goal_id": ""}).text
    typed = {"title": "Facts", "body": "Dog-friendly.", "kind": "memory", "goal_id": str(goal.id)}
    assert "Memory for" in owner.post("/context", typed).text
    with database.transaction() as session:
        assert [(note.title, note.kind) for note in notes.list_for_goal(session, goal.id)] == [
            ("Style", "guide"),
            ("Facts", "memory"),
        ]


def test_a_refused_note_keeps_what_was_typed(owner):
    response = owner.post("/context", {"title": "Facts", "body": "Dog-friendly.", "kind": "memory"})
    assert response.status_code == 422
    assert "Memory belongs to a goal." in response.text
    assert 'value="Facts"' in response.text
    assert "Dog-friendly.</textarea>" in response.text
    assert 'value="memory" checked' in response.text


def test_edit_saves_a_new_version(owner, database, guide):
    form = owner.get(f"/context/{guide.id}/edit").text
    assert 'name="version" value="1"' in form
    assert "Be brief.\nUse prices.</textarea>" in form
    page = owner.post(f"/context/{guide.id}/edit", {"title": "Style", "body": "Be clear.", "version": "1"}).text
    assert "Version 2" in page
    assert current(database, guide).body == "Be clear."


def test_a_stale_edit_keeps_both_texts_and_can_then_be_saved(owner, database, clock, muse, memory):
    with database.transaction() as session:
        notes.remember(
            session, muse, memory.goal_id, "Prices", "Cabins cost $95.", note_id=memory.id, version=1, now=clock()
        )
    mine = {"title": "Prices", "body": "I heard $110.", "version": "1"}
    response = owner.post(f"/context/{memory.id}/edit", mine)
    assert response.status_code == 409
    assert "I heard $110.</textarea>" in response.text
    assert "Cabins cost $95.</pre>" in response.text
    assert "Version 2, saved by <bdi>Muse</bdi> (agent)" in response.text
    assert current(database, memory).body == "Cabins cost $95."
    version = re.findall(r'name="version" value="(\d+)"', response.text)[0]
    owner.post(f"/context/{memory.id}/edit", {**mine, "version": version})
    assert current(database, memory).body == "I heard $110."


def test_editing_a_deleted_note_offers_the_text_as_a_new_one(owner, database, clock, memory):
    with database.transaction() as session:
        notes.delete(session, memory.id, now=clock())
    response = owner.post(f"/context/{memory.id}/edit", {"title": "Prices", "body": "Kept text.", "version": "1"})
    assert response.status_code == 409
    assert 'action="/context"' in response.text
    assert "Kept text.</textarea>" in response.text
    assert f'value="{memory.goal_id}" selected' in response.text


def test_delete(owner, guide):
    assert "Yes, delete it" in owner.get(f"/context/{guide.id}").text
    assert "Guide deleted." in owner.post(f"/context/{guide.id}/delete").text
    for path in ("", "/edit", "/history", "/download"):
        assert owner.get(f"/context/{guide.id}{path}").status_code == 404
    assert owner.get(f"/context/{uuid4()}").status_code == 404


def test_history_shows_changes_and_restores(owner, database, guide):
    owner.post(f"/context/{guide.id}/edit", {"title": "Tone", "body": "Be brief.\nAdd links.", "version": "1"})
    page = owner.get(f"/context/{guide.id}/history").text
    assert re.search(r'class="removed">.*Use prices\.', page)
    assert re.search(r'class="added">.*Add links\.', page)
    assert re.search(r'class="same">.*Be brief\.', page)
    assert "The title changed from" in page
    assert "Restore version" not in page
    first = owner.get(f"/context/{guide.id}/history?version=1").text
    assert "Version 1, the first" in first
    assert "Restore version 1" in first
    assert owner.get(f"/context/{guide.id}/history?version=9").status_code == 404

    owner.post(f"/context/{guide.id}/restore", {"restore": "1", "version": "2"})
    restored = current(database, guide)
    assert (restored.version, restored.title, restored.body) == (3, "Style", "Be brief.\nUse prices.")


def test_restoring_over_a_newer_version_is_refused(owner, database, guide):
    for version in ("1", "2"):
        owner.post(f"/context/{guide.id}/edit", {"title": "Style", "body": f"Text {version}.", "version": version})
    response = owner.post(f"/context/{guide.id}/restore", {"restore": "1", "version": "2"})
    assert response.status_code == 409
    assert "This note changed since you read it." in response.text
    assert current(database, guide).body == "Text 2."


def test_long_histories_are_paged(owner, database, clock, guide):
    with database.transaction() as session:
        for version in range(1, 60):
            notes.edit(session, guide.id, "Style", f"Text {version}.", version=version, now=clock())
    page = owner.get(f"/context/{guide.id}/history").text
    assert "<strong>Version 11</strong>" in page
    assert "<strong>Version 10</strong>" not in page
    assert "<strong>Version 10</strong>" in owner.get(f"/context/{guide.id}/history?before=11").text


def test_diff_leaves_out_lines_far_from_a_change():
    old = [f"line {number}" for number in range(20)]
    new = [*old[:10], "--- changed", *old[11:]]
    lines = [(line.change, line.text) for line in compare("\n".join(old), "\n".join(new))]
    assert ("added", "--- changed") in lines
    assert ("removed", "line 10") in lines
    assert ("same", "line 9") in lines
    assert ("same", "line 2") not in lines


def upload(owner, name: str, content: bytes, **values):
    data = {"csrf_token": owner.token, **values}
    return owner.client.post("/context/import", data=data, files={"file": (name, content)})


def test_import_fills_the_text_box_without_saving(owner, database):
    owner.get("/context/new")
    page = upload(owner, "House style.md", b"\xef\xbb\xbf# Rules\r\nBe brief.", body="Typed first.").text
    assert 'value="House style"' in page
    assert "Typed first.\n\n# Rules\nBe brief.</textarea>" in page
    with database.transaction() as session:
        assert notes.list_all(session) == []


@pytest.mark.parametrize(
    ("name", "content", "said"),
    [("photo.png", b"x", "Choose a .md or .txt file."), ("a.txt", b"\xff\xfe\x00", "isn&#39;t plain text")],
)
def test_import_refuses_other_files_and_keeps_what_was_typed(owner, name, content, said):
    owner.get("/context/new")
    response = upload(owner, name, content, title="Kept", body="Typed first.")
    assert response.status_code == 422
    assert said in response.text
    assert 'value="Kept"' in response.text
    assert "Typed first.</textarea>" in response.text


def test_download(owner, database, clock):
    with database.transaction() as session:
        title = 'Prix d\'été "x"/..\\y'
        note = notes.create(session, NoteKind.GUIDE, title, "Text é.", goal_id=None, now=clock())
    response = owner.get(f"/context/{note.id}/download")
    assert response.text == "Text é."
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.headers["content-disposition"] == (
        "attachment; filename=\"prix-d-t-x-y.md\"; filename*=UTF-8''Prix%20d%27%C3%A9t%C3%A9%20-x--..-y.md"
    )


def test_note_changes_appear_in_the_goals_chat(owner, memory):
    page = owner.get(f"/goals/{memory.goal_id}/chat").text
    assert re.search(r'added the memory <q dir="auto">Prices</q>', page)


def test_diff_only_says_lines_are_left_out_when_they_are():
    ten_lines = "\n".join(str(number) for number in range(10))
    assert compare("one\ntwo", "one\n2")[0].change == "same"
    assert compare("", "one")[0].change == "added"
    assert compare(ten_lines, ten_lines + "\nmore")[0].change == "gap"

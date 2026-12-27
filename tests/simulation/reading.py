import re
from dataclasses import dataclass

GOAL_LINE = re.compile(r"^- .+ \(goal_id: ([0-9a-f-]{36})\)$", re.M)
TASK_LINE = re.compile(
    r"^(?:«(?P<by_agent>[^»]*)»|\"(?P<by_owner>[^\"]*)\") \(task_id: (?P<id>[0-9a-f-]{36}), added by [^)]+\)"
    r"(?:, lease ends [\d: -]+UTC)?(?:: [«\"](?P<details>[^»\"]*)[»\"])?"
)
TASK_ID = re.compile(r"» \(task_id: ([0-9a-f-]{36})")
QUOTED = re.compile(r"«([^»]*)»")


@dataclass(frozen=True)
class ListedTask:
    id: str
    title: str
    details: str


@dataclass(frozen=True)
class Brief:
    goal_id: str
    status: str
    definition_of_done: str
    sections: dict[str, list[str]]

    @property
    def held(self) -> list[ListedTask]:
        return self._tasks("Tasks you hold")

    @property
    def claimable(self) -> list[ListedTask]:
        return self._tasks("Open tasks you could claim")

    @property
    def finished_ids(self) -> list[str]:
        return [match[1] for line in self.sections["Finished tasks"] if (match := TASK_ID.search(line))]

    @property
    def approved(self) -> list[str]:
        return [QUOTED.findall(line)[0] for line in self.sections["Approved decisions"]]

    @property
    def waiting(self) -> list[str]:
        return self.sections["Waiting for the owner"]

    @property
    def answered(self) -> list[str]:
        return self.sections["Recently answered by the owner"]

    @property
    def being_worked_on(self) -> list[str]:
        return self.sections["What other agents are working on"]

    @property
    def has_tasks(self) -> bool:
        return bool(self.held or self.claimable or self.being_worked_on or self.sections["Finished tasks"])

    def _tasks(self, section: str) -> list[ListedTask]:
        matches = [TASK_LINE.match(line) for line in self.sections[section]]
        return [ListedTask(m["id"], m["by_agent"] or m["by_owner"], m["details"] or "") for m in matches if m]


def is_brief(text: str) -> bool:
    return "\n# Goal: " in text


def goal_ids(text: str) -> list[str]:
    return GOAL_LINE.findall(text)


def read_brief(text: str) -> Brief:
    header, *blocks = text.split("\n\n## ")
    fields = dict(line.split(": ", 1) for line in header.splitlines() if ": " in line)
    sections = {}
    for block in blocks:
        title, *lines = block.splitlines()
        sections[title] = [line.removeprefix("- ") for line in lines if line.startswith("- ")]
    return Brief(fields["goal_id"], fields["Status"], fields["Definition of done"], sections)

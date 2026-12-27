"""An agent that knows nothing about NightShift except the message it was sent and the page it was sent to."""

import json
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass, field

URL = re.compile(r"https?://[^\s,]*[^\s,.]")
Send = Callable[[str, str, dict[str, str], str | None], tuple[int, str]]


@dataclass
class Joiner:
    message: str
    send: Send
    known: dict[str, str] = field(default_factory=dict)

    def read_the_page(self) -> str:
        address = next(url for url in URL.findall(self.message) if url.endswith("/join"))
        status, page = self.send("GET", address, {}, None)
        assert status == 200
        self.known["YOUR-CODE"] = json.loads(re.findall(r"^\{.*\}$", self.message, re.M)[0])["code"]
        return page

    def follow(self, command: str) -> dict:
        """Run one curl command from the page, with the words in capitals replaced by what the agent knows."""
        for word, value in self.known.items():
            command = command.replace(word, value)
        words = shlex.split(command.replace("\\\n", " "))
        assert words[:2] == ["curl", "-sS"]
        headers = dict(words[at + 1].split(": ", 1) for at, word in enumerate(words) if word == "-H")
        body = words[words.index("-d") + 1]
        status, answer = self.send("POST", next(word for word in words if word.startswith("http")), headers, body)
        assert status == 200, answer
        return json.loads(answer)

    def work(self) -> str:
        commands = re.findall(r"^curl .*?'$(?=\n\n)", self.read_the_page(), re.M | re.S)
        join, list_goals, read_goal, say_hello, list_tools = commands
        self.known["YOUR-KEY"] = self.follow(join)["key"]
        listed = said(self.follow(list_goals))
        self.known["YOUR-GOAL-ID"] = re.findall(r"goal_id: ([\w-]{36})", listed)[0]
        brief = said(self.follow(read_goal))
        said(self.follow(say_hello))
        assert "wait_for_news" in {tool["name"] for tool in self.follow(list_tools)["result"]["tools"]}
        return brief


def said(answer: dict) -> str:
    assert not answer["result"].get("isError"), answer
    return answer["result"]["content"][0]["text"]

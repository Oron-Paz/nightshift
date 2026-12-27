import struct
from dataclasses import dataclass
from datetime import datetime, timedelta
from secrets import token_urlsafe
from threading import Lock
from uuid import UUID

from nightshift import limits, pictures
from nightshift.services.agents import hash_secret

UPLOAD_WITHIN = timedelta(minutes=2)
MAX_BYTES = 2 * 1024 * 1024
MAX_SIDE = 5000


@dataclass(frozen=True)
class Upload:
    """Permission to add one picture to one line that one agent said."""

    agent_id: UUID
    goal_id: UUID
    said_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class Picture:
    data: bytes
    media_type: str
    width: int
    height: int


@dataclass(frozen=True)
class Screenshot:
    upload: Upload
    picture: Picture
    taken_at: datetime


class Screenshots:
    """The latest screenshot of each agent. Held in memory only, so none reaches the disk or a backup."""

    def __init__(self) -> None:
        self._uploads: dict[str, Upload] = {}
        self._latest: dict[UUID, Screenshot] = {}
        self._lock = Lock()

    def expect(self, agent_id: UUID, goal_id: UUID, *, said_at: datetime) -> str:
        """The secret for one upload. It replaces the agent's earlier secret and screenshot."""
        self.forget(agent_id)
        secret = token_urlsafe(32)
        with self._lock:
            self._tidy(said_at)
            self._uploads[hash_secret(secret)] = Upload(agent_id, goal_id, said_at, said_at + UPLOAD_WITHIN)
        return secret

    def forget(self, agent_id: UUID) -> None:
        with self._lock:
            self._uploads = {key: upload for key, upload in self._uploads.items() if upload.agent_id != agent_id}
            self._latest.pop(agent_id, None)

    def redeem(self, secret: str, *, now: datetime) -> Upload | None:
        with self._lock:
            self._tidy(now)
            return self._uploads.pop(hash_secret(secret), None)

    def keep(self, upload: Upload, picture: Picture, *, now: datetime) -> None:
        with self._lock:
            self._latest[upload.agent_id] = Screenshot(upload, picture, now)

    def of(self, agent_id: UUID, goal_id: UUID, *, said_at: datetime, now: datetime) -> Screenshot | None:
        with self._lock:
            self._tidy(now)
            found = self._latest.get(agent_id)
        return found if found and (found.upload.goal_id, found.upload.said_at) == (goal_id, said_at) else None

    def _tidy(self, now: datetime) -> None:
        self._uploads = {key: upload for key, upload in self._uploads.items() if upload.expires_at > now}
        oldest = now - limits.DOING_SHOWN_FOR
        self._latest = {agent: shot for agent, shot in self._latest.items() if shot.upload.said_at > oldest}


def read_picture(data: bytes) -> Picture | None:
    """Recognise a whole picture by its content. The type an agent claims is never used."""
    try:
        kind, width, height = pictures.measure(data)
    except (struct.error, IndexError):
        return None
    is_whole = {
        "image/png": data.endswith(b"IEND\xaeB`\x82"),
        "image/jpeg": data.endswith(b"\xff\xd9"),
        "image/webp": int.from_bytes(data[4:8], "little") == len(data) - 8,
    }
    if kind is None or not is_whole.get(kind) or not all(0 < side <= MAX_SIDE for side in (width, height)):
        return None
    return Picture(data, kind, width, height)

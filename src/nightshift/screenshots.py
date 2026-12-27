import struct
from dataclasses import dataclass
from datetime import datetime, timedelta
from secrets import token_urlsafe
from threading import Lock
from uuid import UUID

from nightshift import limits
from nightshift.services.agents import hash_secret

UPLOAD_WITHIN = timedelta(minutes=2)
MAX_BYTES = 2 * 1024 * 1024
MAX_SIDE = 5000
JPEG_SIZES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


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
    """Recognise a picture by its content. The type an agent claims is never used."""
    try:
        found = _png(data) or _jpeg(data) or _webp(data)
    except (struct.error, IndexError):
        return None
    if found is None or not all(0 < side <= MAX_SIDE for side in found[1:]):
        return None
    return Picture(data, *found)


def _png(data: bytes) -> tuple[str, int, int] | None:
    if not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or not data.endswith(b"IEND\xaeB`\x82"):
        return None
    width, height = struct.unpack_from(">II", data, 16)
    return "image/png", width, height


def _jpeg(data: bytes) -> tuple[str, int, int] | None:
    if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
        return None
    at = 2
    while data[at] == 0xFF:
        length, _, height, width = struct.unpack_from(">HBHH", data, at + 2)
        if data[at + 1] in JPEG_SIZES:
            return "image/jpeg", width, height
        at += 2 + length
    return None


def _webp(data: bytes) -> tuple[str, int, int] | None:
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP" or struct.unpack_from("<I", data, 4)[0] != len(data) - 8:
        return None
    if data[12:16] == b"VP8 ":
        width, height = struct.unpack_from("<HH", data, 26)
        return "image/webp", width & 0x3FFF, height & 0x3FFF
    if data[12:16] == b"VP8L":
        (sizes,) = struct.unpack_from("<I", data, 21)
        return "image/webp", (sizes & 0x3FFF) + 1, (sizes >> 14 & 0x3FFF) + 1
    if data[12:16] == b"VP8X" and len(data) >= 30:
        return "image/webp", int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    return None

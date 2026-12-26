from dataclasses import dataclass
from datetime import datetime

from nightshift.clock import Clock
from nightshift.config import Settings
from nightshift.db import Database


@dataclass(frozen=True)
class AppContext:
    settings: Settings
    database: Database
    clock: Clock

    def now(self) -> datetime:
        return self.clock()

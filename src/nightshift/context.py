from dataclasses import dataclass, field
from datetime import datetime

from nightshift.clock import Clock
from nightshift.config import Settings
from nightshift.db import Database
from nightshift.screenshots import Screenshots


@dataclass(frozen=True)
class AppContext:
    settings: Settings
    database: Database
    clock: Clock
    screenshots: Screenshots = field(default_factory=Screenshots)

    def now(self) -> datetime:
        return self.clock()

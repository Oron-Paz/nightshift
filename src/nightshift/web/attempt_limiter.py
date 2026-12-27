from collections import defaultdict
from datetime import datetime, timedelta
from ipaddress import IPv6Address, ip_address, ip_network
from math import ceil
from threading import Lock


class AttemptLimiter:
    def __init__(self, limit: int, window: timedelta) -> None:
        self._limit = limit
        self._window = window
        self._lock = Lock()
        self._attempts: defaultdict[str, list[datetime]] = defaultdict(list)

    def start_attempt(self, client: str, *, now: datetime) -> int:
        """Count an attempt. Return the minutes to wait if there have been too many, or 0 to go ahead."""
        with self._lock:
            self._forget_old(now)
            attempts = self._attempts[_network(client)]
            if len(attempts) >= self._limit:
                return max(1, ceil((attempts[0] + self._window - now) / timedelta(minutes=1)))
            attempts.append(now)
            return 0

    def clear(self, client: str) -> None:
        with self._lock:
            self._attempts.pop(_network(client), None)

    def _forget_old(self, now: datetime) -> None:
        for client, attempts in list(self._attempts.items()):
            recent = [attempt for attempt in attempts if attempt > now - self._window]
            if recent:
                self._attempts[client] = recent
            else:
                del self._attempts[client]


def _network(client: str) -> str:
    try:
        address = ip_address(client)
    except ValueError:
        return client
    if not isinstance(address, IPv6Address):
        return client
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ip_network((int(address), 64), strict=False))

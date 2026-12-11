import threading
import uuid


class TurnGuard:
    """Per-session monotonic generation counter used to fence stale async work."""

    def __init__(self, session_id: str | None = None):
        self._lock = threading.Lock()
        self.generation = 0
        self.turn_id: str = str(uuid.uuid4())
        self.session_id: str = session_id or str(uuid.uuid4())
        self.had_interruption: bool = False

    def new_turn(self) -> tuple[int, str]:
        with self._lock:
            self.generation += 1
            self.turn_id = str(uuid.uuid4())
            return self.generation, self.turn_id

    def snapshot(self) -> int:
        with self._lock:
            return self.generation

    def is_stale(self, generation: int) -> bool:
        with self._lock:
            return generation != self.generation

    def fence(self, generation: int) -> bool:
        """Return True when a result belongs to an obsolete generation."""
        return self.is_stale(generation)

    def invalidate(self) -> tuple[int, str]:
        with self._lock:
            self.generation += 1
            self.turn_id = str(uuid.uuid4())
            self.had_interruption = True
            return self.generation, self.turn_id
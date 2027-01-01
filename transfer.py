"""Progress for the current part, including its separate video and audio streams."""

import threading
import time
from collections import deque


class Transfer:
    def __init__(self):
        self.lock = threading.Lock()
        self.label = ""
        self.active = False

    def begin(self, label, streams, seconds):
        with self.lock:
            self.label = label
            self.sizes = [
                int(s.get("size") or (s.get("bandwidth") or 0) * seconds / 8) for s in streams
            ]
            self.exact = [bool(s.get("size")) for s in streams]
            self.received = [0] * len(streams)
            self.started = time.monotonic()
            self.samples = deque([(self.started, 0)])
            self.active = True
            self.finished = None

    def update(self, index, count, size):
        with self.lock:
            if size:
                self.sizes[index] = size
            self.exact[index] = bool(size)
            if count < self.received[index]:
                self.samples.clear()
            self.received[index] = count
            now = time.monotonic()
            self.samples.append((now, sum(self.received)))
            while len(self.samples) > 2 and self.samples[1][0] <= now - 2:
                self.samples.popleft()

    def end(self, success):
        with self.lock:
            self.active = False
            self.finished = time.monotonic()
            self.success = success

    def snapshot(self):
        with self.lock:
            if not self.label:
                return None
            now = self.finished or time.monotonic()
            start, base = self.samples[0]
            count = sum(self.received)
            size = sum(self.sizes) if all(self.sizes) else None
            rate = 0
            if self.active and now - self.samples[-1][0] < 2:
                rate = max(0, count - base) / max(0.05, now - start)
            return {
                "label": self.label,
                "active": self.active,
                "received": count,
                "total": size,
                "estimated": not all(self.exact),
                "speed": round(rate),
                "average": round(count / max(0.05, now - self.started)),
                "success": None if self.active else self.success,
            }

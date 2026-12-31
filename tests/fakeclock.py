import time


class Clock:
    """Lässt nur die Uhr der Displayseiten vorgehen."""

    def __init__(self, monkeypatch):
        from geartux import lcd

        self.offset = 0.0
        fake = type("T", (), {"monotonic": lambda: time.monotonic() + self.offset,
                              "localtime": time.localtime, "strftime": time.strftime})  # fmt: skip
        monkeypatch.setattr(lcd, "time", fake)

    def add(self, seconds):
        self.offset += seconds

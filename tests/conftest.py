import os

import pytest

os.environ["GEARTUX_LANG"] = "de"  # vor dem Laden von geartux, die Texte stehen danach fest

from geartux import macros, sim, sound, update, vault
from geartux.config import Config
from geartux.manager import Manager


@pytest.fixture(autouse=True)
def _dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(update, "LATEST", "http://127.0.0.1:9/")  # Tests fragen nie wirklich bei GitHub


@pytest.fixture
def rig(tmp_path):
    """Startet eine Verwaltung mit frei steckbaren simulierten Geräten."""

    class Rig:
        def __init__(self):
            self.nodes, self.g19, self.space, self.events = {}, None, None, []
            self.kb = sim.LogKeyboard()
            self.m = None
            self.mic_audio = []
            self.vault = vault.Memory()

        def plug(self, pid, transport, name="Gerät"):
            i = sim.info(f"/dev/sim{len(self.nodes)}", pid, name)
            self.nodes[i.key] = (i, transport)
            return i.key

        def open(self, i):
            t = self.nodes[i.key][1]
            if isinstance(t, Exception):
                raise t
            return t

        def open_mic(self, pid, listener):
            self.mic_audio.append(sim.SimMicAudio(pid, listener))
            return self.mic_audio[-1]

        def start(self):
            self.m = Manager(
                Config(tmp_path / "config.json"),
                lambda: [i for i, _ in self.nodes.values()],
                self.open,
                lambda: self.g19,
                macros.MacroEngine(self.kb),
                self.events.append,
                    lambda: self.space.connect() if self.space else None,
                self.open_mic,
                self.vault,
                sound.Demo,
            )
            self.m.start()
            return self.m

        def wait_device(self, name):
            return sim.wait_for(
                lambda: next((d for d in self.m.status()["devices"] if name in d["name"] and d["online"]), None)
            )["id"]

    r = Rig()
    yield r
    if r.m:
        r.m.stop()

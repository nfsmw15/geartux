"""TeamSpeak-Seite und Umschalten gegen eine nachgebaute ClientQuery-Schnittstelle."""

import socketserver
import threading
import time

import pytest

from geartux import sim, teamspeak
from geartux.g19 import L_KEYS
from geartux.online import Problem
from geartux.sim import wait_for

KEY = "AAAA-BBBB-CCCC-DDDD-EEEE-FFFF"


# cid, pid, channel_order (Raum darüber), Name; absichtlich durcheinander
ROOMS = [(4, 2, 3, "Drehbank"), (3, 2, 0, "Fräse"), (6, 0, 2, "Geheim"), (1, 0, 0, "[*spacer0]---"), (9, 0, 8, "[cspacer1]Lounge"), (2, 0, 1, "Werkstatt"),
         (7, 0, 6, "Flugplatz"), (8, 0, 99, "Verwaist")]  # fmt: skip


class Handler(socketserver.StreamRequestHandler):
    def send(self, *lines):
        self.wfile.write("".join(f"{x}\n\r" for x in lines).encode())

    def handle(self):
        s = self.server
        s.conns.append(self.connection)
        self.send("TS3 Client", 'Welcome to the TeamSpeak 3 ClientQuery interface, type "help" for a list', "selected schandlerid=1")
        known = False
        for raw in self.rfile:
            cmd, *args = raw.decode().split()
            data = []
            if cmd == "auth":
                known = args == [f"apikey={KEY}"]
                self.send("error id=0 msg=ok" if known else "error id=1538 msg=invalid\\sparameter")
                continue
            if not known:
                self.send("error id=1796 msg=currently\\snot\\spossible")
                continue
            if not s.online:
                self.send("error id=1794 msg=not\\sconnected")
                continue
            if s.inject and cmd == "whoami":
                self.send(s.inject)
                s.inject = ""
            if cmd == "clientnotifyregister":
                s.registered.append(args)
            elif cmd == "use":
                data = ["selected schandlerid=1"]
            elif cmd == "whoami":
                data = [f"clid=5 cid={s.room}"]
            elif cmd == "channelvariable":
                data = [f"cid={s.room} channel_name=Werkstatt\\s\\p\\sFr\u00e4se"]
            elif cmd == "clientvariable":
                data = ["clid=5 " + " ".join(f"{k}={s.me[k]}" for k in args[1:])]
            elif cmd == "clientupdate":
                k, v = args[0].split("=")
                s.me[k] = int(v)
            elif cmd == "channellist":
                rows = [f"cid={c} pid={p} channel_order={o} channel_name={n} total_clients=0" for c, p, o, n in ROOMS]
                data = ["|".join(rows[:4]), "|".join(rows[4:])]
            elif cmd == "clientmove":
                assert args[1] == "clid=5"
                room = args[0].removeprefix("cid=")
                if room == "6":
                    self.send("error id=781 msg=invalid\\schannel\\spassword")
                    continue
                s.room = room
            elif cmd == "clientlist":
                mine = " ".join(f"{k}={v}" for k, v in s.me.items())
                data = ["notifytalkstatuschange schandlerid=1 status=1", "|".join([f"clid=5 cid={s.room} client_type=0 client_nickname=Ich {mine}", *s.others])]
            self.send(*data, "error id=0 msg=ok")


@pytest.fixture
def ts(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".ts3client").mkdir()
    (tmp_path / ".ts3client/clientquery.ini").write_text(f"[General]\napi_key={KEY}\n")
    s = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    s.daemon_threads = True
    s.online, s.conns, s.room = True, [], "2"
    s.registered, s.inject = [], ""
    s.me = {"client_input_muted": 0, "client_output_muted": 0, "client_away": 0}
    s.others = ["clid=7 cid=2 client_type=0 client_nickname=Anna\\s\\/\\sB client_flag_talking=1 client_input_muted=0",
                "clid=8 cid=3 client_type=0 client_nickname=Woanders", "clid=9 cid=2 client_type=1 client_nickname=Bot"]  # fmt: skip
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(teamspeak.TeamSpeak.__init__, "__defaults__", (s.server_address[1],))
    yield s
    s.shutdown()
    s.server_close()


def test_read_and_toggle(ts, tmp_path):
    t = teamspeak.TeamSpeak()
    v = t.read()
    assert v["channel"] == "Werkstatt | Fräse" and not v["mikrofon"]
    assert [(p["name"], p["me"], p["talking"]) for p in v["people"]] == [("Anna / B", False, True), ("Ich", True, False)]
    assert t.toggle("mikrofon") == "Mikrofon stumm" and t.read()["mikrofon"]
    assert t.toggle("mikrofon") == "Mikrofon an" and t.toggle("ton") == "Ton stumm" and t.toggle("abwesend") == "Abwesend"
    assert [(r["name"], r["depth"], r["people"], r["here"]) for r in t.rooms()] == [
        ("Werkstatt", 0, 2, True), ("Fräse", 1, 1, False), ("Drehbank", 1, 0, False), ("Geheim", 0, 0, False),
        ("Flugplatz", 0, 0, False), ("Lounge", 0, 0, False), ("Verwaist", 0, 0, False)]  # fmt: skip
    assert len(ts.conns) == 1
    ts.conns[0].shutdown(2)  # TeamSpeak neu gestartet
    assert t.read()["ton"] and len(ts.conns) == 2
    ts.online = False
    assert t.read() == {"connected": False, "people": []}
    with pytest.raises(Problem, match="keinem Server"):
        t.toggle("ton")
    t.close()
    (tmp_path / ".ts3client/clientquery.ini").write_text("api_key=falsch\n")
    with pytest.raises(Problem, match="lehnt den Schlüssel ab"):
        t.read()
    (tmp_path / ".ts3client/clientquery.ini").unlink()
    with pytest.raises(Problem, match="Schlüssel von ClientQuery fehlt"):
        t.read()
    with pytest.raises(Problem, match="ClientQuery ist aus"):
        teamspeak.TeamSpeak(1).read()


def test_display_page_and_key(ts, rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    m.lcd_config({"pages": ["clock", "teamspeak"], "page": "teamspeak"})
    feed = m.g19.display.feeds["teamspeak"]
    wait_for(lambda: isinstance(feed.value, dict) and feed.value["people"])
    m.g19.display.render()
    ts.others[0] = ts.others[0].replace("talking=1", "talking=0")
    wait_for(lambda: not feed.value["people"][0]["talking"], 1)
    screen = m.g19.display

    def press(*names):
        for n in names:
            for data in (bytes([1 << L_KEYS.index(n), 0x80]), b"\0\x80"):
                kb.reports[0x81].put(data)

    press("DOWN", "UP", "OK")  # blättert nur und öffnet das Menü
    wait_for(lambda: screen.in_menu)
    time.sleep(0.3)
    assert not any(ts.me.values())
    press("OK")
    wait_for(lambda: feed.value["mikrofon"])
    press("DOWN", "OK")
    wait_for(lambda: feed.value["ton"])
    assert screen.in_menu and not ts.me["client_away"]
    screen.render()
    press("BACK")
    wait_for(lambda: not screen.in_menu)
    assert m.voice("teamspeak", "mikrofon") == "Mikrofon an"
    with pytest.raises(ValueError):
        m.voice("teamspeak", "quatsch")
    ts.others += [f"clid={i} cid=2 client_type=0 client_nickname=P{i} client_flag_talking={int(i == 19)}" for i in range(10, 20)]
    wait_for(lambda: len(feed.value["people"]) == 12)
    assert screen._people()[0]["name"] == "P19"
    screen.key("DOWN")
    assert screen._first("teamspeak", 12) == 1 and not screen.in_menu
    for name in ("OK", "UP", "OK"):  # Menü, letzter Eintrag: Raum wechseln
        screen.key(name)
    wait_for(lambda: isinstance(screen._rooms, list))
    assert screen._rooms[screen._row]["name"] == "Werkstatt"
    m.g19.display.render()
    for name in ("UP",) * 4:  # Verwaist, Lounge, Flugplatz, Geheim
        screen.key(name)
    screen.key("OK")
    wait_for(lambda: screen._toast and screen._toast[0] == "Der Raum braucht ein Passwort")
    assert ts.room == "2" and not screen.in_menu
    assert m.voice("teamspeak", "raum", "flug") == "Flugplatz" and ts.room == "7"
    wait_for(lambda: len(feed.value["people"]) == 1)
    assert m.voice("teamspeak", "raum", "nix") == "Kein Raum „nix“"
    m.g19.display.render()


def test_without_keyboard(ts, rig):
    m = rig.start()
    assert m.voice("teamspeak", "ton") == "Ton stumm"


def test_follow(ts):
    """Kommen, Gehen und Nachrichten, auch wenn sie mitten in einer Abfrage eintreffen."""
    seen, chats, on = [], [], [True]
    client = teamspeak.TeamSpeak(ts.server_address[1])
    t = threading.Thread(target=client.follow, args=(lambda: on[0], seen.append, lambda *a: chats.append(a)))
    t.start()
    assert wait_for(lambda: seen)
    assert len(ts.registered) == 6
    ts.others.append("clid=9 cid=2 client_type=0 client_nickname=Neu")
    ts.conns[-1].sendall(b"notifyclientmoved schandlerid=1 ctid=2 reasonid=0 clid=9\n\r")
    assert wait_for(lambda: any(p["name"] == "Neu" for p in seen[-1]["people"]))
    ts.inject = "notifytextmessage schandlerid=1 targetmode=1 msg=Hallo\\sdu invokerid=7 invokername=Anna"
    ts.conns[-1].sendall(b"notifytextmessage schandlerid=1 targetmode=2 msg=selbst invokerid=5 invokername=Ich\n\r")
    assert wait_for(lambda: chats)
    assert chats == [("Anna", "Hallo du", "private")]
    ts.conns[-1].sendall(b"notifyclientpoke schandlerid=1 invokerid=7 invokername=Anna invokeruid=x msg=Komm\\smal\n\r")
    assert wait_for(lambda: len(chats) == 2)
    assert chats[1] == ("Anna", "Komm mal", "poke")
    on[0] = False
    t.join(3)
    assert not t.is_alive()

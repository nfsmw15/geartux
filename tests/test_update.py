"""Updates: finden, laden, prüfen, installieren und die Seite „Über GearTux“."""

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
from test_gui import until, win  # noqa: F401

from geartux import update

DEB = b"!<arch>\n" + b"x" * 200_000
HELPER = Path(__file__).parent.parent / "data/install-update"


def release(version="99.1.0", digest=None, **asset):
    name = f"geartux_{version}_all.deb"
    return {"tag_name": f"v{version}", "body": "- Neues\r\n", "assets": [
        {"name": name, "digest": digest or "sha256:" + hashlib.sha256(DEB).hexdigest(),
         "browser_download_url": f"{update.PROJECT}/releases/download/v{version}/{name}", **asset}]}  # fmt: skip


def test_version_and_release():
    assert update.number("0.10.0") > update.number("0.9.0") > update.number("0.9-kaputt")
    r = update.parse(release())
    assert (r.version, r.notes) == ("99.1.0", "- Neues")
    assert update.parse({**release(), "assets": []}) is None  # Paket wird noch gebaut
    assert update.parse(release(digest="md5:1")) is None
    assert update.parse(release(browser_download_url="https://example.com/geartux_99.1.0_all.deb")) is None
    assert update.parse({"tag_name": "v1.0/../x"}) is None


@pytest.fixture
def github(monkeypatch):
    state = {"release": release(), "deb": DEB}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            data = json.dumps(state["release"]).encode() if self.path == "/latest" else state["deb"]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_a): ...

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{s.server_address[1]}"
    monkeypatch.setattr(update, "LATEST", f"{base}/latest")
    monkeypatch.setattr(update, "PROJECT", base)
    state["release"] = release()
    yield state
    s.shutdown()
    s.server_close()


def test_download(github, tmp_path):
    r = update.find()
    seen = []
    assert update.download(r, tmp_path, seen.append).read_bytes() == DEB
    assert seen[-1] == 100
    github["deb"] = DEB[:-1] + b"y"
    with pytest.raises(update.Problem, match="Prüfsumme"):
        update.download(r, tmp_path)
    assert list(tmp_path.glob("*.deb")) == []
    github["release"] = release("0.0.1")
    assert update.find() is None


def test_offline():
    with pytest.raises(update.Problem, match="nicht erreichbar"):
        update.find()


def test_about_page(win, github, tmp_path, monkeypatch):  # noqa: F811
    page = win.about_page
    until(lambda: "G502" in page.report.text())
    win.about_button.click()
    assert win.stack.currentWidget() is page and win.about_button.isChecked()
    page.check_button.click()
    until(lambda: not page.install_button.isHidden())
    assert "99.1.0" in win.about_button.text() and page.notes.text() == "- Neues"
    assert page.install_button.text() == "Zum Download"  # nicht über das Paket installiert

    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "pkexec").write_text(f'#!/bin/sh\nsha256sum "$2" > {tmp_path}/got\necho "$3" >> {tmp_path}/got\nexit $(cat {tmp_path}/code)\n')
    (fake / "pkexec").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}:{os.environ['PATH']}")
    monkeypatch.setattr(update, "can_install", lambda: True)
    restarted = []
    monkeypatch.setattr(win, "_check_update", lambda installed=False: restarted.append(page.busy))
    for code, text in (("126", "Abgebrochen"), ("4", "nicht geklappt"), ("0", "Installiert")):
        (tmp_path / "code").write_text(code)
        page.install_button.click()
        assert page.busy
        until(lambda: not page.busy)
        assert text in page.status.text()
        assert not Path(page._folder).exists()
    first, second = (tmp_path / "got").read_text().splitlines()
    assert first.split()[0] == second == hashlib.sha256(DEB).hexdigest()
    assert restarted == [False]


@pytest.mark.skipif(not shutil.which("dpkg-deb"), reason="nur auf Debian und Verwandten")
def test_helper_rejects(tmp_path):
    """Alles, was vor dem eigentlichen Installieren abgelehnt werden muss."""

    def run(path, digest):
        r = subprocess.run([str(HELPER), str(path), digest], capture_output=True, text=True, check=False)
        return r.returncode, r.stdout

    def build(package, version):
        root = tmp_path / package
        (root / "DEBIAN").mkdir(parents=True, exist_ok=True)
        root.chmod(0o755)
        (root / "DEBIAN").chmod(0o755)
        (root / "DEBIAN/control").write_text(f"Package: {package}\nVersion: {version}\nArchitecture: all\nMaintainer: x <x@localhost>\nDescription: x\n")
        subprocess.run(["dpkg-deb", "-b", str(root), str(tmp_path / "x.deb")], check=True, capture_output=True)
        return tmp_path / "x.deb", hashlib.sha256((tmp_path / "x.deb").read_bytes()).hexdigest()

    deb, digest = build("fremd", "9")
    assert run(deb, "0" * 64) == (3, "SHA-256 stimmt nicht\n")
    assert run(deb, digest) == (3, "Das ist kein Paket von GearTux\n")
    assert run(*build("geartux", "0"))[0] == 3
    assert run(deb, "")[0] == 3


def test_logo_button(win):  # noqa: F811
    from test_gui import open_tab

    page = open_tab(win, "G19", "Test")
    page.logo_button.click()
    assert not page.logo_button.isEnabled()
    page._logo_done()
    assert page.logo_button.isEnabled()


def test_desktop_notification(win, monkeypatch):  # noqa: F811
    shown = []
    monkeypatch.setattr(win.notifier, "show", lambda *a: shown.append(a) or True)
    r = update.parse(release())
    win._update_found(r)
    win._update_found(r)  # am nächsten Tag nicht noch einmal
    assert [a[:2] for a in shown] == [("Neue Version von GearTux", "Version 99.1.0 ist da.")]
    shown[0][2]()
    assert win.stack.currentWidget() is win.about_page

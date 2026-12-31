"""Token im Schlüsselbund, und was passiert, wenn er fehlt oder gesperrt ist."""

import json

import pytest

from geartux import online, vault
from geartux.sim import wait_for

TOKEN = "geheimes-token-123"


def on_disk(rig):
    return json.loads(rig.m.config.path.read_text())["lcd"]


def test_token_moves_into_the_vault(rig, tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"lcd": {"ha_url": "https://ha.example.org", "ha_token": TOKEN}}))
    m = rig.start()
    assert wait_for(lambda: rig.vault.items == {"ha_token": TOKEN})
    assert wait_for(lambda: on_disk(rig)["ha_token"] == vault.MARK)
    assert TOKEN not in m.config.path.read_text()
    c = m.lcd_config({"pve_url": "https://10.0.0.2", "pve_token_id": "root@pam!x", "pve_token": "pve-geheim"})
    assert c["vault"] and c["saved"] == ["ha_token", "pve_token"] and TOKEN not in str(c)
    assert "pve-geheim" not in m.config.path.read_text() and rig.vault.items["pve_token"] == "pve-geheim"
    m.lcd_config({"ha_url": ""})  # anderer Server: auch dort löschen
    assert "ha_token" not in rig.vault.items and on_disk(rig)["ha_token"] == ""


def test_locked_after_login(rig, tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"lcd": {"ha_url": "https://ha.example.org", "ha_token": vault.MARK}}))
    rig.vault.items, rig.vault.error = {"ha_token": TOKEN}, vault.Locked()
    m = rig.start()
    assert wait_for(lambda: m.vault_state == "locked")
    with pytest.raises(online.Problem, match="gesperrt"):
        online.build("homeassistant", m.config.data["lcd"]).read()
    with pytest.raises(ValueError, match="Entsperre"):  # stößt die Abfrage des Systems an
        m.online_check("homeassistant")
    assert wait_for(lambda: m.config.data["lcd"]["ha_token"] == TOKEN)
    assert on_disk(rig)["ha_token"] == vault.MARK


def test_without_vault_the_file_stays(rig):
    rig.vault.error = vault.Unavailable("weg")
    m = rig.start()
    c = m.lcd_config({"ha_url": "https://ha.example.org", "ha_token": TOKEN})
    assert not c["vault"] and on_disk(rig)["ha_token"] == TOKEN
    assert m.config.path.stat().st_mode & 0o077 == 0
    rig.vault.error = None
    m._vault_wake.set()
    assert wait_for(lambda: on_disk(rig)["ha_token"] == vault.MARK)


def test_addresses():
    assert online.parse_url("ha.example.org", "http", 8123) == ("https", "ha.example.org", 443, "")
    assert online.parse_url("ha.example.org:8443", "http", 8123) == ("https", "ha.example.org", 8443, "")
    for url, open_text in (("192.168.1.5", True), ("ha.local", True), ("ha.example.org", False), ("https://ha.local", False),
                           ("http://ha.example.org", True), ("http://localhost:8123", False), ("", False), ("a b", False)):  # fmt: skip
        assert online.unencrypted(url, "http", 8123) is open_text, url
    with pytest.raises(ValueError):
        online.check_token(vault.MARK)


def test_unencrypted_needs_consent(rig):
    m = rig.start()
    c = m.lcd_config({"ha_url": "http://192.168.1.5:8123", "ha_token": TOKEN})
    assert c["ha_plain"] is False
    with pytest.raises(ValueError, match="nicht erlaubt"):
        m.online_check("homeassistant")
    m.lcd_config({"ha_plain": True})
    assert isinstance(online.build("homeassistant", m.config.data["lcd"]), online.HomeAssistant)
    assert m.lcd_config({"ha_url": "http://192.168.1.6:8123", "ha_token": TOKEN})["ha_plain"] is False  # neue Adresse, neue Entscheidung
    with pytest.raises(ValueError):
        m.lcd_config({"ha_plain": "ja"})

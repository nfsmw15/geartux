# GearTux

[English version](README.en.md)

GearTux verwaltet Logitech-Geräte unter Linux: Mäuse, Tastaturen und Headsets, dazu die SpaceMouse von 3Dconnexion.
Angefangen hat es mit einer G19, für die es nur noch den alten g19daemon gab. Inzwischen ist daraus ein Programm für
alles geworden, was auf dem Schreibtisch steht.

Eine Konsole braucht man dafür nicht. Nach der Installation startet GearTux bei der Anmeldung mit und sitzt als
Symbol im Infobereich.

![Profile im Speicher einer G502](docs/maus.png)

## Was geht

**G19:** G1 bis G12 auf drei Ebenen belegen, Makros, eine Farbe je M-Taste, Displayhelligkeit und eigene Seiten auf dem
Display.

**G502 und andere Mäuse mit HID++ 2.0:** DPI, Abtastrate, LEDs und die Profile im Speicher der Maus. Vor der ersten Änderung
wird der Speicher gesichert.

**G Pro X und andere HID++-Headsets:** Mithörton, Equalizer, Akkustand und Abschaltzeit, je nach Modell. Beim PRO X Wireless
sieht man auch, ob das Mikrofon stumm ist.

**Mikrofonfilter und Raumklang:** mit jedem Headset, auch von anderen Herstellern. Der Filter mindert Rauschen und
Tastaturklappern und gleicht die Lautstärke an, der Raumklang macht aus 7.1 oder 5.1 Ton für Kopfhörer. Beides steht unter
„Ton“, läuft mit PipeWire und ist für reines PulseAudio vorbereitet. Dort ist es noch nicht auf einem echten System getestet.

**G915 und ähnliche Tastaturen:** G-Tasten und LED-Effekte je Zone.

**SpaceMouse Pro und andere 3Dconnexion-Geräte:** Geschwindigkeit und Richtung je Achse, Totzone, Tasten und LED.
Dafür wird `spacenavd` ab Version 1.0 benutzt.

G-Tasten und SpaceMouse können in jedem Programm anders belegt sein. Für SolidCraft, FreeCAD und Blender sind die
gängigen Befehle schon als Werkzeuge hinterlegt.

Für jedes Gerät gibt es einen Reiter „Test“, der gedrückte Tasten anzeigt und bei Bedarf die LEDs durchschaltet.

### Ausprobiert mit

G19, G502, PRO X Wireless, M720 und SpaceMouse Pro. Andere Geräte sollten gehen, wenn sie HID++ 2.0 sprechen.
Rückmeldungen dazu sind willkommen, am besten mit der Ausgabe von `geartux list`.

### Geht nicht

G13, G15, G510, alte Mäuse mit HID++ 1.0, Farben einzelner Tasten, Tastenbelegung der MX-Reihe und der Equalizer der PRO X 2.
Bei Headsets am Klinkenstecker gehen nur Mikrofonfilter und Raumklang.

## Das Display der G19

![Proxmox, Mumble und Raumliste auf dem Display](docs/display.png)

Uhr, Systemwerte, Medien, Geräte mit Akkustand, G-Tasten, Prozesse, Laufwerke, Erreichbarkeit von Servern, Home Assistant,
Proxmox, TeamSpeak, Mumble, Stoppuhr, Timer, ein Bild oder die Ausgabe eines eigenen Befehls.

Mit Links und Rechts wechselt man die Seite, Hoch, Runter und OK bedienen sie.

- **Home Assistant:** zeigt ausgewählte Entitäten und schaltet Lichter, Steckdosen, Rollläden, Szenen und Skripte.
  Schlösser, Türen und Tore werden absichtlich nur angezeigt.
- **Proxmox:** Knoten, VMs, Container, Speicher und Sicherungen. GearTux liest nur, ein API-Token mit der Rolle PVEAuditor
  genügt. Dazu die Temperatur der Laufwerke. Die der CPU gibt es,
  wenn die Proxmox-Oberfläche um eine Temperaturanzeige erweitert ist oder auf dem Knoten `prometheus-node-exporter` läuft.
- **Meldungen aus TeamSpeak:** wer deinen Raum betritt oder verlässt, dazu Chatnachrichten und Anstupser. Beides lässt sich abschalten.
- **TeamSpeak 3:** Leute im Raum, stumm schalten, Raum wechseln. Das Addon ClientQuery muss an sein.
- **TeamSpeak 6:** Leute anzeigen und stumm schalten. „Remote Apps“ einschalten und GearTux erlauben. Zum Stummschalten
  einmalig in den Tastenbelegungen von TeamSpeak eine Aktion anlegen und statt einer Taste den Menüpunkt am Display
  drücken. Den Raum wechseln kann man nicht, das gibt die Schnittstelle nicht her.
- **Mumble:** Leute im Raum, stumm schalten, Raum wechseln. Für die vollständige Raumliste in Mumble (ab 1.4, auch Flatpak)
  unter Einstellungen, Plugins „GearTux“ aktivieren. Fehlt der Eintrag, Mumble neu starten.

## Installation

### Debian 12, Ubuntu 22.04, Linux Mint 21 oder neuer

Das `.deb` von der [Download-Seite](https://github.com/nfsmw15/geartux/releases) laden, doppelklicken, installieren. Rechte
und Autostart richtet das Paket ein.

Bei einem Update einfach das neue Paket darüber installieren. Ein offenes Fenster startet sich danach selbst neu.

### Fedora, Arch, openSUSE

Projekt herunterladen und im Ordner ausführen:

```bash
sudo ./install.sh
```

Das Skript wurde auf diesen Systemen noch nicht getestet.

### Vorher beenden

g19daemon, Solaar und Piper bitte vorher schließen. Zwei Programme am selben Gerät kommen sich in die Quere.

## Gut zu wissen

- Die automatische Umschaltung je Programm läuft unter X11 und unter GNOME mit Wayland. KDE unter Wayland verrät das aktive
  Programm nicht, dort schaltet man im Fenster oder am Display um.
- Das PRO X Wireless spielt die eigene Stimme nur ein, solange ein Programm das Mikrofon benutzt. GearTux hält es deshalb
  offen. Aufgenommen wird nichts, und abschalten lässt es sich auch.

## Updates

GearTux sieht täglich bei GitHub nach einer neuen Version und zeigt sie links unten an. Unter „Über GearTux“ installierst du sie mit
einem Klick, das System fragt dabei nach deinem Passwort. Die Suche lässt sich unter „Einstellungen“ abschalten.

## Sicherheit

- Der Dienst läuft ohne Root-Rechte, öffnet keinen Port und ist nur für dein Benutzerkonto erreichbar.
- Token für Home Assistant und Proxmox liegen im Schlüsselbund des Systems. Gibt es keinen, stehen sie in einer Datei, die nur dein
  Konto lesen kann.
- Adressen mit `http://` übertragen das Token lesbar. GearTux sendet es erst, wenn du das mit einem Kästchen ausdrücklich erlaubst.
- Texte auf G-Tasten stehen unverschlüsselt in den Einstellungen. Lege dort keine Passwörter ab.
- Damit Einstellungen und Makros ohne Root gehen, bekommt das angemeldete Benutzerkonto Zugriff auf Logitech-Geräte und die virtuelle
  Tastatur (`/dev/uinput`). Das gilt dann für alle Programme dieses Kontos.

## Sprache

Deutsch und Englisch. GearTux nimmt die Sprache des Desktops, ändern lässt sie sich unter „Einstellungen“. Eine weitere Sprache ist
eine einzige Datei: `geartux/lang/en.json` kopieren und die rechte Seite übersetzen.

## Kommandozeile

Muss man nicht benutzen, kann man aber:

```bash
geartux list
geartux set g502 dpi 1600
geartux mumble raum Halle/Werkstatt
```

`geartux demo` startet die Oberfläche mit simulierten Geräten.

## Selbst bauen

```bash
sudo apt install g++ pkg-config qtbase5-dev
```

```bash
sh packaging/build-deb.sh
```

Das Paket liegt danach in `dist/`. Die Tests laufen mit `python3 -m pytest -q` gegen simulierte Geräte.

## Lizenz und Dank

GPL-3.0 oder neuer, siehe [LICENSE](LICENSE). `mumble-plugin/MumblePlugin.h` stammt vom Mumble-Projekt und steht unter dessen
[Lizenz](mumble-plugin/LICENSE.mumble).

Viel Wissen über die Protokolle kommt aus [Solaar](https://github.com/pwr-Solaar/Solaar),
[libratbag](https://github.com/libratbag/libratbag) und [HeadsetControl](https://github.com/Sapd/HeadsetControl), die
Stummerkennung des PRO X Wireless aus Glinux-Hub-GProX.

GearTux hat nichts mit Logitech oder 3Dconnexion zu tun. Die Namen gehören den jeweiligen Firmen.

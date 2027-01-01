# Änderungen

## 0.11.1

- Anstupser aus TeamSpeak erscheinen auf dem Display
- „Aufnehmen und anhören“ geht auch ohne Mikrofonfilter. Mit Filter hört man die Aufnahme erst ohne und dann mit ihm
- Headsets: Das automatische Ausschalten ist jetzt eine Auswahl von „Nie“ bis 240 Minuten. Bisher stand dort 0, obwohl das PRO X Wireless nach 30 Minuten ausging
- Der Test „Display neu starten“ ist weg
- TeamSpeak pokes appear on the display, the microphone test compares with and without filter, and headset auto power-off is now a list that shows the real value

## 0.11.0

- Neue Seite „Ton“ für jedes Headset und Mikrofon, auch ohne Logitech
- Mikrofonfilter: mindert Rauschen und Tastaturklappern, gleicht die Lautstärke an und entfernt Brummen. Mit „Aufnehmen und anhören“ hört man, was die anderen hören
- Virtueller 7.1-Raumklang über Kopfhörer, mit Test aus allen Richtungen
- New "Sound" page: microphone filter and virtual surround for any headset

## 0.10.2

- Hinweise auf neue Versionen und schwache Akkus erscheinen jetzt als normale Meldung des Desktops, auch ohne Symbol im Infobereich. Ein Klick auf die Meldung öffnet GearTux

## 0.10.1

- Proxmox: Temperaturen kommen jetzt direkt aus Proxmox. SSDs und NVMe immer, Festplatten in der Einzelansicht eines Knotens, die CPU, wenn die Oberfläche von Proxmox um eine Temperaturanzeige erweitert ist. Sonst bleibt der `prometheus-node-exporter`
- Unter Home Assistant und Proxmox steht deutlicher, ob das Token im Schlüsselbund liegt

## 0.10.0

- Neue Seite „Über GearTux“ mit Version, Anleitung, Lizenz, Datenschutz und Angaben für Fehlermeldungen
- Updates: GearTux sucht täglich bei GitHub und installiert die neue Version auf Knopfdruck. Die Suche lässt sich abschalten
- Token für Home Assistant und Proxmox liegen jetzt im Schlüsselbund des Systems, vorhandene ziehen von selbst um
- Öffentliche Adressen ohne `https://` davor werden verschlüsselt angesprochen
- Behoben: „Display neu starten“ beendete das Fenster
- Unverschlüsselte Adressen (`http://`) funktionieren erst, wenn du das mit einem Kästchen ausdrücklich erlaubst. Das gilt auch für bereits eingerichtete
- New "About GearTux" page and one-click updates

## 0.9.0

- Oberfläche, Display und Kommandozeile gibt es jetzt auch auf Englisch. GearTux richtet sich nach dem Desktop, umstellen geht unter Einstellungen
- TeamSpeak 3 und 6: Meldungen am Display, wenn jemand den Raum betritt oder verlässt, und bei Chatnachrichten
- Proxmox: Temperaturen der Knoten, wenn dort der `prometheus-node-exporter` läuft
- Test, ob das Logitech-Logo der G19 nach einem Neustart des Displays wieder erscheint
- English translation of the window, the display and the command line

## 0.8.2

- Mumble: Unterräume stehen eingerückt unter ihrem Raum, in der Reihenfolge von Mumble
- `geartux mumble raum Halle/AFK` findet auch Räume mit gleichem Namen

## 0.8.1

- Mumble-Erweiterung auch für das Flatpak
- Knopf „Prüfen“ zeigt, was bei Mumble noch fehlt

## 0.8.0

- Erweiterung für Mumble: alle Räume und Leute am Display

## 0.7

- TeamSpeak 6, Mumble und mehr Einzelheiten zu Proxmox
- Fenster startet sich nach einem Update selbst neu
- Lautstärke am Headset löst keine Mikrofon-Einblendung mehr aus

## 0.6

- Displayseiten für Home Assistant, Proxmox und TeamSpeak 3
- Displaytasten der G19 reagieren zuverlässig
- Helles Design und Kontrast-Design, Blauanteil einstellbar

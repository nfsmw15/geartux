# GearTux

[Deutsche Version](README.md)

GearTux manages Logitech devices on Linux: mice, keyboards and headsets, plus the 3Dconnexion SpaceMouse. It started with
a G19 and an old g19daemon that was the only thing left for it. By now it covers pretty much everything on the desk.

You don't need a terminal to use it. Once installed, GearTux starts when you log in and lives in the system tray.

![Onboard profiles of a G502](docs/mouse.png)

## What works

**G19:** G1 to G12 on three layers, macros, a colour per M-key, display brightness and custom pages on the display.

**G502 and other HID++ 2.0 mice:** DPI, polling rate, LEDs and the profiles stored in the mouse. The onboard memory is backed
up before the first change.

**G Pro X and other HID++ headsets:** sidetone, equaliser, battery level and auto power-off, depending on the model. On the
PRO X Wireless you can also see whether the microphone is muted.

**G915 and similar keyboards:** G-keys and LED effects per zone.

**SpaceMouse Pro and other 3Dconnexion devices:** speed and direction per axis, dead zone, buttons and LED. This uses
`spacenavd` 1.0 or later.

G-keys and the SpaceMouse can behave differently in each application. Common commands for SolidCraft, FreeCAD and Blender are
already included.

Every device has a test tab that shows key presses and can cycle through the LEDs.

**Microphone filter and surround sound:** work with any headset, whatever the brand. The filter reduces noise and keyboard
clatter and evens out the volume; surround turns 7.1 or 5.1 into sound for headphones. Both are under "Sound" and run on
PipeWire. Plain PulseAudio is supported too but hasn't been tested on a real system yet.

### Tried with

G19, G502, PRO X Wireless, M720 and SpaceMouse Pro. Other devices should work if they speak HID++ 2.0. Reports are welcome,
ideally with the output of `geartux list`.

### Doesn't work

G13, G15, G510, old HID++ 1.0 mice, per-key colours, button mapping on the MX series and the PRO X 2 equaliser. Headsets on
a 3.5 mm jack only get the microphone filter and surround sound.

## The G19 display

![Proxmox, Mumble and the channel list on the display](docs/display.en.png)

Clock, system load, media, devices with battery level, G-keys, processes, drives, server reachability, Home Assistant,
Proxmox, TeamSpeak, Mumble, stopwatch, timer, a picture, or the output of any command you like.

Left and right switch pages; up, down and OK control the current one.

- **Home Assistant:** shows the entities you pick and switches lights, sockets, covers, scenes and scripts. Locks, doors and
  gates are display-only on purpose.
- **Proxmox:** nodes, VMs, containers, storage and backups. Read-only, an API token with the PVEAuditor role is enough.
  Drive temperatures are included. The CPU temperature needs a sensor add-on for the Proxmox interface, or `prometheus-node-exporter` on the node.
- **TeamSpeak messages:** who joins or leaves your channel, plus chat messages and pokes. Both can be turned off.
- **TeamSpeak 3:** people in your channel, mute, switch channels. Needs the ClientQuery addon.
- **TeamSpeak 6:** people and mute. Turn on "Remote Apps" and allow GearTux. To mute, add an action once in TeamSpeak's key
  bindings and press the menu entry on the display instead of a key. Switching channels isn't possible, the API doesn't
  offer it.
- **Mumble:** people in your channel, mute, switch channels. For the full channel list, enable "GearTux" under Settings,
  Plugins in Mumble (1.4 or later, Flatpak works too). If it isn't listed, restart Mumble.

## Installation

### Debian 12, Ubuntu 22.04, Linux Mint 21 or newer

Get the `.deb` from the [releases page](https://github.com/nfsmw15/geartux/releases), double-click it and install. The package
takes care of permissions and autostart.

To update, install the new package over the old one. An open window restarts itself.

### Fedora, Arch, openSUSE

Download the project and run this in its folder:

```bash
sudo ./install.sh
```

The script hasn't been tested on these systems yet.

### Before you start

Close g19daemon, Solaar and Piper first. Two programs talking to the same device get in each other's way.

## Good to know

- Switching by application works on X11 and on GNOME with Wayland. KDE on Wayland doesn't tell other programs which window is
  active, so there you switch in the window or on the display.
- The PRO X Wireless only plays sidetone while some program is using the microphone, so GearTux keeps it open. Nothing is
  recorded, and you can turn this off.

## Updates

GearTux looks for a new version on GitHub once a day and shows it at the bottom left. Install it with one click under "About GearTux",
the system asks for your password. You can turn the check off under Settings.

## Security

- The service runs without root, opens no port and only your user account can reach it.
- Home Assistant and Proxmox tokens are kept in the system's keyring. Without one they go into a file only your account can read.
- `http://` addresses expose the token. GearTux doesn't send it until you tick a box to allow that.
- Text on G-keys is stored unencrypted in the settings. Don't put passwords there.
- To work without root, the logged-in user gets access to Logitech devices and the virtual keyboard (`/dev/uinput`). That applies to
  every program running under that account.

## Language

English and German. GearTux follows the desktop, you can change it under Settings. Another language is a single file: copy
`geartux/lang/en.json` and translate the right-hand side. The code and its comments are in German.

## Command line

Optional:

```bash
geartux list
geartux set g502 dpi 1600
geartux mumble room Hall/Workshop
```

`geartux demo` opens the interface with simulated devices.

## Building

```bash
sudo apt install g++ pkg-config qtbase5-dev
```

```bash
sh packaging/build-deb.sh
```

The package ends up in `dist/`. Tests run with `python3 -m pytest -q` against simulated devices.

## Licence and credits

GPL-3.0 or later, see [LICENSE](LICENSE). `mumble-plugin/MumblePlugin.h` comes from the Mumble project and is covered by
[its licence](mumble-plugin/LICENSE.mumble).

Much of the protocol knowledge comes from [Solaar](https://github.com/pwr-Solaar/Solaar),
[libratbag](https://github.com/libratbag/libratbag) and [HeadsetControl](https://github.com/Sapd/HeadsetControl); mute
detection for the PRO X Wireless is based on Glinux-Hub-GProX.

GearTux is not affiliated with Logitech or 3Dconnexion. All names belong to their owners.

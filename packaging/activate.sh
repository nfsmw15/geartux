#!/bin/sh
# Nach der Installation: Rechte und Autostart sofort wirksam machen, ohne Neustart.
systemctl --global enable geartux.service >/dev/null 2>&1 || true
modprobe uinput 2>/dev/null || true
if [ -d /run/udev ]; then
    udevadm control --reload 2>/dev/null || true
    udevadm trigger --action=change --subsystem-match=hidraw 2>/dev/null || true
    udevadm trigger --action=change --subsystem-match=usb --attr-match=idVendor=046d 2>/dev/null || true
    udevadm trigger --action=change --sysname-match=uinput 2>/dev/null || true
    udevadm settle --timeout=5 2>/dev/null || true
fi
# Dienst bei allen angemeldeten Personen (neu) starten
if [ -d /run/systemd/system ]; then
    for dir in /run/user/[0-9]*; do
        uid=${dir##*/}
        [ -S "$dir/bus" ] && [ "$uid" -ge 1000 ] || continue
        name=$(id -nu "$uid" 2>/dev/null) || continue
        for cmd in daemon-reload "restart geartux.service"; do
            # shellcheck disable=SC2086
            timeout 15 systemctl --user --machine="$name@.host" $cmd >/dev/null 2>&1 || true
        done
    done
fi
exit 0

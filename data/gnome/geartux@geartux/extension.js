import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';

// Schickt dem GearTux-Dienst bei jedem Fensterwechsel die Kennungen der offenen Programme, keine Fenstertitel.
function report() {
    const win = global.display.focus_window;
    const params = {
        app: win?.get_wm_class() ?? '',
        instance: win?.get_wm_class_instance() ?? '',
        pid: win?.get_pid() ?? 0,
        windows: global.display.get_tab_list(Meta.TabList.NORMAL_ALL, null)
            .map(w => [w.get_wm_class() ?? '', w.get_wm_class_instance() ?? '', w.get_pid()]),
    };
    const address = Gio.UnixSocketAddress.new(`${GLib.get_user_runtime_dir()}/geartux.sock`);
    new Gio.SocketClient().connect_async(address, null, (client, result) => {
        try {
            const connection = client.connect_finish(result);
            const line = `${JSON.stringify({id: 1, method: 'focus', params})}\n`;
            connection.get_output_stream().write_bytes_async(
                new GLib.Bytes(new TextEncoder().encode(line)), GLib.PRIORITY_DEFAULT, null, (stream, res) => {
                    try {
                        stream.write_bytes_finish(res);
                    } catch {
                        // Dienst gerade beendet
                    }
                    connection.close_async(GLib.PRIORITY_DEFAULT, null, null);
                });
        } catch {
            // Dienst läuft nicht: der nächste Wechsel meldet sich wieder
        }
    });
}

export default class GearTuxExtension {
    enable() {
        this._signal = global.display.connect('notify::focus-window', report);
        report();
    }

    disable() {
        global.display.disconnect(this._signal);
        this._signal = null;
    }
}

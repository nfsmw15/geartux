/* Liest den Raumbaum aus dem Hauptfenster von Mumble, denn die Schnittstelle für Erweiterungen kennt nur eine flache Liste.
 *
 * Benutzt nur öffentliche Aufrufe von Qt: die Zeilen der Ansicht "qtvUsers" und je Zeile die Daten, die Mumble auch beim
 * Ziehen mit der Maus herausgibt (Raum ja/nein, Nummer). Eigene Datei, weil sie zur Qt-Fassung von Mumble passen muss.
 * Passt etwas nicht, lädt geartux.c sie nicht oder bekommt -1, und die Liste bleibt flach.
 */
#define QT_NO_VERSION_TAGGING
#include <QAbstractItemView>
#include <QApplication>
#include <QDataStream>
#include <QMimeData>

#include <condition_variable>
#include <memory>
#include <mutex>
#include <vector>

namespace {
struct Room {
	int id, depth;
};

struct Job {
	std::mutex lock;
	std::condition_variable ready;
	bool done = false;
	std::vector< Room > rooms;
};

void walk(const QAbstractItemModel &model, const QModelIndex &parent, int depth, std::vector< Room > &out) {
	for (int row = 0; depth < 64 && row < model.rowCount(parent); row++) {
		const QModelIndex index = model.index(row, 0, parent);
		const std::unique_ptr< QMimeData > drag(model.mimeData({ index }));
		if (!drag)
			continue;
		QDataStream data(drag->data(QStringLiteral("mumble/dragentry")));
		bool room  = false;
		quint32 id = 0;
		data >> room >> id;
		if (data.status() != QDataStream::Ok || !room)
			continue;
		out.push_back({ static_cast< int >(id), depth });
		walk(model, index, depth + 1, out);
	}
}

void read(std::vector< Room > &out) {
	for (QWidget *w : QApplication::allWidgets()) {
		if (w->objectName() != QLatin1String("qtvUsers"))
			continue;
		if (auto *view = qobject_cast< QAbstractItemView * >(w); view && view->model())
			walk(*view->model(), QModelIndex(), 0, out);
		return;
	}
}
} // namespace

/* Anzahl der Räume oder -1. Wartet höchstens 0,8 s auf den Hauptfaden, der beim Beenden seinerseits auf uns wartet. */
extern "C" __attribute__((visibility("default"))) int geartux_tree(int *ids, int *depths, int most) {
	if (!qApp)
		return -1;
	auto job = std::make_shared< Job >(); /* lebt weiter, falls der Hauptfaden erst nach der Frist dazu kommt */
	QMetaObject::invokeMethod(
		qApp,
		[job] {
			std::vector< Room > rooms;
			read(rooms);
			std::lock_guard< std::mutex > guard(job->lock);
			job->rooms = std::move(rooms);
			job->done  = true;
			job->ready.notify_one();
		},
		Qt::QueuedConnection);
	std::unique_lock< std::mutex > guard(job->lock);
	if (!job->ready.wait_for(guard, std::chrono::milliseconds(800), [&] { return job->done; }) || job->rooms.empty()
		|| job->rooms.size() > static_cast< size_t >(most))
		return -1;
	int n = 0;
	for (const Room &r : job->rooms) {
		ids[n]      = r.id;
		depths[n++] = r.depth;
	}
	return n;
}

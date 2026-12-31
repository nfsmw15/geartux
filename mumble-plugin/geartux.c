/* GearTux-Erweiterung für Mumble ab 1.4.
 *
 * Mumbles D-Bus nennt weder alle Räume noch alle Leute. Diese Erweiterung beantwortet beides auf einem
 * Unix-Socket, den nur die eigene Anmeldung erreicht. Eine Zeile Anfrage, eine Zeile JSON als Antwort:
 *   state        eigener Raum, Leute darin, wer spricht, eigene Schalter
 *   rooms        alle Räume mit Personenzahl, möglichst in Mumbles Reihenfolge und mit ihrer Tiefe im Baum
 *   join <id>    in diesen Raum wechseln
 */
#define _GNU_SOURCE
#define MUMBLE_PLUGIN_API_MAJOR_MACRO 1 /* älteste Fassung, damit auch Mumble 1.4 sie lädt */
#define MUMBLE_PLUGIN_API_MINOR_MACRO 0
#define MUMBLE_PLUGIN_API_PATCH_MACRO 0
#define MUMBLE_PLUGIN_NO_DEFAULT_FUNCTION_DEFINITIONS
#include "MumblePlugin.h"

#include <dlfcn.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/eventfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#define MAX_TALKING 128

extern inline const char *mumble_errorMessage(int16_t errorCode); /* sonst fehlt sie beim Bauen ohne -O */

static struct MumbleAPI_v_1_0_x api;
static mumble_plugin_id_t self;
static pthread_t worker;
static int stop_fd = -1, listen_fd = -1;
static struct sockaddr_un address = { .sun_family = AF_UNIX };
static struct stat bound;

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER; /* schützt talking */
static mumble_userid_t talking[MAX_TALKING];
static size_t talkers;

/* -- Text sammeln ------------------------------------------------------------------------------ */
struct text {
	char *data;
	size_t size, room;
	bool failed;
};

static void add(struct text *t, const char *s, size_t n) {
	if (t->failed)
		return;
	if (t->size + n > t->room) {
		size_t room = (t->size + n) * 2 + 256;
		char *more  = realloc(t->data, room);
		if (!more) {
			t->failed = true;
			return;
		}
		t->data = more;
		t->room = room;
	}
	memcpy(t->data + t->size, s, n);
	t->size += n;
}

__attribute__((format(printf, 2, 3))) static void put(struct text *t, const char *format, ...) {
	char part[128];
	va_list args;
	va_start(args, format);
	int n = vsnprintf(part, sizeof part, format, args);
	va_end(args);
	add(t, part, n < 0 ? 0 : (size_t) n < sizeof part ? (size_t) n : sizeof part - 1);
}

static void quote(struct text *t, const char *s) {
	add(t, "\"", 1);
	for (; *s; s++) {
		if (*s == '"' || *s == '\\')
			put(t, "\\%c", *s);
		else if ((unsigned char) *s < 0x20)
			put(t, "\\u%04x", *s);
		else
			add(t, s, 1);
	}
	add(t, "\"", 1);
}

/* -- Anfragen ---------------------------------------------------------------------------------- */
static bool stopping(void) {
	struct pollfd p = { stop_fd, POLLIN, 0 };
	return poll(&p, 1, 0) != 0;
}

static bool is_talking(mumble_userid_t user) {
	bool found = false;
	pthread_mutex_lock(&lock);
	for (size_t i = 0; i < talkers && !found; i++)
		found = talking[i] == user;
	pthread_mutex_unlock(&lock);
	return found;
}

static mumble_error_t state(struct text *t, mumble_connection_t c, mumble_userid_t me) {
	mumble_channelid_t room;
	mumble_userid_t *users = NULL;
	const char *name       = NULL;
	size_t count           = 0;
	bool muted = false, deaf = false;
	mumble_error_t e;
	if ((e = api.getChannelOfUser(self, c, me, &room)) || (e = api.isLocalUserMuted(self, &muted))
		|| (e = api.isLocalUserDeafened(self, &deaf)) || (e = api.getChannelName(self, c, room, &name)))
		return e;
	put(t, "{\"connected\":true,\"room\":%d,\"muted\":%s,\"deaf\":%s,\"name\":", (int) room, muted ? "true" : "false", deaf ? "true" : "false");
	quote(t, name);
	api.freeMemory(self, name);
	if ((e = api.getUsersInChannel(self, c, room, &users, &count)))
		return e;
	put(t, ",\"people\":[");
	const char *comma = "";
	for (size_t i = 0; i < count && !stopping(); i++) {
		if (api.getUserName(self, c, users[i], &name))
			continue; /* gerade gegangen */
		put(t, "%s{\"me\":%s,\"talking\":%s,\"name\":", comma, users[i] == me ? "true" : "false", is_talking(users[i]) ? "true" : "false");
		quote(t, name);
		put(t, "}");
		api.freeMemory(self, name);
		comma = ",";
	}
	put(t, "]}");
	api.freeMemory(self, users);
	return MUMBLE_EC_OK;
}

/* tree.cpp liegt neben dieser Datei im Ordner geartux. Nur zur passenden Qt-Fassung laden. */
static int read_tree(int *ids, int *depths, int most) {
	static int (*tree)(int *, int *, int) = NULL;
	static bool tried                     = false;
	if (!tried) {
		tried                      = true;
		const char *(*version)(void) = NULL;
		*(void **) &version          = dlsym(RTLD_DEFAULT, "qVersion");
		Dl_info here;
		char path[4096];
		if (!version || strncmp(version(), "5.", 2) || !dladdr((void *) read_tree, &here) || !here.dli_fname)
			return -1;
		const char *slash = strrchr(here.dli_fname, '/');
		int folder        = slash ? (int) (slash - here.dli_fname) : 0;
		if ((size_t) snprintf(path, sizeof path, "%.*s/geartux/qt5.so", folder, here.dli_fname) >= sizeof path)
			return -1;
		/* RTLD_NOW: Fehlt auch nur eine Funktion, scheitert es hier und nicht mitten in Mumble.
		   RTLD_NODELETE: Ein Auftrag kann noch in Mumbles Warteschlange stehen, wenn wir schon weg sind. */
		void *lib = dlopen(path, RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
		if (lib)
			*(void **) &tree = dlsym(lib, "geartux_tree");
	}
	return tree ? tree(ids, depths, most) : -1;
}

static void add_room(struct text *t, mumble_connection_t c, mumble_channelid_t id, int depth, const char **comma) {
	const char *name       = NULL;
	mumble_userid_t *users = NULL;
	size_t people          = 0;
	if (api.getChannelName(self, c, id, &name))
		return; /* gerade gelöscht */
	if (!api.getUsersInChannel(self, c, id, &users, &people))
		api.freeMemory(self, users);
	put(t, "%s{\"id\":%d,\"people\":%zu,", *comma, (int) id, people);
	if (depth >= 0)
		put(t, "\"depth\":%d,", depth);
	put(t, "\"name\":");
	quote(t, name);
	put(t, "}");
	api.freeMemory(self, name);
	*comma = ",";
}

static mumble_error_t rooms(struct text *t, mumble_connection_t c, mumble_userid_t me) {
	mumble_channelid_t here, *ids = NULL;
	size_t count = 0;
	mumble_error_t e;
	if ((e = api.getChannelOfUser(self, c, me, &here)) || (e = api.getAllChannels(self, c, &ids, &count)))
		return e;
	const char *comma = "";
	int *order        = calloc(count ? count : 1, 2 * sizeof *order);
	/* Nur ein vollständiger Baum zählt, sonst fehlten Räume in der Liste */
	bool sorted = order && read_tree(order, order + count, (int) count) == (int) count;
	put(t, "{\"connected\":true,\"room\":%d,\"rooms\":[", (int) here);
	for (size_t i = 0; i < count && !stopping(); i++)
		add_room(t, c, sorted ? order[i] : ids[i], sorted ? order[count + i] : -1, &comma);
	put(t, "]}");
	free(order);
	api.freeMemory(self, ids);
	return MUMBLE_EC_OK;
}

/* "join 12". Ohne sscanf und strtol, die hier gebaut eine neuere glibc verlangen als Debian 12 und Mint 21 haben. */
static bool wanted_room(const char *ask, mumble_channelid_t *room) {
	if (strncmp(ask, "join ", 5) || !ask[5] || strlen(ask) > 5 + 9)
		return false;
	*room = 0;
	for (ask += 5; *ask; ask++) {
		if (*ask < '0' || *ask > '9')
			return false;
		*room = *room * 10 + (*ask - '0');
	}
	return true;
}

static void answer(struct text *t, const char *ask) {
	mumble_connection_t c;
	mumble_userid_t me;
	bool ready = false;
	mumble_channelid_t id;
	mumble_error_t e = api.getActiveServerConnection(self, &c);
	if (!e)
		e = api.isConnectionSynchronized(self, c, &ready);
	if (e == MUMBLE_EC_NO_ACTIVE_CONNECTION || e == MUMBLE_EC_CONNECTION_NOT_FOUND || (!e && !ready)) {
		put(t, "{\"connected\":false}");
		return;
	}
	if (!e)
		e = api.getLocalUserID(self, c, &me);
	if (!e) {
		if (!strcmp(ask, "state"))
			e = state(t, c, me);
		else if (!strcmp(ask, "rooms"))
			e = rooms(t, c, me);
		else if (wanted_room(ask, &id)) {
			e = api.requestUserMove(self, c, me, id, NULL);
			if (!e)
				put(t, "{\"connected\":true}");
		} else {
			put(t, "{\"error\":\"unknown request\"}");
			return;
		}
	}
	if (e) {
		t->size = 0;
		put(t, "{\"error\":");
		quote(t, mumble_errorMessage(e));
		put(t, "}");
	}
}

/* -- Socket ------------------------------------------------------------------------------------ */
static void serve(int fd) {
	char ask[64];
	size_t n             = 0;
	struct timeval limit = { 1, 0 };
	struct text t        = { 0 };
	setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof limit);
	setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof limit);
	while (n < sizeof ask - 1) {
		ssize_t got = recv(fd, ask + n, sizeof ask - 1 - n, 0);
		if (got <= 0)
			return;
		n += (size_t) got;
		if (memchr(ask, '\n', n))
			break;
	}
	ask[n] = 0;
	ask[strcspn(ask, "\n")] = 0;
	answer(&t, ask);
	put(&t, "\n");
	for (size_t sent = 0; !t.failed && sent < t.size;) {
		ssize_t did = send(fd, t.data + sent, t.size - sent, MSG_NOSIGNAL);
		if (did <= 0)
			break;
		sent += (size_t) did;
	}
	free(t.data);
}

static void *work(void *unused) {
	(void) unused;
	struct pollfd p[2] = { { stop_fd, POLLIN, 0 }, { listen_fd, POLLIN, 0 } };
	for (;;) {
		if (poll(p, 2, -1) < 0) {
			if (errno == EINTR)
				continue;
			return NULL;
		}
		if (p[0].revents)
			return NULL;
		int fd = accept4(listen_fd, NULL, NULL, SOCK_CLOEXEC);
		if (fd >= 0) {
			serve(fd);
			close(fd);
		}
	}
}

static void close_all(void) {
	struct stat now;
	if (bound.st_ino && !stat(address.sun_path, &now) && now.st_ino == bound.st_ino && now.st_dev == bound.st_dev)
		unlink(address.sun_path); /* nicht das eines zweiten Mumble */
	memset(&bound, 0, sizeof bound);
	if (listen_fd >= 0)
		close(listen_fd);
	if (stop_fd >= 0)
		close(stop_fd);
	listen_fd = stop_fd = -1;
}

/* -- Aufrufe von Mumble ------------------------------------------------------------------------ */
mumble_error_t mumble_init(mumble_plugin_id_t id) {
	const char *dir = getenv("XDG_RUNTIME_DIR"); /* gehört nur der eigenen Anmeldung */
	const char *app = getenv("FLATPAK_ID");      /* dort ist nur dieser Unterordner auch von außen zu sehen */
	bool boxed      = app && *app;
	size_t size     = sizeof address.sun_path;
	self            = id;
	talkers         = 0;
	if (!dir || *dir != '/'
		|| (size_t) snprintf(address.sun_path, size, "%s%s%s/geartux-mumble.sock", dir, boxed ? "/app/" : "", boxed ? app : "") >= size)
		return MUMBLE_EC_GENERIC_ERROR;
	stop_fd   = eventfd(0, EFD_CLOEXEC);
	listen_fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	unlink(address.sun_path);
	if (stop_fd < 0 || listen_fd < 0 || fchmod(listen_fd, 0600) || bind(listen_fd, (struct sockaddr *) &address, sizeof address)
		|| stat(address.sun_path, &bound) || listen(listen_fd, 8) || pthread_create(&worker, NULL, work, NULL)) {
		close_all();
		return MUMBLE_EC_GENERIC_ERROR;
	}
	return MUMBLE_EC_OK;
}

void mumble_shutdown(void) {
	uint64_t one = 1;
	if (stop_fd < 0)
		return;
	if (write(stop_fd, &one, sizeof one) == sizeof one)
		pthread_join(worker, NULL); /* ein laufender API-Aufruf bricht nach 0,8 s von selbst ab */
	close_all();
}

void mumble_onUserTalkingStateChanged(mumble_connection_t connection, mumble_userid_t user, mumble_talking_state_t now) {
	(void) connection;
	bool on  = now == MUMBLE_TS_TALKING || now == MUMBLE_TS_WHISPERING || now == MUMBLE_TS_SHOUTING;
	size_t i = 0;
	pthread_mutex_lock(&lock);
	while (i < talkers && talking[i] != user)
		i++;
	if (on && i == talkers && talkers < MAX_TALKING)
		talking[talkers++] = user;
	else if (!on && i < talkers)
		talking[i] = talking[--talkers];
	pthread_mutex_unlock(&lock);
}

void mumble_onUserRemoved(mumble_connection_t connection, mumble_userid_t user) {
	mumble_onUserTalkingStateChanged(connection, user, MUMBLE_TS_PASSIVE);
}

void mumble_onServerDisconnected(mumble_connection_t connection) {
	(void) connection;
	pthread_mutex_lock(&lock);
	talkers = 0;
	pthread_mutex_unlock(&lock);
}

void mumble_registerAPIFunctions(void *functions) {
	api = *(struct MumbleAPI_v_1_0_x *) functions;
}

void mumble_releaseResource(const void *pointer) {
	(void) pointer; /* alle Texte sind fest */
}

static struct MumbleStringWrapper fixed(const char *s) {
	struct MumbleStringWrapper w = { s, strlen(s), false };
	return w;
}

struct MumbleStringWrapper mumble_getName(void) {
	return fixed("GearTux");
}

struct MumbleStringWrapper mumble_getAuthor(void) {
	return fixed("GearTux");
}

struct MumbleStringWrapper mumble_getDescription(void) {
	return fixed("Zeigt Räume und Leute auf dem Display der G19 und wechselt den Raum.");
}

mumble_version_t mumble_getAPIVersion(void) {
	mumble_version_t v = { 1, 0, 0 };
	return v;
}

mumble_version_t mumble_getPluginFunctionsVersion(void) {
	return mumble_getAPIVersion();
}

mumble_version_t mumble_getVersion(void) {
	return mumble_getAPIVersion();
}

uint32_t mumble_getFeatures(void) {
	return MUMBLE_FEATURE_NONE;
}

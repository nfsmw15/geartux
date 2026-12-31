/* Ersatz für libusb: Anfragen warten, bis der Test sie mit Daten oder einem Fehler beantwortet. */
#include <libusb-1.0/libusb.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static pthread_mutex_t m = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t events = PTHREAD_MUTEX_INITIALIZER; /* wie im Original bearbeitet immer nur einer die Ereignisse */
static struct libusb_transfer *wait_[16], *done[16];
static int nw, nd, refuse;
int fake_waiting(void) { return nw; }
void fake_refuse(int on) { refuse = on; }
int fake_answer(int endpoint, const unsigned char *data, int len, int status) {
    pthread_mutex_lock(&m);
    int ok = 0;
    for (int i = 0; i < nw && !ok; i++) {
        struct libusb_transfer *t = wait_[i];
        if (t->endpoint != endpoint || t->type != LIBUSB_TRANSFER_TYPE_INTERRUPT || t->timeout || t->length < len) continue;
        if (endpoint == 0x81 && t->length != 2) continue; /* volle 2-Byte-Pakete beenden nur eine 2-Byte-Anfrage */
        memcpy(t->buffer, data, len);
        t->actual_length = len;
        t->status = status;
        memmove(wait_ + i, wait_ + i + 1, (--nw - i) * sizeof *wait_);
        done[nd++] = t;
        ok = 1;
    }
    pthread_mutex_unlock(&m);
    return ok;
}
struct libusb_transfer *LIBUSB_CALL libusb_alloc_transfer(int n) { (void)n; return calloc(1, sizeof(struct libusb_transfer)); }
void LIBUSB_CALL libusb_free_transfer(struct libusb_transfer *t) { free(t); }
int LIBUSB_CALL libusb_submit_transfer(struct libusb_transfer *t) {
    if (refuse) return LIBUSB_ERROR_NO_DEVICE;
    pthread_mutex_lock(&m); wait_[nw++] = t; pthread_mutex_unlock(&m);
    return 0;
}
int LIBUSB_CALL libusb_cancel_transfer(struct libusb_transfer *t) {
    pthread_mutex_lock(&m);
    for (int i = 0; i < nw; i++) if (wait_[i] == t) {
        memmove(wait_ + i, wait_ + i + 1, (--nw - i) * sizeof *wait_);
        t->status = LIBUSB_TRANSFER_CANCELLED; t->actual_length = 0; done[nd++] = t; break;
    }
    pthread_mutex_unlock(&m);
    return 0;
}
int LIBUSB_CALL libusb_handle_events_timeout_completed(libusb_context *c, struct timeval *tv, int *x) {
    (void)c; (void)x;
    for (long us = tv->tv_sec * 1000000 + tv->tv_usec; us > 0; us -= 1000) {
        pthread_mutex_lock(&events);
        pthread_mutex_lock(&m);
        struct libusb_transfer *t = nd ? done[0] : 0;
        if (t) memmove(done, done + 1, --nd * sizeof *done);
        pthread_mutex_unlock(&m);
        if (t) t->callback(t);
        pthread_mutex_unlock(&events);
        if (t) return 0;
        usleep(1000);
    }
    return 0;
}

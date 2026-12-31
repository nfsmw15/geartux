/* Mikrofonfilter von GearTux als LADSPA-Baustein für PipeWire und PulseAudio.
 *
 * Trittschall weg, Rauschen mindern, Sprechpausen absenken, Lautstärke angleichen, Spitzen begrenzen.
 * Das Rauschen wird je Frequenz aus den leisesten Momenten geschätzt (Minimum-Statistik) und mit dem
 * Log-Spektral-Schätzer nach Ephraim und Malah abgezogen. Sprache erkennt der Baustein an ihrer Grundfrequenz,
 * Tastaturklappern hat keine.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>

/* Der hier benutzte Teil der LADSPA-Schnittstelle 1.1, der Aufbau ist fest vorgegeben */
typedef float Data;
typedef void *Handle;
typedef struct { int kind; Data low, high; } Hint;
typedef struct Descriptor {
	unsigned long id;
	const char *label;
	int properties;
	const char *name, *maker, *copyright;
	unsigned long ports;
	const int *port_kinds;
	const char *const *port_names;
	const Hint *hints;
	void *data;
	Handle (*instantiate)(const struct Descriptor *, unsigned long);
	void (*connect_port)(Handle, unsigned long, Data *);
	void (*activate)(Handle);
	void (*run)(Handle, unsigned long);
	void (*run_adding)(Handle, unsigned long);
	void (*set_run_adding_gain)(Handle, Data);
	void (*deactivate)(Handle);
	void (*cleanup)(Handle);
} Descriptor;
enum { INPUT = 1, OUTPUT = 2, CONTROL = 4, AUDIO = 8 };
enum { BELOW = 1, ABOVE = 2, TOGGLED = 4, DEFAULT_1 = 0x240, DEFAULT_MIDDLE = 0xC0 };
enum { P_IN, P_OUT, P_NOISE, P_PAUSES, P_LEVEL, P_BASS, P_LATENCY, PORTS };

#define MAXN 4096
#define HISTORY 8 /* Abschnitte der Minimum-Suche */

typedef struct {
	Data *port[PORTS];
	int n, hop, bins, section, filled, count, slot, frames;
	float rate, window[MAXN], in[MAXN], out[MAXN], ready[MAXN], re[2 * MAXN], im[2 * MAXN], cosine[MAXN], sine[MAXN];
	float past[2 * MAXN], energy[8]; /* doppelt so lang, damit auch tiefe Stimmen mehrere Schwingungen hineinbringen */
	float smooth[MAXN / 2 + 1], low[HISTORY][MAXN / 2 + 1], now_low[MAXN / 2 + 1], noise[MAXN / 2 + 1], prior[MAXN / 2 + 1];
	float x1, x2, y1, y2, b0, b1, b2, a1, a2;
	float gate, hold, level, limit, lag;
	int streak;
} Voice;

static void fft(const Voice *v, int n, float *re, float *im, int inverse)
{
	for (int i = 1, j = 0; i < n; i++) {
		int bit = n >> 1;
		for (; j & bit; bit >>= 1)
			j ^= bit;
		j ^= bit;
		if (i < j) {
			float t = re[i]; re[i] = re[j]; re[j] = t;
			t = im[i]; im[i] = im[j]; im[j] = t;
		}
	}
	for (int len = 2; len <= n; len <<= 1) {
		int half = len / 2, step = 2 * v->n / len;
		for (int i = 0; i < n; i += len)
			for (int k = 0; k < half; k++) {
				float c = v->cosine[k * step], s = inverse ? v->sine[k * step] : -v->sine[k * step];
				int a = i + k, b = a + half;
				float r = re[b] * c - im[b] * s, m = re[b] * s + im[b] * c;
				re[b] = re[a] - r; im[b] = im[a] - m;
				re[a] += r; im[a] += m;
			}
	}
}

/* Integralexponentialfunktion E1, Näherung nach Abramowitz und Stegun 5.1.53 und 5.1.54 */
static float e1(float x)
{
	if (x < 1)
		return -logf(x) - 0.57721566f + x * (0.99999193f + x * (-0.24991055f + x * (0.05519968f + x * (-0.00976004f + x * 0.00107857f))));
	return expf(-x) / x * (x * x + 2.334733f * x + 0.250621f) / (x * x + 3.330657f * x + 1.681534f);
}

static float port(const Voice *v, int p, float low, float high)
{
	float x = v->port[p] ? *v->port[p] : low;
	return x >= low ? (x <= high ? x : high) : low; /* fängt auch NaN ab */
}

/* Wie deutlich ist eine Grundfrequenz zwischen 70 und 400 Hz? 0 bis 1, *period ist ihr Abstand. */
static float voiced(Voice *v, const float *gains, float *period)
{
	float *re = v->re, *im = v->im;
	int n = 2 * v->n, top = (int)(3000 * n / v->rate), bottom = (int)(65 * n / v->rate);
	for (int i = 0; i < n; i++) {
		re[i] = v->past[i] * sinf((float)M_PI * i / n);
		im[i] = 0;
	}
	fft(v, n, re, im, 0);
	for (int k = 0; k <= n / 2; k++) {
		float g = gains[k / 2], p = k > bottom && k <= top ? (re[k] * re[k] + im[k] * im[k]) * g * g : 0;
		re[k] = p;
		if (k && k < n / 2)
			re[n - k] = p;
	}
	memset(im, 0, n * sizeof *im);
	fft(v, n, re, im, 1);
	float best = 0, whole = re[0] + 1e-9f;
	int from = (int)(v->rate / 400), to = (int)(v->rate / 70);
	for (int lag = from; lag < to; lag++)
		if (re[lag] > re[lag - 1] && re[lag] >= re[lag + 1]) {
			float x = (float)lag / n, r = re[lag] / whole / ((1 - x) * cosf((float)M_PI * x) + sinf((float)M_PI * x) / (float)M_PI);
			if (r > best) {
				best = r;
				*period = lag;
			}
		}
	return best < 1 ? best : 1;
}

static void frame(Voice *v)
{
	int n = v->n, bins = v->bins;
	float *re = v->re, *im = v->im;
	static const float floor_db = 30;
	float strength = port(v, P_NOISE, 0, 1), least = powf(10, -strength * floor_db / 20);
	float gains[MAXN / 2 + 1], keep_re[MAXN / 2 + 1], keep_im[MAXN / 2 + 1], speech = 0, hiss = 0;

	for (int i = 0; i < n; i++) {
		re[i] = v->in[i] * v->window[i];
		im[i] = 0;
	}
	fft(v, n, re, im, 0);

	int first = v->frames == 0, next = ++v->count >= v->section;
	if (next)
		v->count = 0;
	for (int k = 0; k < bins; k++) {
		float p = re[k] * re[k] + im[k] * im[k] + 1e-12f;
		keep_re[k] = re[k];
		keep_im[k] = im[k];
		v->smooth[k] = first ? p : 0.8f * v->smooth[k] + 0.2f * p;
		v->now_low[k] = first || v->smooth[k] < v->now_low[k] ? v->smooth[k] : v->now_low[k];
		if (first)
			for (int s = 0; s < HISTORY; s++)
				v->low[s][k] = v->smooth[k];
		if (next) {
			v->low[v->slot][k] = v->now_low[k];
			v->now_low[k] = v->smooth[k];
		}
		float m = v->now_low[k];
		for (int s = 0; s < HISTORY; s++)
			m = v->low[s][k] < m ? v->low[s][k] : m;
		v->noise[k] = 2.2f * m; /* das Minimum liegt unter dem Mittel */
		float post = p / v->noise[k];
		if (post > 1000)
			post = 1000;
		float before = v->prior[k] / v->noise[k], now = post > 1 ? post - 1 : 0;
		float xi = 0.96f * (before < 1000 ? before : 1000) + 0.04f * now;
		if (xi < 0.0032f)
			xi = 0.0032f;
		float share = xi / (1 + xi), nu = share * post;
		float g = share * expf(0.5f * e1(nu > 1e-6f ? nu : 1e-6f));
		if (!(g < 1))
			g = 1;
		v->prior[k] = g * g * p;
		gains[k] = g > least ? g : least;
		speech += v->prior[k];
		hiss += v->noise[k];
	}
	if (next)
		v->slot = (v->slot + 1) % HISTORY;
	v->frames += v->frames < 1000000;

	/* Sprache: gleichbleibende Grundfrequenz, deutlich über dem Rauschen und nicht nur ein kurzer Schlag */
	memmove(v->past, v->past + v->hop, (2 * n - v->hop) * sizeof(float));
	memcpy(v->past + 2 * n - v->hop, v->in + n - v->hop, v->hop * sizeof(float));
	memmove(v->energy, v->energy + 1, 7 * sizeof(float));
	v->energy[7] = speech;
	float loudest = 0, lasting = speech;
	for (int i = 0; i < 8; i++)
		loudest = v->energy[i] > loudest ? v->energy[i] : loudest;
	for (int i = 2; i < 8; i++)
		lasting = v->energy[i] < lasting ? v->energy[i] : lasting;
	float seconds = v->hop / v->rate, lag = 0, tone = voiced(v, gains, &lag);
	int same = fabsf(lag - v->lag) < 0.12f * v->lag || fabsf(lag - 2 * v->lag) < 0.2f * v->lag || fabsf(2 * lag - v->lag) < 0.1f * v->lag;
	v->streak = tone > 0.5f && speech > 2 * hiss && speech > 1e-4f * n && lasting > 0.03f * loudest ? (same ? v->streak + 1 : 1) : 0;
	v->lag = lag;
	int talking = v->streak > 2;
	v->hold = talking ? 0.35f : v->hold - seconds;
	float closed = 1 - 0.95f * port(v, P_PAUSES, 0, 1), aim = v->hold > 0 ? 1 : closed;
	v->gate += (aim - v->gate) * (1 - expf(-seconds / (aim > v->gate ? 0.006f : 0.12f)));

	/* Lautstärke nur anhand von Sprache nachführen, sonst würde in Pausen das Rauschen hochgezogen */
	if (port(v, P_LEVEL, 0, 1) >= 0.5f) {
		if (v->streak > 15) { /* hier zählt nur, was sicher Stimme ist */
			float rms = sqrtf(2 * speech / (0.5f * n * (float)n)); /* mittleres Quadrat des Fensters: 0,5 */
			float want = 0.1f / (rms + 1e-6f), slow = want < v->level ? 0.25f : 1.2f;
			want = want > 10 ? 10 : want < 0.3f ? 0.3f : want;
			v->level += (want - v->level) * (1 - expf(-seconds / slow));
		}
	} else
		v->level += (1 - v->level) * 0.1f;

	for (int k = 0; k < bins; k++) {
		float g = gains[k] * v->gate;
		re[k] = keep_re[k] * g;
		im[k] = keep_im[k] * g;
		if (k && k < n / 2) {
			re[n - k] = re[k];
			im[n - k] = -im[k];
		}
	}
	fft(v, n, re, im, 1);
	/* Hann-Wurzel zweimal mit 75 % Überlappung ergibt zusammen 2 */
	for (int i = 0; i < n; i++)
		v->out[i] += re[i] * v->window[i] / (2.0f * n);
	memcpy(v->ready, v->out, v->hop * sizeof(float));
	memmove(v->out, v->out + v->hop, (n - v->hop) * sizeof(float));
	memset(v->out + n - v->hop, 0, v->hop * sizeof(float));
	memmove(v->in, v->in + v->hop, (n - v->hop) * sizeof(float));
}

static void activate(Handle h)
{
	Voice *v = h;
	memset(v->in, 0, sizeof v->in);
	memset(v->out, 0, sizeof v->out);
	memset(v->ready, 0, sizeof v->ready);
	memset(v->prior, 0, sizeof v->prior);
	memset(v->past, 0, sizeof v->past);
	memset(v->energy, 0, sizeof v->energy);
	v->filled = v->count = v->slot = v->frames = v->streak = 0;
	v->x1 = v->x2 = v->y1 = v->y2 = v->hold = v->lag = 0;
	v->gate = v->level = v->limit = 1;
}

static Handle instantiate(const Descriptor *d, unsigned long rate)
{
	(void)d;
	Voice *v = calloc(1, sizeof *v);
	if (!v || rate < 8000 || rate > 192000) {
		free(v);
		return NULL;
	}
	v->rate = rate;
	for (v->n = 256; v->n < MAXN && v->n < (int)(rate / 50); v->n *= 2)
		;
	v->hop = v->n / 4;
	v->bins = v->n / 2 + 1;
	v->section = (int)(0.25f * rate / v->hop) + 1;
	for (int i = 0; i < v->n; i++)
		v->window[i] = sinf((float)M_PI * (i + 0.0f) / v->n);
	for (int i = 0; i < v->n; i++) {
		v->cosine[i] = cosf((float)M_PI * i / v->n);
		v->sine[i] = sinf((float)M_PI * i / v->n);
	}
	/* Hochpass zweiter Ordnung bei 85 Hz */
	float w = 2 * (float)M_PI * 85 / rate, c = cosf(w), alpha = sinf(w) / 1.41421356f, a0 = 1 + alpha;
	v->b0 = v->b2 = (1 + c) / 2 / a0;
	v->b1 = -(1 + c) / a0;
	v->a1 = -2 * c / a0;
	v->a2 = (1 - alpha) / a0;
	activate(v);
	return v;
}

static void connect_port(Handle h, unsigned long p, Data *where)
{
	if (p < PORTS)
		((Voice *)h)->port[p] = where;
}

static void run(Handle h, unsigned long count)
{
	Voice *v = h;
	const float *in = v->port[P_IN];
	float *out = v->port[P_OUT], back = expf(-1 / (0.15f * v->rate));
	int bass = port(v, P_BASS, 0, 1) >= 0.5f;

	if (v->port[P_LATENCY])
		*v->port[P_LATENCY] = v->n;
	if (!in || !out)
		return;
	for (unsigned long i = 0; i < count; i++) {
		float x = isfinite(in[i]) ? in[i] : 0;
		float y = v->b0 * x + v->b1 * v->x1 + v->b2 * v->x2 - v->a1 * v->y1 - v->a2 * v->y2;
		if (fabsf(y) < 1e-20f)
			y = 0;
		v->x2 = v->x1; v->x1 = x;
		v->y2 = v->y1; v->y1 = y;
		v->in[v->n - v->hop + v->filled] = bass ? y : x;
		float o = v->ready[v->filled] * v->level, peak = fabsf(o);
		v->limit = 1 - (1 - v->limit) * back;
		if (peak * v->limit > 0.89f)
			v->limit = 0.89f / peak;
		out[i] = o * v->limit;
		if (++v->filled == v->hop) {
			v->filled = 0;
			frame(v);
		}
	}
}

static const int kinds[PORTS] = {INPUT | AUDIO, OUTPUT | AUDIO, INPUT | CONTROL, INPUT | CONTROL, INPUT | CONTROL, INPUT | CONTROL, OUTPUT | CONTROL};
static const char *const names[PORTS] = {"Input", "Output", "Noise", "Pauses", "Level", "Bass", "latency"};
static const Hint hints[PORTS] = {
	[P_NOISE] = {BELOW | ABOVE | DEFAULT_MIDDLE, 0, 1}, [P_PAUSES] = {BELOW | ABOVE | DEFAULT_MIDDLE, 0, 1},
	[P_LEVEL] = {TOGGLED | DEFAULT_1, 0, 1}, [P_BASS] = {TOGGLED | DEFAULT_1, 0, 1}};
static const Descriptor voice = {
	.id = 0x6774, .label = "geartux_voice", .name = "GearTux Mikrofonfilter", .maker = "GearTux", .copyright = "GPL-3.0-or-later",
	.ports = PORTS, .port_kinds = kinds, .port_names = names, .hints = hints, .instantiate = instantiate,
	.connect_port = connect_port, .activate = activate, .run = run, .cleanup = free};

__attribute__((visibility("default"))) const Descriptor *ladspa_descriptor(unsigned long i)
{
	return i ? NULL : &voice;
}

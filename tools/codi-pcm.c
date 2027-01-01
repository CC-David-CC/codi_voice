/* Codi Voice PCM transport for one fixed endpoint. Linux, PulseAudio API.
 * Keep all device IO in a short-lived child. The parent owns the WAV header,
 * durability checkpoints, playback deadline and foreground permission.
 */
#define _POSIX_C_SOURCE 200809L
#include <pulse/pulseaudio.h>
#include <signal.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <unistd.h>

static pa_mainloop *loop;
static pa_context *context;
static pa_stream *stream;
static const char *target;

static void tick(void) {
    if (pa_mainloop_iterate(loop, 1, NULL) < 0 ||
        !PA_CONTEXT_IS_GOOD(pa_context_get_state(context)) ||
        (stream && !PA_STREAM_IS_GOOD(pa_stream_get_state(stream)))) {
        exit(2);
    }
    if (stream && pa_stream_get_state(stream) == PA_STREAM_READY) {
        const char *route = pa_stream_get_device_name(stream);
        if (!route || strcmp(route, target)) exit(3);
    }
}

static unsigned number(const char *text, unsigned min, unsigned max) {
    char *end = NULL;
    long n = strtol(text, &end, 10);
    if (!end || *end || n < min || n > max) exit(1);
    return (unsigned)n;
}

static void open_stream(int record, const pa_sample_spec *spec, const char *label) {
    loop = pa_mainloop_new();
    if (!loop) exit(1);
    context = pa_context_new(pa_mainloop_get_api(loop), "Codi Voice");
    if (!context || pa_context_connect(context, NULL, PA_CONTEXT_NOAUTOSPAWN, NULL) < 0) exit(2);
    while (pa_context_get_state(context) != PA_CONTEXT_READY) tick();

    pa_proplist *props = pa_proplist_new();
    if (!props || pa_proplist_sets(props, "node.dont-reconnect", "true") < 0 ||
        pa_proplist_sets(props, "node.dont-fallback", "true") < 0 ||
        pa_proplist_sets(props, "node.dont-move", "true") < 0) exit(1);
    stream = pa_stream_new_with_proplist(context, label, spec, NULL, props);
    pa_proplist_free(props);
    if (!stream) exit(2);

    uint32_t size = (uint32_t)pa_usec_to_bytes(80000, spec);
    pa_buffer_attr attr = {UINT32_MAX, size, UINT32_MAX, UINT32_MAX, size};
    pa_stream_flags_t flags = PA_STREAM_DONT_MOVE | PA_STREAM_ADJUST_LATENCY;
    if (record) {
        if (pa_stream_connect_record(stream, target, &attr, flags) < 0) exit(2);
    } else {
        if (pa_stream_connect_playback(stream, target, &attr, flags, NULL, NULL) < 0) exit(2);
    }
    while (pa_stream_get_state(stream) != PA_STREAM_READY) tick();
}

static void record_audio(void) {
    for (;;) {
        tick();
        size_t available = pa_stream_readable_size(stream);
        if (available == (size_t)-1) exit(2);
        while (available) {
            const void *data = NULL;
            size_t count = 0;
            if (pa_stream_peek(stream, &data, &count) < 0 || !count || !data ||
                count > available || count > 1024 * 1024 || count % 2) exit(2);
            const unsigned char *ptr = data;
            size_t sent = 0;
            while (sent < count) {
                ssize_t n = write(STDOUT_FILENO, ptr + sent, count - sent);
                if (n <= 0) exit(2);
                sent += (size_t)n;
            }
            if (pa_stream_drop(stream) < 0) exit(2);
            available -= count;
        }
    }
}

static void drained(pa_stream *s, int success, void *ok) {
    (void)s;
    *(int *)ok = success;
}

static void play_audio(size_t frame) {
    unsigned char buf[8192];
    for (;;) {
        size_t space = pa_stream_writable_size(stream);
        if (space == (size_t)-1) exit(2);
        if (space < frame) {
            tick();
            continue;
        }
        size_t take = space < sizeof(buf) ? space : sizeof(buf);
        ssize_t count = read(STDIN_FILENO, buf, take - take % frame);
        if (count < 0 || (size_t)count % frame) exit(2);
        if (count == 0) break;
        if (pa_stream_write(stream, buf, (size_t)count, NULL, 0, PA_SEEK_RELATIVE) < 0) exit(2);
    }
    int success = 0;
    pa_operation *op = pa_stream_drain(stream, drained, &success);
    if (!op) exit(2);
    while (pa_operation_get_state(op) == PA_OPERATION_RUNNING) tick();
    pa_operation_unref(op);
    if (!success) exit(2);
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "check")) return 0;
    if (argc != 6 || !*argv[2] || argv[2][0] == '@') return 1;
    int record = !strcmp(argv[1], "record");
    if (!record && strcmp(argv[1], "play")) return 1;
    pid_t ppid = getppid();
    if (ppid <= 1 || prctl(PR_SET_PDEATHSIG, SIGTERM) < 0 || getppid() != ppid) return 1;
    target = argv[2];
    pa_sample_spec spec = {PA_SAMPLE_S16LE, number(argv[3], 8000, 192000),
                           (uint8_t)number(argv[4], 1, 2)};
    if (record && (spec.channels != 1 || spec.rate != 16000)) return 1;
    open_stream(record, &spec, argv[5]);
    if (record) record_audio();
    else play_audio(pa_frame_size(&spec));
    pa_stream_disconnect(stream);
    pa_stream_unref(stream);
    pa_context_disconnect(context);
    pa_context_unref(context);
    pa_mainloop_free(loop);
    return 0;
}

#include "studio_ui.h"
#include "core/studio_features.h"

#undef NDEBUG
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

/* Runs the simulator host of the editor against the project of
   data_tests.cpp, exported with and without diagnostics, and reads what it
   leaves on stderr. The editor shows the first 500 bytes of that when the
   simulator ends unexpectedly: the reason has to be in there, with the last
   lines of the log behind it. */
enum { SHOWN = 500, PAGE_CHANGES = 60 };
/* The numbers in the expected lines are the IDs of the fixture. */
typedef char fixture_ids[STUDIO_DATA_LEVEL == 4 && STUDIO_PAGE_COUNT == 3 ? 1 : -1];

static void fail(const char *what, const char *text) {
    fprintf(stderr, "%s:\n%s\n", what, text);
    exit(1);
}

/* The host is part of this program: its main has another name, and its
   three streams are files. The line that announces a frame still goes to
   the real stdout. */
static FILE *host_stdin, *host_stdout, *host_stderr;
#undef stdin
#undef stdout
#undef stderr
#define stdin host_stdin
#define stdout host_stdout
#define stderr host_stderr
#define main simulator_main
#include "hosts/simulator_main.c"
#undef main

int main(int argc, char **argv) {
    char name[1024], text[4 * SHOWN];
    assert(argc > 0 && strlen(argv[0]) + 8 < sizeof name);
    /* Next to this program, so every one of these checks has its own files. */
    snprintf(name, sizeof name, "%s.stdin", argv[0]);
    FILE *commands = fopen(name, "wb");
    assert(commands);
    /* More lines than the editor could show, and then a value outside the
       range of its data point: the host gives up, as it does when a
       simulated value does not fit. */
    for (int i = 0; i < PAGE_CHANGES; ++i)
        fprintf(commands, "page %d\n", (i + 1) % 2);
    fprintf(commands, "data %d 101\n", (int)STUDIO_DATA_LEVEL);
    assert(!fclose(commands));
    host_stdin = fopen(name, "rb");
#ifdef _WIN32
    host_stdout = fopen("NUL", "wb"); /* the frames are not looked at */
#else
    host_stdout = fopen("/dev/null", "wb");
#endif
    snprintf(name, sizeof name, "%s.stderr", argv[0]);
    /* A text file, as stderr is: on Windows a line end is two bytes. */
    host_stderr = fopen(name, "w");
    assert(host_stdin && host_stdout && host_stderr);
    const int status = simulator_main();
    assert(!fclose(host_stderr) && !fclose(host_stdout) && !fclose(host_stdin));

    FILE *written = fopen(name, "rb");
    assert(written);
    const size_t bytes = fread(text, 1, sizeof text - 1, written);
    assert(!fclose(written));
    /* The same without the carriage returns of Windows. */
    size_t length = 0;
    for (size_t i = 0; i < bytes; ++i)
        if (text[i] != '\r')
            text[length++] = text[i];
    text[length] = 0;
    if (status != 2)
        fail("the simulator did not refuse the value", text);
    static const char reason[] = "Simulator command failed\n";
#if defined(STUDIO_DIAGNOSTICS) && STUDIO_DIAGNOSTICS
    /* The reason first, then whole lines of the log: the newest page
       changes, why the command failed, and the stop. All of it fits into
       what the editor shows, although far more was said. */
    static const char end[] = "studio: data 4: value 101 outside 0..100\nstudio: stopped\n";
    static const char pages[] = "studio: page 1 shown\nstudio: page 0 shown\n";
    if (strncmp(text, reason, sizeof reason - 1) || strncmp(text + sizeof reason - 1, "studio: page ", 13))
        fail("the reason is not the first line", text);
    if (length < sizeof end + sizeof pages || strcmp(text + length - (sizeof end - 1), end))
        fail("the last lines of the log are missing", text);
    if (strncmp(text + length - (sizeof end - 1) - (sizeof pages - 1), pages, sizeof pages - 1))
        fail("the page changes before the failure are missing", text);
    if (bytes > SHOWN || PAGE_CHANGES * (sizeof pages - 1) / 2 <= SHOWN)
        fail("more than the editor shows", text);
    if (bytes < SHOWN / 2)
        fail("lines were dropped without need", text);
#else
    /* Without diagnostics the UI says nothing. */
    if (strcmp(text, reason))
        fail("unexpected output", text);
#endif
    return 0;
}

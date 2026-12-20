// Run with: cc -std=c11 -Wall -Wextra Tests/transport.c -lm -o build/transport && build/transport
#include "../Native/Transport.h"
#include <stdio.h>
#include <stdlib.h>

static unsigned checks;
#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "Failed on line %d: %s\n", __LINE__, #expr); exit(1); \
} ++checks; } while (0)

int main(void) {
    MNTransport t = MNNewTransport(true);
    MNSetSeek(&t, 923.457);
    MNCommands c = MNSample(&t, MNOpening, false, false, false, -1, -1, 1);
    CHECK(c.pause == MNNoChange && c.seek < 0 && !t.ready);
    c = MNSample(&t, MNBuffering, true, false, false, 0, 2310, 1.25);
    CHECK(c.pause == MNNoChange && c.seek < 0 && !t.ready);
    c = MNSample(&t, MNPlaying, true, true, true, .2, 2310, 1.5);
    CHECK(c.pause == MNPause && c.seek == 923.457 && !t.ready);
    c = MNSample(&t, MNPlaying, true, true, true, .3, 2310, 1.75);
    CHECK(c.pause == MNNoChange && c.seek < 0 && !t.ready);
    c = MNSample(&t, MNPlaying, true, true, true, .4, 2310, 2);
    CHECK(c.pause == MNPause && c.seek < 0 && t.position == 923.457);
    c = MNSample(&t, MNPaused, false, true, true, .4, 2310, 2.25);
    CHECK(c.pause == MNNoChange && t.paused && t.ready && t.position == 923.457);
    CHECK(MNPositionAt(&t, 923.457, 2.20, 2.25) == 923.457);
    MNSetSeek(&t, 17.234);
    c = MNSample(&t, MNPaused, false, true, true, .4, 2310, 2.5);
    CHECK(c.seek == 17.234 && t.position == c.seek && !t.ready);
    // Paused input can retain a stale VLCTime for an unlimited interval.
    c = MNSample(&t, MNBuffering, false, true, true, .4, 2310, 80);
    CHECK(c.pause == MNNoChange && c.seek < 0 && t.ready && t.position == 17.234);
    MNSetPause(&t, false);
    c = MNSample(&t, MNPaused, false, true, true, .4, 2310, 80.25);
    CHECK(c.pause == MNResume && c.seek < 0 && !t.ready);
    c = MNSample(&t, MNPlaying, true, true, true, .5, 2310, 80.5);
    CHECK(c.pause == MNNoChange && !t.ready && !t.paused && t.position == 17.234);
    c = MNSample(&t, MNESAdded, true, true, true, 17.59, 2310, 80.75);
    CHECK(t.position == 17.59 && t.ready && !t.paused);
    CHECK(fabs(MNPositionAt(&t, 17.59, 80.63, 80.75) - 17.71) < .001);
    CHECK(MNPositionAt(&t, 17.58, 80.6, 80.75) == 17.59);
    CHECK(MNPositionAt(&t, 17.59, 80, 80.75) == 17.84);
    c = MNSample(&t, MNBuffering, true, true, true, 17.94, 2310, 81);
    CHECK(t.ready && t.position == 17.94);
    c = MNSample(&t, MNBuffering, true, true, true, 17.94, 2310, 82);
    CHECK(!t.ready && !t.paused && t.position == 17.94);
    CHECK(MNPositionAt(&t, 17.94, 81, 82) == 17.94);
    c = MNSample(&t, MNBuffering, true, true, true, 18.25, 2310, 82.25);
    CHECK(t.ready && !t.paused && t.position == 18.25);
    MNSetSeek(&t, NAN);
    MNSetSeek(&t, INFINITY);
    c = MNSample(&t, MNPlaying, true, true, true, 18.5, 2310, 82.5);
    CHECK(c.seek < 0 && t.ready && t.position == 18.5);
    MNSetSeek(&t, -13);
    c = MNSample(&t, MNPlaying, true, true, true, 18.6, 2310, 82.75);
    CHECK(c.seek == 0 && t.position == 0);
    MNSetSeek(&t, 5000);
    c = MNSample(&t, MNPlaying, true, true, true, 18.7, 2310, 83);
    CHECK(c.seek == 2310 && t.position == 2310);
    c = MNSample(&t, MNStopped, false, false, false, -1, -1, 83.25);
    CHECK(t.ready && t.ended && t.paused && t.position == 2310);

    t = MNNewTransport(false);
    c = MNSample(&t, MNBuffering, false, true, true, 0, 60, 1);
    CHECK(!t.ready && !t.started);
    c = MNSample(&t, MNPlaying, true, true, true, .1, 60, 1.25);
    CHECK(t.ready && t.started && !t.paused);
    c = MNSample(&t, MNError, false, false, false, -1, -1, 2);
    CHECK(t.failed && !t.ready && t.paused);
    t = MNNewTransport(true);
    c = MNSample(&t, MNPaused, false, true, true, -1, 60, 1.5);
    CHECK(t.ready && t.paused && t.position == 0 && c.pause == MNNoChange);
    c = MNSample(&t, MNEnded, false, false, false, -1, 60, 2);
    CHECK(t.ready && t.ended && t.position == t.duration && t.paused);
    printf("%u transport checks passed.\n", checks);
    return 0;
}

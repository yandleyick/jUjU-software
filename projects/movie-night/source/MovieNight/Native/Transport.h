// Clock policy shared by the AppKit player and its portable regression test.
// VLCKit 3.7.3 caches the most recent event (possibly Buffering or ESAdded).
// libvlc 3 sends time changes only while playing, never for a paused seek.
#pragma once
#include <math.h>
#include <stdbool.h>

enum { MNStopped, MNOpening, MNBuffering, MNEnded, MNError, MNPlaying, MNPaused, MNESAdded };
enum { MNNoChange = -1, MNResume = 0, MNPause = 1 };

typedef struct {
    double position, duration, lastClock, lastAdvance;
    double pendingSeek, issuedSeek, issuedAt, lastCommand;
    int demand;
    bool started, paused, ready, ended, failed, seeking;
} MNTransport;

typedef struct {
    double seek; // seconds or -1
    int pause;   // MNNoChange, MNResume, MNPause
} MNCommands;

static inline MNTransport MNNewTransport(bool paused) {
    return (MNTransport){ .pendingSeek=-1, .issuedSeek=-1, .lastClock=-1,
        .lastCommand=-1, .demand=paused ? MNPause : MNNoChange, .paused=paused };
}

static inline void MNSetPause(MNTransport *t, bool paused) {
    t->demand = paused ? MNPause : MNResume;
    t->lastCommand = -1;
}

static inline void MNSetSeek(MNTransport *t, double seconds) {
    if (!isfinite(seconds)) return;
    t->pendingSeek = fmax(0, seconds);
    if (t->duration > 0) t->position = fmin(t->duration, t->pendingSeek);
}

// VLCKit reports the last timestamp asynchronously. Bring a moving clock up
// to the sample instant, capped at one callback interval. Never extrapolate a
// pending seek, a paused frame, an unavailable deck or an older callback.
static inline double MNPositionAt(const MNTransport *t, double observed, double emittedAt, double now) {
    if (!t->ready || t->paused || t->seeking || emittedAt <= 0 || now < emittedAt ||
        observed != t->position || t->issuedSeek >= 0 || t->pendingSeek >= 0) return t->position;
    return fmin(t->duration, t->position + fmin(.25, now - emittedAt));
}

static inline MNCommands MNSample(MNTransport *t, int state, bool playing, bool canPause,
                                  bool seekable, double clock, double length, double now) {
    MNCommands commands = {-1, MNNoChange};
    if (isfinite(length) && length > 0) t->duration = length;
    bool changed = isfinite(clock) && clock >= 0 && clock != t->lastClock;
    if (changed) {
        t->lastClock = clock;
        if (clock > 0) t->lastAdvance = now;
    }
    bool stopped = state == MNStopped && !playing && t->started && !canPause;
    t->ended = state == MNEnded || (stopped && t->duration > 0 && t->position >= t->duration - 2);
    t->failed = state == MNError || (stopped && !t->ended);
    t->ready = false;
    if (t->ended || t->failed) {
        t->paused = true;
        if (t->ended && t->duration > 0) { t->position = t->duration; t->ready = true; }
        return commands;
    }

    // Pausing before VLC declares an input pausable can stop the decoder.
    // Keep requests through opening, and retry until the actual state agrees.
    bool pauseObserved = state == MNPaused || ((t->paused || t->demand == MNPause) &&
                                             (state == MNBuffering || state == MNESAdded));
    bool available = canPause && state != MNOpening && (playing || pauseObserved);
    if (available && t->demand != MNNoChange) {
        if ((t->demand == MNPause) == !playing) t->demand = MNNoChange;
        else if (now - t->lastCommand > .4) {
            commands.pause = t->demand;
            t->lastCommand = now;
        }
    }
    if (available) t->started = true;
    if (playing && t->paused) {
        t->lastAdvance = 0;
        if (changed && clock > 0) t->lastAdvance = now;
        if (t->issuedSeek >= 0) t->issuedAt = now;
    }
    if (available) t->paused = !playing;
    if (t->pendingSeek >= 0 && available && seekable && t->duration > 0) {
        commands.seek = t->position = t->issuedSeek = fmin(t->pendingSeek, t->duration);
        t->pendingSeek = -1;
        t->issuedAt = now;
        t->lastAdvance = 0;
    } else if (changed && t->pendingSeek < 0 && t->duration > 0) {
        // Ignore delayed events from before the seek. A paused seek holds its
        // target until a fresh sample arrives after resuming.
        if (t->issuedSeek < 0 || (playing && (fabs(clock - t->issuedSeek) < .8 || now - t->issuedAt > 2.5))) {
            t->position = fmin(clock, t->duration);
            t->issuedSeek = -1;
        }
    }
    t->seeking = t->pendingSeek >= 0 || (t->issuedSeek >= 0 && (playing || now - t->issuedAt < .2));
    bool advancing = t->lastAdvance > 0 && now - t->lastAdvance < .85;
    t->ready = available && t->demand == MNNoChange && t->duration > 0 && seekable &&
        !t->seeking && (t->paused || advancing);
    return commands;
}

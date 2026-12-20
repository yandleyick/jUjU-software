using System;
using System.Diagnostics;

namespace Frame.Together;

// All calculations use the local monotonic clock. Only media seconds and the
// age of a server sample cross the wire, so system clock offsets do not matter.
internal sealed class WatchClock
{
    public static double Now => Stopwatch.GetTimestamp() / (double)Stopwatch.Frequency;
    public sealed record Sample(double Position, double Duration, bool Paused, bool Ready, double At)
    {
        public static Sample Empty => new(0,0,true,false,0);
        public double AtTime(double now) => Math.Clamp(Position + (Paused || !Ready ? 0 : Math.Max(0, now-At)), 0, Duration);
    }
    private double _seekAt = -100, _pauseAt = -100;
    private bool? _lastPause;
    private bool _resync = true;
    private long _seq = -1;
    private bool _jump;
    private double _sampled;
    private double _age;
    public Sample Host { get; private set; } = Sample.Empty;
    public double Drift { get; private set; }
    public string Status { get; private set; } = "Joining";
    public bool Stalled(double now) => _seq < 0 || (now-_sampled)+_age > 7;
    public void Force() { _resync = true; _seekAt = -100; _pauseAt = -100; }
    public void Update(RoomSample remote, double received, double roundTrip)
    {
        if (remote.Seq <= _seq) return; // delayed duplicate responses must never reset the host timeout
        var delay = Math.Clamp(roundTrip * .5, 0, .6);
        var age = Math.Max(0, remote.Age * .001 + delay);
        var next = new Sample(remote.Position, remote.Duration, remote.Paused, true, received - age);
        _jump = _jump || _seq < 0 || Stalled(received) || next.Paused != Host.Paused ||
                Math.Abs(next.AtTime(received)-Host.AtTime(received)) > .55;
        _seq = remote.Seq;
        _sampled = received;
        _age = age;
        Host = next;
    }
    public (double? seek, bool? pause) Correct(Sample local, bool match, bool alternate, double now)
    {
        if (match && !Stalled(now) && !local.Ready && !Host.Paused &&
            (now-_seekAt<1.15 || (_lastPause==false && now-_pauseAt<1.15)))
        {
            Status = "Syncing";
            return (null, null);
        }
        if (!match || Stalled(now) || !local.Ready)
        {
            Status = Stalled(now) ? "Reconnecting" : !match ? "Choose video" : "Buffering";
            _resync = true;
            return (null, Pause(local, true, now));
        }
        var target = Math.Clamp(Host.AtTime(now), 0, local.Duration);
        var atEnd = local.Duration - target < .08;
        var pause = Host.Paused || atEnd;
        Drift = local.Position - target;
        var offset = Math.Abs(Drift);
        // Hysteresis prevents repeated seeks from fighting decoder startup, slow disks
        // and VLC's coarser clock. Small transport jitter never triggers a correction.
        var threshold = pause ? .14 : .38;
        double? seek = null;
        if ((_resync || _jump || now-_seekAt > (pause ? 1.15 : 2.6)) &&
            offset > (_resync || _jump ? .085 : threshold))
        {
            seek = target;
            _seekAt = now;
        }
        _resync = _jump = false;
        Status = atEnd ? "Finished" : offset > threshold ? "Syncing" :
            pause ? "Paused together" : alternate ? "Alternate cut" : "In sync";
        return (seek, Pause(local, pause, now));
    }
    private bool? Pause(Sample local, bool desired, double now)
    {
        if (local.Paused == desired) { _lastPause = null; return null; }
        if (_lastPause == desired && now - _pauseAt < .65) return null;
        _lastPause = desired;
        _pauseAt = now;
        return desired;
    }
}

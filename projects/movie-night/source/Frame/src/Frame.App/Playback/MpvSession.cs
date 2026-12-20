using System.Collections.Concurrent;
using System.IO;
using System.Runtime.InteropServices;
using static Frame.App.Playback.MpvNative;

namespace Frame.App.Playback;

internal sealed record PlayerState
{
    public long Generation { get; init; }
    public bool Ready { get; init; }
    public bool Paused { get; init; } = true;
    public bool Seeking { get; init; }
    public bool Buffering { get; init; }
    public bool CanPlay { get; init; }
    public double Position { get; init; }
    public double Duration { get; init; }
    public string Error { get; init; } = "";
    public string TrackMessage { get; init; } = "";
    public IReadOnlyList<MediaTrack> Audio { get; init; } = [];
    public IReadOnlyList<MediaTrack> Subtitles { get; init; } = [];
    public int? AudioId { get; init; }
    public int? SubId { get; init; }
}

// The native engine and its command order belong to one worker. Window messages can
// continue to arrive on WPF's thread while D3D11 creates or destroys its child window.
internal sealed class MpvSession(nint window, Action<PlayerState, bool> publish)
{
    private readonly BlockingCollection<Action> commands = new();
    private Thread? worker;
    private nint handle;
    private long requestedEntry = -1, playingEntry = -1;
    private string originalLanguage = "";
    private bool englishConfirmed, hasVideo, atEnd, ended, localMedia;
    private volatile bool stopping;
    private PlayerState state = new();
    private PlayerState? published;

    public void Start()
    {
        worker = new Thread(Run) { IsBackground = true, Name = "Frame embedded player" };
        worker.Start();
    }

    public void Close()
    {
        stopping = true;
        commands.CompleteAdding();
        // STA Thread.Join pumps sent Windows messages while mpv releases its child HWND.
        worker?.Join(TimeSpan.FromSeconds(3));
    }

    private void Enqueue(Action action)
    {
        if (!stopping) commands.Add(action);
    }
    public void Load(long generation, string path, string demuxOptions, string? language, double start, double volume, bool local) =>
        Enqueue(() =>
        {
            state = new PlayerState { Generation = generation };
            requestedEntry = -1;
            atEnd = false;
            ended = false;
            englishConfirmed = false;
            hasVideo = false;
            localMedia = local;
            originalLanguage = TrackSelection.Language(language);
            EnsureInitialized();
            Set(handle, "pause", "yes");
            Set(handle, "volume", Number(volume));
            requestedEntry = LoadFile(handle, path, $"start={Number(start)},aid=no,sid=no,{demuxOptions}");
        });

    public void Pause() => Enqueue(() =>
    {
        if (handle != 0) Set(handle, "pause", "yes");
        state = state with { Paused = true };
    });
    public void Play(long generation) => Enqueue(() =>
    {
        if (generation != state.Generation || !state.CanPlay) return;
        if (atEnd) Set(handle, "time-pos", "0");
        Set(handle, "pause", "no");
        state = state with { Paused = false };
    });
    public void Seek(long generation, double value) => Enqueue(() =>
    {
        if (generation != state.Generation || !state.Ready) return;
        var target = Math.Clamp(value, 0, state.Duration > 0 ? state.Duration : double.MaxValue);
        // A room command can queue seek and play together. Don't let Play's replay-at-EOF
        // path replace this seek with a jump back to zero before mpv reports the new clock.
        if (target < state.Duration) atEnd = false;
        Set(handle, "time-pos", Number(target));
    });
    public void Volume(double value) => Enqueue(() => { if (handle != 0) Set(handle, "volume", Number(value)); });
    public void SelectAudio(long generation, int id, bool englishOriginal) => Enqueue(() =>
    {
        if (generation != state.Generation || !state.Ready) return;
        var track = state.Audio.FirstOrDefault(t => t.Id == id);
        if (track is null || (!localMedia && !TrackSelection.IsFeatureAudio(track))) return;
        string lang = TrackSelection.Language(track.Language);
        if (!localMedia && originalLanguage.Length > 0 && lang.Length > 0 && lang != originalLanguage) return;
        if (!localMedia) Set(handle, "pause", "yes");
        Set(handle, "aid", id.ToString());
        englishConfirmed = englishOriginal && lang.Length == 0 && originalLanguage.Length == 0;
        state = state with { AudioId = id, Paused = !localMedia || state.Paused };
        UpdateEligibility();
    });
    public void SelectSubtitle(long generation, int id) => Enqueue(() =>
    {
        if (generation != state.Generation || !state.Ready) return;
        if (id <= 0)
        {
            if (!localMedia) Set(handle, "pause", "yes");
            Set(handle, "sid", "no");
            state = state with { SubId = null, Paused = !localMedia || state.Paused };
        }
        else
        {
            var track = state.Subtitles.FirstOrDefault(t => t.Id == id);
            if (track is null || (!localMedia && (!TrackSelection.IsFullSubtitle(track) ||
                TrackSelection.Language(track.Language) is not ("" or "en")))) return;
            Set(handle, "sid", id.ToString());
            state = state with { SubId = id };
        }
        UpdateEligibility();
    });

    private void EnsureInitialized()
    {
        if (handle != 0) return;
        handle = mpv_create();
        if (handle == 0) throw new InvalidOperationException("The video engine could not start.");
        try
        {
            // The same lavf options also govern matching subtitle sidecars. Restrict
            // format probing to movie containers and the supported text subtitle formats.
            const string formats = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,srt,ass,webvtt";
            foreach (var (name, value) in new (string, string)[] {
                ("wid", window.ToInt64().ToString()), ("vo", "gpu-next"), ("gpu-api", "d3d11"),
                ("gpu-context", "d3d11"), ("hwdec", "auto-safe"), ("tone-mapping", "auto"),
                ("target-colorspace-hint", "auto"), ("config", "no"), ("load-scripts", "no"),
                ("osc", "no"), ("ytdl", "no"), ("load-console", "no"), ("load-commands", "no"),
                ("load-stats-overlay", "no"), ("load-select", "no"), ("load-positioning", "no"),
                ("load-auto-profiles", "no"), ("input-default-bindings", "no"),
                ("input-builtin-bindings", "no"), ("input-vo-keyboard", "no"), ("input-media-keys", "no"),
                ("drag-and-drop", "no"), ("input-builtin-drag-and-drop", "no"), ("terminal", "no"),
                ("osd-level", "0"), ("idle", "yes"), ("keep-open", "yes"), ("pause", "yes"), ("hr-seek", "yes"),
                ("save-position-on-quit","no"), ("resume-playback","no"), ("access-references", "no"),
                ("load-unsafe-playlists", "no"), ("directory-mode", "ignore"), ("autocreate-playlist", "no"),
                ("demuxer-lavf-o", $"protocol_whitelist=file,format_whitelist=%{formats.Length}%{formats}"), ("audio-file-auto", "no"),
                ("cover-art-auto", "no"), ("sub-auto", "exact"), ("sub-auto-exts", "srt,ass,ssa,vtt"),
                ("stop-playback-on-init-failure", "yes")
            }) Option(handle, name, value);
            Check(mpv_initialize(handle));
            Check(mpv_observe_property(handle, 1, "time-pos", DoubleFormat));
            Check(mpv_observe_property(handle, 2, "duration", DoubleFormat));
            Check(mpv_observe_property(handle, 3, "pause", Flag));
            Check(mpv_observe_property(handle, 4, "eof-reached", Flag));
            Check(mpv_observe_property(handle, 5, "seeking", Flag));
            Check(mpv_observe_property(handle, 6, "paused-for-cache", Flag));
        }
        catch
        {
            mpv_terminate_destroy(handle);
            handle = 0;
            throw;
        }
    }

    private void Run()
    {
        try
        {
            while (!stopping)
            {
                try
                {
                    if (commands.TryTake(out var command, 40)) command();
                    while (!stopping && commands.TryTake(out command)) command();
                    if (handle != 0)
                    {
                        while (!stopping)
                        {
                            var ev = Marshal.PtrToStructure<Event>(mpv_wait_event(handle, 0));
                            if (ev.Id == 0) break;
                            OnEvent(ev);
                        }
                    }
                }
                catch (Exception e)
                {
                    if (handle != 0) _ = TryPause();
                    var message = e is DllNotFoundException or BadImageFormatException or EntryPointNotFoundException
                        ? "The player could not start. Reinstall Frame and try again."
                        : $"Playback failed. {e.GetBaseException().Message}";
                    state = state with { Ready = false, CanPlay = false, Paused = true, Error = message };
                }
                if (!stopping && (state != published || ended))
                {
                    published = state;
                    publish(state, ended);
                    ended = false;
                }
            }
        }
        finally
        {
            if (handle != 0)
            {
                _ = TryPause();
                mpv_terminate_destroy(handle);
                handle = 0;
            }
            commands.Dispose();
        }
    }
    private bool TryPause()
    {
        try { Set(handle, "pause", "yes"); return true; } catch { return false; }
    }

    private void OnEvent(Event ev)
    {
        switch (ev.Id)
        {
            case 6: // START_FILE carries the playlist ID generated by our loadfile command.
                playingEntry = Marshal.ReadInt64(ev.Data);
                break;
            case 8 when playingEntry == requestedEntry:
                ReadTracks();
                break;
            case 7:
                var end = Marshal.PtrToStructure<EndEvent>(ev.Data);
                if (end.EntryId != requestedEntry) break;
                if (end.Reason == 4) Check(end.Error < 0 ? end.Error : -13);
                if (end.Reason == 0)
                {
                    state = state with { Ready = false, Paused = true, CanPlay = false };
                    ended = true;
                }
                break;
            case 22 when playingEntry == requestedEntry && state.Ready:
                var property = Marshal.PtrToStructure<PropertyEvent>(ev.Data);
                if (property.Data == 0) break;
                if (property.Format == DoubleFormat)
                {
                    double value = BitConverter.Int64BitsToDouble(Marshal.ReadInt64(property.Data));
                    if (!double.IsFinite(value)) break;
                    if (ev.UserData == 1) state = state with { Position = Math.Max(0, value) };
                    if (ev.UserData == 2) state = state with { Duration = Math.Max(0, value) };
                }
                if (property.Format == Flag)
                {
                    bool value = Marshal.ReadInt32(property.Data) != 0;
                    if (ev.UserData == 3) state = state with { Paused = value };
                    if (ev.UserData == 4)
                    {
                        if (value && !atEnd) ended = true;
                        atEnd = value;
                    }
                    if (ev.UserData == 5) state = state with { Seeking = value };
                    if (ev.UserData == 6) state = state with { Buffering = value };
                }
                break;
        }
    }

    private void ReadTracks()
    {
        Check(mpv_get_property(handle, "track-list", NodeFormat, out var node));
        var audio = new List<MediaTrack>();
        var subtitles = new List<MediaTrack>();
        try
        {
            foreach (var entry in node.Items())
            {
                var type = entry["type"].Text;
                if (type == "video" && !entry["image"].Yes && !entry["albumart"].Yes) hasVideo = true;
                if (type is not ("audio" or "sub")) continue;
                string title = entry["title"].Text;
                if (title.Length == 0 && entry["external"].Yes)
                    title = Path.GetFileNameWithoutExtension(entry["external-filename"].Text);
                (type == "audio" ? audio : subtitles).Add(new((int)entry["id"].Value, entry["lang"].Text,
                    title, entry["original"].Yes, entry["forced"].Yes, entry["commentary"].Yes,
                    entry["visual-impaired"].Yes, entry["default"].Yes));
            }
        }
        finally { mpv_free_node_contents(ref node); }
        var sound = TrackSelection.OriginalAudio(audio, originalLanguage);
        if (localMedia)
            sound ??= audio.OrderByDescending(TrackSelection.IsFeatureAudio).ThenByDescending(track => track.Default).FirstOrDefault();
        var sub = TrackSelection.EnglishSubtitles(subtitles);
        if (sound != null) Set(handle, "aid", sound.Id.ToString());
        if (sub != null) Set(handle, "sid", sub.Id.ToString());
        state = state with { Ready = true, Audio = audio, Subtitles = subtitles, AudioId = sound?.Id, SubId = sub?.Id };
        // Observations with equal values across two files are coalesced by libmpv.
        // Snapshot both clocks on load so equal-duration replacements still have a duration.
        if (mpv_get_property(handle, "duration", DoubleFormat, out var duration) >= 0 &&
            double.IsFinite(BitConverter.Int64BitsToDouble(duration.Value)))
            state = state with { Duration = Math.Max(0, BitConverter.Int64BitsToDouble(duration.Value)) };
        if (mpv_get_property(handle, "time-pos", DoubleFormat, out var pos) >= 0 &&
            double.IsFinite(BitConverter.Int64BitsToDouble(pos.Value)))
            state = state with { Position = Math.Max(0, BitConverter.Int64BitsToDouble(pos.Value)) };
        UpdateEligibility();
    }
    private void UpdateEligibility()
    {
        var audio = state.Audio.FirstOrDefault(t => t.Id == state.AudioId);
        bool english = englishConfirmed || originalLanguage == "en" || (audio != null && TrackSelection.IsEnglish(audio));
        string message = !hasVideo ? "This file has no movie video track."
            : localMedia ? ""
            : audio == null ? "Choose the original audio track to play this film."
            : !english && state.SubId == null ? "This film needs full English subtitles. Choose a full English track."
            : "";
        state = state with { CanPlay = message.Length == 0, TrackMessage = message };
    }
}

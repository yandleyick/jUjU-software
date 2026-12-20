using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Interop;
using System.Windows.Threading;

namespace Frame.App.Playback;

public sealed class MpvVideoHost : HwndHost
{
    private sealed record Request(long Generation, string Path, string Demux, string? Language, double Start, bool LocalMedia);
    private Request? pending;
    private long generation;
    private nint child;
    private MpvSession? session;
    private PlayerState state = new();
    private double volume = 75;

    public event EventHandler? StateChanged;
    public event EventHandler? ErrorOccurred;
    public event EventHandler? PlaybackEnded;
    public string LoadedPath { get; private set; } = "";
    public string ErrorMessage => state.Error;
    public string TrackMessage => state.TrackMessage;
    public bool CanPlay => state.CanPlay;
    public bool IsReady => state.Ready;
    public bool IsPaused => state.Paused;
    public bool IsBuffering => state.Seeking || state.Buffering;
    public double DurationSeconds => state.Duration;
    public double PositionSeconds => state.Position;
    public int? SelectedAudioId => state.AudioId;
    public int? SelectedSubtitleId => state.SubId;
    public IReadOnlyList<MediaTrack> AudioTracks => state.Audio;
    public IReadOnlyList<MediaTrack> SubtitleTracks => state.Subtitles;
    public double Volume { get => volume; set => SetVolume(value); }

    internal static (string FullPath, string Demux) ResolveMovie(string path)
    {
        if (string.IsNullOrWhiteSpace(path) || !Path.IsPathFullyQualified(path) ||
            path.Length < 3 || !char.IsAsciiLetter(path[0]) || path[1] != ':' ||
            (path[2] != '\\' && path[2] != '/') || path.IndexOf(':', 2) >= 0)
            throw new IOException("Choose a movie file on a local drive.");
        string full = Path.GetFullPath(path);
        string demux = Path.GetExtension(full).ToLowerInvariant() switch
        {
            ".mkv" or ".webm" => "demuxer=+mkv",
            ".mp4" or ".m4v" or ".mov" or ".avi" or ".ts" or ".m2ts" => "demuxer=+lavf",
            _ => throw new IOException("Choose an MKV, MP4, M4V, MOV, WebM, AVI, TS or M2TS movie.")
        };
        if (new DriveInfo(Path.GetPathRoot(full)!).DriveType == DriveType.Network)
            throw new IOException("Choose a movie file on a local drive.");
        if (!File.Exists(full)) throw new FileNotFoundException("The local movie file could not be found.");
        return (full, demux);
    }

    public void Load(string path, double startSeconds = 0, string? originalLanguage = null, bool localMedia = false)
    {
        VerifyAccess();
        generation++;
        pending = null;
        LoadedPath = "";
        session?.Pause();
        state = new PlayerState { Generation = generation };
        try
        {
            var (full, demux) = ResolveMovie(path);
            LoadedPath = full;
            pending = new(generation, full, demux, originalLanguage, double.IsFinite(startSeconds) ? Math.Max(0, startSeconds) : 0, localMedia);
        }
        catch (Exception e) when (e is IOException or ArgumentException or UnauthorizedAccessException or NotSupportedException)
        {
            state = state with { Error = e.Message };
            ErrorOccurred?.Invoke(this, EventArgs.Empty);
        }
        StateChanged?.Invoke(this, EventArgs.Empty);
        StartPending();
    }

    public void Play() { VerifyAccess(); session?.Play(generation); }
    public void Pause() { VerifyAccess(); session?.Pause(); }
    public void Toggle() { if (IsPaused) Play(); else Pause(); }
    public void Seek(double seconds) { VerifyAccess(); if (double.IsFinite(seconds)) session?.Seek(generation, seconds); }
    public void SetVolume(double percent)
    {
        VerifyAccess();
        if (!double.IsFinite(percent)) return;
        volume = Math.Clamp(percent, 0, 100);
        session?.Volume(volume);
    }
    public void SelectAudio(int id, bool isEnglishOriginal = false) { VerifyAccess(); session?.SelectAudio(generation, id, isEnglishOriginal); }
    public void SelectSubtitle(int id) { VerifyAccess(); session?.SelectSubtitle(generation, id); }

    private void StartPending()
    {
        if (pending is not { } request || child == 0) return;
        pending = null;
        if (session == null)
        {
            session = new MpvSession(child, (update, ended) =>
            {
                if (Dispatcher.HasShutdownStarted) return;
                Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(() => Apply(update, ended)));
            });
            session.Start();
        }
        session.Load(request.Generation, request.Path, request.Demux, request.Language, request.Start, volume, request.LocalMedia);
    }
    private void Apply(PlayerState update, bool ended)
    {
        if (update.Generation != generation || child == 0) return;
        bool report = update.Error.Length > 0 && state.Error != update.Error;
        state = update;
        if (report) ErrorOccurred?.Invoke(this, EventArgs.Empty);
        StateChanged?.Invoke(this, EventArgs.Empty);
        if (ended && update.Generation == generation) PlaybackEnded?.Invoke(this, EventArgs.Empty);
    }

    protected override HandleRef BuildWindowCore(HandleRef hwndParent)
    {
        // SS_BLACKRECT, WS_CHILD, WS_VISIBLE, WS_CLIPCHILDREN and WS_CLIPSIBLINGS.
        child = CreateWindowEx(0, "STATIC", "", 0x56000004, 0, 0, 1, 1, hwndParent.Handle, 0, 0, 0);
        if (child == 0) throw new Win32Exception(Marshal.GetLastWin32Error());
        StartPending();
        return new HandleRef(this, child);
    }
    protected override void DestroyWindowCore(HandleRef hwnd)
    {
        generation++;
        child = 0;
        pending = null;
        session?.Close();
        session = null;
        state = new();
        DestroyWindow(hwnd.Handle);
    }
    [DllImport("user32", EntryPoint="CreateWindowExW", SetLastError=true, CharSet=CharSet.Unicode)]
    private static extern nint CreateWindowEx(int exStyle, string className, string name, int style,
        int x, int y, int width, int height, nint parent, nint menu, nint instance, nint param);
    [DllImport("user32")] private static extern bool DestroyWindow(nint window);
}

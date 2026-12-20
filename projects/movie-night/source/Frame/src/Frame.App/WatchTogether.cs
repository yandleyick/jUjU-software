using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Threading;
using Frame.App.Playback;
using Frame.Core;
using Frame.Together;

namespace Frame.App;

public partial class MainWindow
{
    private readonly DispatcherTimer _watchTimer = new() { Interval = TimeSpan.FromSeconds(1) };
    private WatchHub? _watch;
    internal WatchHub? Watch => _watch;
    private TogetherWindow? _together;
    private WatchBadge? _badge;
    private int _mediaRevision;
    private bool InRoom => _watch?.Badge.InRoom == true;
    private bool PlayerAvailable => !_exit && IsVisible && WindowState != WindowState.Minimized && _surface == "player";
    private bool CanControlPlayer => PlayerAvailable && Player.IsReady && Player.CanPlay && _watch?.Badge.Guest != true;

    private void EnsureWatchHub()
    {
        if (_watch is not null || _exit) return;
        try
        {
            _watch = new WatchHub(App.DataRoot, _settings.DownloadFolder);
            if (_playing is not null && Player.LoadedPath.Length > 0)
                _watch.SetMedia(Player.LoadedPath, _playing.Movie.Title, _playing.Movie.YouTubeId);
            ShowBadge(_watch.Badge);
        }
        catch (Exception ex)
        {
            App.Log(ex);
            ShowStatus("Frame could not open your Watch together profile. Check that the profile folder is writable.");
        }
    }

    private void WatchTick()
    {
        if (_exit || _watch is null) return;
        try
        {
            if (_playing is null)
            {
                ShowBadge(_watch.Badge);
                return;
            }
            // The dispatcher owns both the current file and the sample, so a correction can
            // never complete asynchronously against a replacement video.
            var ready = PlayerAvailable && Player.IsReady && Player.CanPlay && !Player.IsBuffering && !_seeking;
            var result = _watch.Tick(Player.PositionSeconds, Player.DurationSeconds, Player.IsPaused || _playbackEnded, ready);
            ShowBadge(result.Badge);
            if (ready && result.Seek is { } position && double.IsFinite(position)) Player.Seek(position);
            if (result.Pause == true || (!PlayerAvailable && !Player.IsPaused && result.Badge.InRoom))
            {
                _autoPlayPending = false;
                Player.Pause();
            }
            else if (ready && result.Pause == false)
            {
                _autoPlayPending = false;
                Player.Play();
            }
        }
        catch (Exception ex)
        {
            if (_badge?.InRoom == true) Player.Pause();
            App.Log(ex);
            ShowStatus("Playback sync was interrupted. Open Watch together to reconnect.");
        }
    }

    private void ShowBadge(WatchBadge badge)
    {
        if (_badge == badge) return;
        if (_badge?.Guest == true && !badge.Guest)
        {
            // A queued Play can still be draining on the native thread when a guest is removed.
            _autoPlayPending = false;
            Player.Pause();
        }
        _badge = badge;
        InviteCount.Text = badge.Count > 99 ? "99+" : badge.Count.ToString();
        InviteBadge.Visibility = badge.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
        _tray.Text = badge.Count > 0 ? $"Frame · {badge.Count} requests and invitations" : "Frame";
        AutomationProperties.SetName(FriendsTab, badge.Count > 0
            ? $"Friends, {badge.Count} incoming requests and invitations" : "Friends and invitations");
        PlayerRoomStatus.Text = badge.InRoom && !string.IsNullOrWhiteSpace(badge.Status) ? badge.Status : "Watch together";
        PlayerRoomIcon.Stroke = (System.Windows.Media.Brush)FindResource(badge.InRoom ? "RoomActive" : "Accent");
        PlayerTogetherButton.ToolTip = badge.InRoom ? $"Watch together · {badge.Status}" : "Watch together (Ctrl+T)";
        AutomationProperties.SetName(PlayerTogetherButton, badge.InRoom ? $"Watch together, {badge.Status}" : "Watch together");
        LeaveRoomButton.Visibility = badge.InRoom ? Visibility.Visible : Visibility.Collapsed;
        ResyncButton.Visibility = badge.Guest ? Visibility.Visible : Visibility.Collapsed;
        if (badge.Guest) _autoPlayPending = _seeking = false;
        UpdateTransport();
        UpdatePlayerLink();
    }

    private void UpdateTransport()
    {
        bool guest = _badge?.Guest == true;
        PlayPauseButton.IsEnabled = !guest && Player.IsReady && Player.CanPlay;
        SeekSlider.IsEnabled = PlayPauseButton.IsEnabled && Player.DurationSeconds > 0;
        PlayPauseButton.ToolTip = guest ? "The host controls playback" : "Play or pause (Space)";
        SeekSlider.ToolTip = guest ? "The host controls playback" : "Seek";
    }

    private void UpdatePlayerLink()
    {
        var room = _badge?.InRoom == true;
        ReturnToPlayer.Visibility = _surface != "player" && (_playing is not null || room) ? Visibility.Visible : Visibility.Collapsed;
        ReturnToPlayer.Content = room ? "Room" : "Player";
        ReturnToPlayer.ToolTip = room ? _badge?.Status : _playing?.Movie.Title;
    }

    private void ReturnToPlayer_Click(object sender, RoutedEventArgs e)
    {
        if (_playing is not null) SetSurface("player");
        else OpenTogether("room");
    }

    private void Friends_Click(object sender, RoutedEventArgs e) => OpenTogether("friends");
    private void Together_Click(object sender, RoutedEventArgs e) => OpenTogether("room");
    private void YouTube_Click(object sender, RoutedEventArgs e) => OpenTogether("youtube");
    private async void Resync_Click(object sender, RoutedEventArgs e) => await RoomCommandAsync("resync");
    private async void LeaveRoom_Click(object sender, RoutedEventArgs e) => await RoomCommandAsync("leave");

    private async Task RoomCommandAsync(string action)
    {
        if (_exit || _watch is null) return;
        try
        {
            await _watch.HandleAsync(action, default);
            WatchTick();
        }
        catch (Exception ex)
        {
            if (_exit) return;
            App.Log(ex);
            ShowStatus("Open Watch together to check the room connection.");
        }
    }

    private void OpenTogether(string section)
    {
        EnsureWatchHub();
        if (_watch is null || _exit) return;
        _together ??= new TogetherWindow(this, PanelActionAsync);
        _together.ShowSection(section);
    }

    private async Task<object> PanelActionAsync(string action, JsonElement args)
    {
        if (_exit || _watch is null || _together is null) throw new OperationCanceledException();
        switch (action)
        {
            case "close":
                _together.Hide();
                break;
            case "copy":
                Clipboard.SetText(InvitationText(args));
                break;
            case "saveInvite":
                var text = InvitationText(args);
                var save = new Microsoft.Win32.SaveFileDialog
                {
                    Title = "Save an invitation",
                    FileName = "Movie night invitation.txt",
                    Filter = "Text file (*.txt)|*.txt",
                    DefaultExt = ".txt",
                    OverwritePrompt = true
                };
                if (save.ShowDialog(_together) != true) throw new OperationCanceledException();
                if (!Path.GetExtension(save.FileName).Equals(".txt", StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException("Choose a .txt file for the invitation.");
                await File.WriteAllTextAsync(save.FileName, text, new UTF8Encoding(false), _lifetime.Token);
                break;
            case "openFile":
                _together.Hide();
                OpenFile_Click(this, new RoutedEventArgs());
                break;
            case "library":
                _together.Hide();
                Library_Click(this, new RoutedEventArgs());
                break;
            default:
                var revision = _mediaRevision;
                var result = await _watch.HandleAsync(action, args);
                if (_exit) throw new OperationCanceledException();
                if (action != "state") WatchTick();
                switch (result)
                {
                    case ImportedVideo video:
                        // A completed background import must not interrupt another movie chosen in the meantime.
                        var autoOpen = _together.IsVisible && IsVisible && _mediaRevision == revision;
                        AcceptImport(video, autoOpen);
                        if (autoOpen) _together.Hide();
                        break;
                    case OpenExternal external:
                        if (!IsDiscordLink(external.Url)) throw new InvalidOperationException("That Discord address is unavailable.");
                        Process.Start(new ProcessStartInfo(new Uri(external.Url).AbsoluteUri) { UseShellExecute = true });
                        break;
                    default:
                        return result;
                }
                break;
        }
        // Native results contain private file paths or single-use authorization URLs. Never echo them into web content.
        return new { };
    }

    private static string InvitationText(JsonElement args)
    {
        if (args.ValueKind == JsonValueKind.Object && args.TryGetProperty("text", out var prop) &&
            prop.ValueKind == JsonValueKind.String && prop.GetString() is { Length: > 0 and <= 131072 } text)
            return text;
        throw new ArgumentException("The invitation is missing or too long.");
    }

    internal static bool IsDiscordLink(string url) => Uri.TryCreate(url, UriKind.Absolute, out var uri) &&
        uri.Scheme == Uri.UriSchemeHttps && uri.IsDefaultPort && uri.UserInfo.Length == 0 &&
        uri.Host.Equals("discord.com", StringComparison.OrdinalIgnoreCase) && !url.Any(char.IsControl);

    internal void AcceptImport(ImportedVideo video, bool open)
    {
        var movie = new Movie { Id = "yt:" + video.Id, Title = video.Title.Trim() };
        if (!movie.IsYouTube) throw new InvalidOperationException("The imported video ID is invalid.");
        var file = MpvVideoHost.ResolveMovie(video.FilePath).FullPath;
        var items = _store.LoadLibrary();
        var item = items.FirstOrDefault(x => x.Movie.YouTubeId == video.Id)
            ?? items.FirstOrDefault(x => string.Equals(x.MediaPath, file, StringComparison.OrdinalIgnoreCase))
            ?? new LibraryItem();
        if (_playing?.Id == item.Id)
        {
            item = _playing;
            if (item.Movie.YouTubeId != video.Id && string.Equals(Player.LoadedPath, file, StringComparison.OrdinalIgnoreCase))
            {
                _watch?.SetMedia(file, movie.Title, movie.YouTubeId);
                PlaybackTitle.Text = movie.Title;
            }
        }
        item.Movie = movie;
        item.MediaPath = file;
        _store.SaveLibraryItem(item);
        RefreshLibrary();
        if (open) PlayItem(item);
        else ShowStatus($"{movie.Title} is ready in My library.");
    }
}

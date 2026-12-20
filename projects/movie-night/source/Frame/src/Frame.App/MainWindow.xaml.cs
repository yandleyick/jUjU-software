using System.Collections.ObjectModel;
using System.ComponentModel;
using System.IO;
using System.Runtime.CompilerServices;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Frame.App.Playback;
using Frame.App.Services;
using Frame.Core;
using Microsoft.Web.WebView2.Core;
using Forms = System.Windows.Forms;

namespace Frame.App;

public partial class MainWindow : Window
{
    private readonly AppStore _store;
    private readonly AppSettings _settings;
    private readonly IDownloadEngine _engine;
    private DownloadCoordinator? _coordinator;
    private readonly ObservableCollection<JobCard> _jobCards = [];
    private readonly DispatcherTimer _pollTimer = new() { Interval = TimeSpan.FromSeconds(1) };
    private readonly Forms.NotifyIcon _tray;
    private readonly CancellationTokenSource _lifetime = new();
    private CancellationTokenSource? _searchCancellation;
    private Movie? _movie;
    private Movie? _pendingMovie;
    private LibraryItem? _playing;
    private bool _ready, _exit, _sourceVisible, _updatingTracks, _seeking, _autoPlayPending, _fullScreen;
    private bool _playbackEnded;
    private WindowState _beforeFullScreen;
    private (IReadOnlyList<MediaTrack> Audio, IReadOnlyList<MediaTrack> Subtitles, int? AudioId, int? SubtitleId)? _tracks;
    private bool _started;
    private int _ticks;
    public MainWindow() : this(true) { }
    internal MainWindow(bool trayVisible)
    {
        InitializeComponent();
        Width = Math.Min(Width, SystemParameters.WorkArea.Width);
        Height = Math.Min(Height, SystemParameters.WorkArea.Height);
        SizeChanged += (_, _) =>
        {
            var compact = ActualWidth < 1000;
            BrandName.Visibility = compact ? Visibility.Collapsed : Visibility.Visible;
            BrandColumn.Width = new GridLength(compact ? 48 : 130);
            AccountButton.Visibility = ActualWidth < 930 ? Visibility.Collapsed : Visibility.Visible;
        };
        _store = new AppStore(Path.Combine(App.DataRoot, "frame.db"));
        _settings = _store.LoadSettings();
        var qbitPath = Path.Combine(AppContext.BaseDirectory, "native", "qbittorrent", "qbittorrent.exe");
        _engine = new QBitDownloadEngine(qbitPath, Path.Combine(App.DataRoot, "engine"));
        FolderBox.Text = _settings.DownloadFolder; AutoPlayBox.IsChecked = _settings.AutoPlay; VolumeSlider.Value = _settings.Volume;
        DownloadsList.ItemsSource = _jobCards;
        Player.StateChanged += Player_StateChanged; Player.ErrorOccurred += (_, _) =>
        {
            ShowStatus(Player.ErrorMessage);
            _autoPlayPending = false;
            _watch?.SetMedia(null);
        };
        Player.PlaybackEnded += (_, _) => { SavePlayback(); _autoPlayPending = false; _playbackEnded = true; };
        var appIcon = File.Exists(Path.Combine(AppContext.BaseDirectory, "Frame.exe")) ? System.Drawing.Icon.ExtractAssociatedIcon(Path.Combine(AppContext.BaseDirectory, "Frame.exe")) : null;
        _tray = new Forms.NotifyIcon { Icon = appIcon ?? System.Drawing.SystemIcons.Application, Text = "Frame", Visible = trayVisible };
        var menu = new Forms.ContextMenuStrip(); menu.Items.Add("Open Frame", null, (_, _) => Dispatcher.Invoke(ShowFromTray)); menu.Items.Add("Quit", null, async (_, _) => await Dispatcher.InvokeAsync(QuitAsync).Task.Unwrap()); _tray.ContextMenuStrip = menu;
        _tray.DoubleClick += (_, _) => Dispatcher.Invoke(ShowFromTray);
        _pollTimer.Tick += async (_, _) => await PollAsync();
        _watchTimer.Tick += (_, _) => WatchTick();
        IsVisibleChanged += (_, _) => { if (IsVisible) _ = LoadNextPageAsync(); };
        StateChanged += (_, _) => { if (WindowState != WindowState.Minimized) _ = LoadNextPageAsync(); };
        RefreshLibrary();
    }
    private async void Window_Loaded(object sender, RoutedEventArgs e)
    {
        if (_started) return;
        _started = true;
        // Opening a file or the room panel must never wait for the catalog or its login page.
        EnsureWatchHub();
        _watchTimer.Start();
        _pollTimer.Start();
        var openIndex = Array.IndexOf(App.Arguments, "--open-file");
        if (openIndex >= 0 && openIndex + 1 < App.Arguments.Length)
        {
            var languageIndex = Array.IndexOf(App.Arguments, "--language");
            var language = languageIndex >= 0 && languageIndex + 1 < App.Arguments.Length ? App.Arguments[languageIndex + 1] : "";
            OpenLocal(App.Arguments[openIndex + 1], language);
        }
        if (App.Arguments.Contains("--no-catalog"))
        {
            _emptyShelf = true;
            _emptyMessage = "Movie catalog disabled for this session.";
            ShowDiscoverySurface();
            return;
        }
        try
        {
            var googleEnv = await CoreWebView2Environment.CreateAsync(null, Path.Combine(App.DataRoot, "browser", "discovery"));
            if (_exit) return;
            await GoogleView.EnsureCoreWebView2Async(googleEnv);
            if (_exit) return;
            BrowserPolicy.Harden(GoogleView.CoreWebView2, BrowserPolicy.IsDiscovery);
            ConfigureDiscovery();
            _coordinator = new DownloadCoordinator(_engine, new RuTrackerProvider(new SourceBrowser(SourceView)), _store);
            _coordinator.Changed += (_, _) => Dispatcher.Invoke(RefreshJobs);
            _coordinator.MovieReady += item => Dispatcher.Invoke(() => OnMovieReady(item));
            _ready = true; RefreshJobs();
            NavigateShelf(HomeQuery, show: false);
            _ = PrepareAccountBrowserAsync();
            var inspectIndex = Array.IndexOf(App.Arguments, "--inspect-url");
            if (inspectIndex >= 0 && inspectIndex + 1 < App.Arguments.Length && Uri.TryCreate(App.Arguments[inspectIndex + 1], UriKind.Absolute, out var inspectUri) && BrowserPolicy.IsDiscovery(inspectUri)) NavigateShelf(System.Web.HttpUtility.ParseQueryString(inspectUri.Query)["q"] ?? inspectUri.AbsolutePath, inspectUri);
        }
        catch (Exception ex) { App.Log(ex); _emptyShelf = true; _emptyMessage = "Movie discovery could not start."; ShowDiscoverySurface(); ShowStatus("Reopen Frame after installing the Microsoft Edge WebView2 Runtime."); }
    }
    public void ShowStatus(string text) { if (!Dispatcher.CheckAccess()) { Dispatcher.Invoke(() => ShowStatus(text)); return; } StatusText.Text = text; StatusText.Visibility = string.IsNullOrWhiteSpace(text) ? Visibility.Collapsed : Visibility.Visible; }
    private void SetMovie(Movie? movie)
    {
        if (_movie is null && movie is null) return;
        if (_movie is not null && movie is not null && _movie.Identity == movie.Identity && _movie.Title == movie.Title && _movie.PosterUrl == movie.PosterUrl && _movie.OriginalLanguage == movie.OriginalLanguage && _movie.Overview == movie.Overview && _movie.AlternativeTitles.SequenceEqual(movie.AlternativeTitles)) return;
        _movie = movie;
        MovieTitle.Text = movie?.Title ?? "Choose a movie";
        MovieMeta.Text = movie is null ? "Enter the movie title and release year." : movie.Year + (movie.OriginalLanguage.Length > 0 ? "  ·  " + movie.OriginalLanguage : "");
        MovieSummary.Text = movie?.Overview ?? "";
        EditTitle.Text = movie?.Title ?? ""; EditYear.Text = movie?.Year.ToString() ?? ""; EditLanguage.Text = movie?.OriginalLanguage ?? "";
        MovieArtwork.Source = _editingTitle && movie is not null ? MovieCarousel.CreatePoster(movie.PosterUrl) : null;
        ImdbButton.Visibility = movie?.ImdbId is { Length: > 0 } ? Visibility.Visible : Visibility.Collapsed;
        UpdatePrimaryAction();
    }
    private void UpdatePrimaryAction()
    {
        var enabled = _movie is not null && _searchCancellation is null && _ready;
        var label = "Download";
        if (_searchCancellation is not null) label = "Finding…";
        else if (_movie is not null)
        {
            var existing = _store.LoadLibrary().FirstOrDefault(x => x.Movie.Identity == _movie.Identity);
            var job = _coordinator?.Jobs.FirstOrDefault(x => x.Movie.Identity == _movie.Identity && x.Status is not (DownloadStatus.Cancelled or DownloadStatus.Error));
            if (existing is not null) label = existing.PositionSeconds > 0 ? "Resume movie" : "Play movie";
            else if (job is not null) label = job.Status == DownloadStatus.Done ? "Play movie" : "View download";
        }
        DownloadButton.Content = label;
        DownloadButton.IsEnabled = enabled;
        Carousel.SetPrimaryAction(label, enabled);
        UpdateAccountButtons();
    }
    private void ApplyMovie_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrWhiteSpace(EditTitle.Text) || !int.TryParse(EditYear.Text, out var year) || year < 1888 || year > DateTime.Now.Year + 3) { ShowStatus("Enter the movie title and release year."); return; }
        var movie = new Movie { Title = EditTitle.Text.Trim(), Year = year, OriginalLanguage = EditLanguage.Text.Trim() };
        _query = movie.Title;
        StartSingleShelf(_ => Task.FromResult<IReadOnlyList<GoogleMovieCard>>([new GoogleMovieCard(movie, "", "", "")]));
        _ = LoadNextPageAsync();
    }
    private async void Download_Click(object sender, RoutedEventArgs e) => await DownloadSelectedAsync();
    private async Task DownloadSelectedAsync()
    {
        if (_movie is null || _coordinator is null || _searchCancellation is not null) return;
        var library = _store.LoadLibrary().FirstOrDefault(x => x.Movie.Identity == _movie.Identity);
        if (library is not null) { PlayItem(library); return; }
        var existing = _coordinator.Jobs.FirstOrDefault(x => x.Movie.Identity == _movie.Identity && x.Status is not (DownloadStatus.Cancelled or DownloadStatus.Error));
        if (existing is not null) { ShowDownloads(); return; }
        if (!_accountReady)
        {
            _pendingMovie = _movie;
            ShowStatus("Connecting to RuTracker…");
            OpenAccountWhenReady();
            return;
        }
        if (_accountName.Length == 0)
        {
            _pendingMovie = _movie;
            OpenAccount();
            ShowStatus("Sign in to continue your download.");
            return;
        }
        var movie = _movie; _pendingMovie = movie;
        _searchCancellation = CancellationTokenSource.CreateLinkedTokenSource(_lifetime.Token);
        UpdatePrimaryAction(); CancelSearchButton.Visibility = Visibility.Visible; ShowDownloads();
        try { await _coordinator.BeginAsync(movie, _settings.DownloadFolder, _searchCancellation.Token); _pendingMovie = null; ShowStatus("Your movie is downloading."); }
        catch (SourceSignInException) { ShowSource(); ShowStatus("Sign in to continue your download."); }
        catch (OperationCanceledException) { _pendingMovie = null; ShowStatus("Search cancelled."); }
        catch (Exception ex) { _pendingMovie = null; App.Log(ex); ShowStatus(ex is SourceUnavailableException or IOException or InvalidOperationException ? ex.Message : "Could not start the download. Try again."); }
        finally { _searchCancellation.Dispose(); _searchCancellation = null; CancelSearchButton.Visibility = Visibility.Collapsed; UpdatePrimaryAction(); RefreshJobs(); _ = LoadNextPageAsync(); }
    }
    private void CancelSearch_Click(object sender, RoutedEventArgs e) => _searchCancellation?.Cancel();
    private async Task PollAsync()
    {
        if (_exit) return;
        try { if (_coordinator is not null) await _coordinator.PollAsync(_lifetime.Token); if (++_ticks % 10 == 0) SavePlayback(); }
        catch (OperationCanceledException) { }
        catch (Exception ex) { App.Log(ex); ShowStatus("Downloads are reconnecting…"); }
    }
    private void RefreshJobs()
    {
        if (_coordinator is null) return;
        foreach (var job in _coordinator.Jobs.Where(x => x.Status != DownloadStatus.Cancelled))
        {
            var card = _jobCards.FirstOrDefault(x => x.Job.Id == job.Id); if (card is null) { card = new JobCard(job); _jobCards.Add(card); } card.Refresh();
        }
        foreach (var card in _jobCards.Where(x => x.Job.Status == DownloadStatus.Cancelled).ToArray()) _jobCards.Remove(card);
        var active = _jobCards.Count(x => x.Job.Status is DownloadStatus.Downloading or DownloadStatus.Queued or DownloadStatus.Finding or DownloadStatus.Finishing);
        DownloadsLabel.Text = active == 0 ? "DOWNLOADS" : $"DOWNLOADS  ·  {active} ACTIVE";
        UpdatePrimaryAction();
    }
    private async void JobAction_Click(object sender, RoutedEventArgs e)
    {
        if ((sender as Button)?.Tag is not JobCard card || _coordinator is null) return;
        try
        {
            if (card.Job.Status == DownloadStatus.Done) { var item = _store.LoadLibrary().FirstOrDefault(x => x.Movie.Identity == card.Job.Movie.Identity); if (item is not null) PlayItem(item); }
            else if (card.Job.Status == DownloadStatus.Error && card.Job.TorrentHash.Length == 0) { SetMovie(card.Job.Movie); await DownloadSelectedAsync(); }
            else await _coordinator.TogglePauseAsync(card.Job);
        }
        catch (Exception ex) { App.Log(ex); ShowStatus("That download could not be updated. Try again."); }
    }
    private async void JobCancel_Click(object sender, RoutedEventArgs e)
    {
        if ((sender as Button)?.Tag is not JobCard card || _coordinator is null) return;
        try { await _coordinator.CancelAsync(card.Job); ShowStatus("Download removed. Existing files were kept."); RefreshJobs(); }
        catch (Exception ex) { App.Log(ex); ShowStatus(ex is InvalidOperationException ? ex.Message : "Could not remove that download."); }
    }
    private void OnMovieReady(LibraryItem item)
    {
        RefreshLibrary(); ShowStatus(item.Movie.Title + " is ready.");
        if (_settings.AutoPlay && !InRoom && IsVisible && WindowState != WindowState.Minimized && (_playing is null || _playbackEnded)) PlayItem(item);
        else _tray.ShowBalloonTip(4000, "Ready to watch", item.Movie.Title, Forms.ToolTipIcon.Info);
    }
    private void RefreshLibrary() { var items = _store.LoadLibrary().OrderByDescending(x => x.AddedAt).ToArray(); LibraryList.ItemsSource = items; EmptyLibrary.Visibility = items.Length == 0 ? Visibility.Visible : Visibility.Collapsed; }
    private void LibraryItem_Click(object sender, RoutedEventArgs e) { if ((sender as Button)?.Tag is LibraryItem item) PlayItem(item); }
    private void PlayItem(LibraryItem item)
    {
        if (!TryResolveMovie(item.MediaPath, out var path)) return;
        SavePlayback();
        if (_playing?.Id == item.Id && Player.IsReady && string.Equals(path, Player.LoadedPath, StringComparison.OrdinalIgnoreCase))
        {
            SetSurface("player");
            PlaybackTitle.Text = item.Movie.Title;
            if (!InRoom && Player.CanPlay && Player.IsPaused) Player.Play();
            return;
        }
        if (_watch?.Badge is { InRoom: true, Guest: false })
        {
            ShowStatus("Leave the room before opening another movie.");
            OpenTogether("room");
            return;
        }
        _playing = item;
        _mediaRevision++;
        _watchTimer.Interval = TimeSpan.FromMilliseconds(250);
        _autoPlayPending = !InRoom;
        _playbackEnded = _seeking = false;
        _tracks = null;
        ShowStatus("");
        SetSurface("player");
        PlaybackTitle.Text = item.Movie.Title;
        Player.SetVolume(_settings.Volume);
        Player.Load(path, InRoom || item.PositionSeconds >= item.DurationSeconds - 10 ? 0 : item.PositionSeconds,
            item.Movie.OriginalLanguage, localMedia: item.Movie.Year == 0);
        _watch?.SetMedia(Player.LoadedPath.Length > 0 ? Player.LoadedPath : null, item.Movie.Title, item.Movie.YouTubeId);
        WatchTick();
    }
    private void Player_StateChanged(object? sender, EventArgs e)
    {
        if (Player.IsReady && (!Player.IsPaused || Player.PositionSeconds < Player.DurationSeconds - 1)) _playbackEnded = false;
        if (_autoPlayPending && Player.IsReady)
        {
            _autoPlayPending = false;
            if (Player.CanPlay && !InRoom && PlayerAvailable) Player.Play();
        }
        PlayPauseButton.Content = Player.IsPaused ? "▶" : "Ⅱ";
        if (!_seeking)
        {
            _refreshingSeek = true;
            try { SeekSlider.Maximum = Math.Max(1, Player.DurationSeconds); SeekSlider.Value = Player.PositionSeconds; }
            finally { _refreshingSeek = false; }
            TimeLabel.Text = Time(Player.PositionSeconds);
        }
        DurationLabel.Text = Time(Player.DurationSeconds);
        TrackNotice.Text = Player.ErrorMessage.Length > 0 ? Player.ErrorMessage : Player.TrackMessage;
        TrackNotice.Visibility = string.IsNullOrWhiteSpace(TrackNotice.Text) ? Visibility.Collapsed : Visibility.Visible;
        ConfirmEnglishButton.Visibility = Player.IsReady && !Player.CanPlay && _playing?.Movie.Year > 0 && string.IsNullOrWhiteSpace(_playing.Movie.OriginalLanguage) ? Visibility.Visible : Visibility.Collapsed;
        UpdateTransport();
        var tracks = (Player.AudioTracks, Player.SubtitleTracks, Player.SelectedAudioId, Player.SelectedSubtitleId);
        if (_tracks != tracks)
        {
            _updatingTracks = true;
            var subtitles = Player.SubtitleTracks.Prepend(OffSubtitle).ToArray();
            AudioBox.ItemsSource = Player.AudioTracks.Count == 0 ? [NoAudio] : Player.AudioTracks;
            AudioBox.SelectedItem = Player.AudioTracks.Count == 0 ? NoAudio : Player.AudioTracks.FirstOrDefault(x => x.Id == Player.SelectedAudioId);
            AudioBox.IsEnabled = Player.AudioTracks.Count > 0;
            SubtitleBox.ItemsSource = subtitles;
            SubtitleBox.SelectedItem = subtitles.FirstOrDefault(x => x.Id == Player.SelectedSubtitleId) ?? OffSubtitle;
            SubtitleBox.IsEnabled = Player.SubtitleTracks.Count > 0;
            _updatingTracks = false;
            _tracks = tracks;
        }
    }
    private static string Time(double seconds)
    {
        long total = (long)Math.Clamp(double.IsFinite(seconds) ? seconds : 0, 0, int.MaxValue);
        return total >= 3600 ? $"{total / 3600}:{total / 60 % 60:00}:{total % 60:00}" : $"{total / 60}:{total % 60:00}";
    }
    private void SavePlayback()
    {
        if (_playing is null || !Player.IsReady) return;
        if (_badge?.Guest == true && Player.IsPaused && Player.PositionSeconds <= .1 && _playing.PositionSeconds > 0) return;
        _playing.PositionSeconds = Player.PositionSeconds; _playing.DurationSeconds = Player.DurationSeconds; _store.SaveLibraryItem(_playing);
    }
    private static readonly MediaTrack OffSubtitle = new(0, "", "Off", false, false, false, false, false);
    private static readonly MediaTrack NoAudio = new(0, "", "No audio", false, false, false, false, false);
    private bool _refreshingSeek;
    private void PlayPause_Click(object sender, RoutedEventArgs e) { if (CanControlPlayer) Player.Toggle(); }
    private void Seek_Start(object sender, MouseButtonEventArgs e) => _seeking = CanControlPlayer;
    private void Seek_End(object sender, MouseButtonEventArgs e) => CommitSeek();
    private void Seek_CaptureLost(object sender, MouseEventArgs e) => CommitSeek();
    private void CommitSeek()
    {
        if (!_seeking) return;
        _seeking = false;
        if (CanControlPlayer) Player.Seek(SeekSlider.Value);
    }
    private void Seek_Changed(object sender, RoutedPropertyChangedEventArgs<double> e)
    {
        if (_refreshingSeek) return;
        if (_seeking) TimeLabel.Text = Time(e.NewValue);
        else if (SeekSlider?.IsKeyboardFocusWithin == true && CanControlPlayer) Player.Seek(e.NewValue);
    }
    private void Volume_Changed(object sender, RoutedPropertyChangedEventArgs<double> e) { if (_settings is null || Player is null) return; Player.SetVolume(e.NewValue); _settings.Volume = e.NewValue; }
    private void Audio_Changed(object sender, SelectionChangedEventArgs e) { if (!_updatingTracks && AudioBox.SelectedItem is MediaTrack track) Player.SelectAudio(track.Id); }
    private void Subtitle_Changed(object sender, SelectionChangedEventArgs e) { if (!_updatingTracks && SubtitleBox.SelectedItem is MediaTrack track) Player.SelectSubtitle(track.Id); }
    private void ConfirmEnglish_Click(object sender, RoutedEventArgs e) { if (AudioBox.SelectedItem is MediaTrack track) Player.SelectAudio(track.Id, true); }
    private void SetSurface(string surface)
    {
        _surface = surface;
        if (surface is "library" or "player" or "settings" && _openWhenReady) { _openWhenReady = false; _pendingMovie = null; }
        if (surface != "source" && _sourceVisible) { _awaitingSignIn = false; _pendingMovie = null; }
        if (surface != "player" && PlayerPane.Visibility == Visibility.Visible)
        {
            if (_fullScreen) Fullscreen_Click(this, new RoutedEventArgs());
            Player.Pause(); SavePlayback(); _autoPlayPending = _seeking = false;
        }
        BrowserBorder.Visibility = surface is "discover" or "source" ? Visibility.Visible : Visibility.Collapsed;
        LibraryPane.Visibility = surface == "library" ? Visibility.Visible : Visibility.Collapsed;
        SettingsPane.Visibility = surface == "settings" ? Visibility.Visible : Visibility.Collapsed;
        PlayerPane.Visibility = surface == "player" ? Visibility.Visible : Visibility.Collapsed;
        if (surface == "player" && IsActive) PlayerPane.Focus();
        _sourceVisible = surface == "source";
        ShowDiscoverySurface();
        if (surface == "discover") _ = LoadNextPageAsync();
        DiscoverTab.Foreground = new SolidColorBrush(surface == "discover" ? Color.FromRgb(234, 193, 122) : Color.FromRgb(155, 162, 175));
        LibraryTab.Foreground = new SolidColorBrush(surface == "library" ? Color.FromRgb(234, 193, 122) : Color.FromRgb(155, 162, 175));
        UpdatePlayerLink();
    }
    private void Discover_Click(object sender, RoutedEventArgs e) => SetSurface("discover");
    private void Library_Click(object sender, RoutedEventArgs e) { SetSurface("library"); RefreshLibrary(); }
    private void Settings_Click(object sender, RoutedEventArgs e) => SetSurface("settings");
    private void Imdb_Click(object sender, RoutedEventArgs e) { if (_movie?.ImdbId is { Length: > 0 } id) { SetSurface("discover"); NavigateShelf(_movie.Title, new Uri("https://www.imdb.com/title/" + Uri.EscapeDataString(id) + "/")); } }
    private void Search_Click(object sender, RoutedEventArgs e) => Search();
    private void Search_KeyDown(object sender, KeyEventArgs e) { if (e.Key == Key.Enter) { Search(); e.Handled = true; } }
    private void Search() { if (!string.IsNullOrWhiteSpace(SearchBox.Text)) NavigateShelf(SearchBox.Text); }
    private void Reload_Click(object sender, RoutedEventArgs e) => RetryPage_Click(sender, e);
    private bool ChooseFolder()
    {
        var dialog = new Microsoft.Win32.OpenFolderDialog
        {
            Title = "Where should your movies live?",
            InitialDirectory = Directory.Exists(_settings.DownloadFolder) ? _settings.DownloadFolder : Environment.GetFolderPath(Environment.SpecialFolder.MyVideos)
        };
        if (dialog.ShowDialog(this) != true) return false;
        _watch?.SetMoviesDirectory(dialog.FolderName);
        _settings.DownloadFolder = dialog.FolderName;
        _settings.FolderConfirmed = true;
        _store.SaveSettings(_settings);
        FolderBox.Text = _settings.DownloadFolder;
        return true;
    }
    private void ChooseFolder_Click(object sender, RoutedEventArgs e) => ChooseFolder();
    private void AutoPlay_Changed(object sender, RoutedEventArgs e) { if (_settings is null) return; _settings.AutoPlay = AutoPlayBox.IsChecked == true; _store.SaveSettings(_settings); }
    private void About_Click(object sender, RoutedEventArgs e) => AboutPanel.Visibility = AboutPanel.Visibility == Visibility.Visible ? Visibility.Collapsed : Visibility.Visible;
    private void Notices_Click(object sender, RoutedEventArgs e) { var path = Path.Combine(AppContext.BaseDirectory, "THIRD-PARTY-NOTICES.txt"); if (File.Exists(path)) System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(path) { UseShellExecute = true }); else ShowStatus("Notices are included in the source bundle."); }
    private void OpenFile_Click(object sender, RoutedEventArgs e)
    {
        var dialog = new Microsoft.Win32.OpenFileDialog { Title = "Choose a movie", Filter = "Movies|*.mkv;*.mp4;*.m4v;*.webm;*.mov;*.avi;*.ts;*.m2ts" };
        if (dialog.ShowDialog(this) == true) OpenLocal(dialog.FileName);
    }
    private bool TryResolveMovie(string path, out string file)
    {
        try { file = MpvVideoHost.ResolveMovie(path).FullPath; return true; }
        catch (Exception ex) when (ex is IOException or ArgumentException or UnauthorizedAccessException or NotSupportedException)
        {
            file = "";
            ShowStatus(ex is IOException ? ex.Message : "Choose a movie on a local drive.");
            return false;
        }
    }
    internal void OpenLocal(string path, string language = "")
    {
        if (!TryResolveMovie(path, out var file)) return;
        var item = _store.LoadLibrary().FirstOrDefault(x => string.Equals(x.MediaPath, file, StringComparison.OrdinalIgnoreCase))
            ?? new LibraryItem { MediaPath = file, Movie = new Movie { Title = Path.GetFileNameWithoutExtension(file), OriginalLanguage = language } };
        PlayItem(item);
        if (_playing?.Id == item.Id) _store.SaveLibraryItem(_playing);
    }
    private void ShowDownloads() { DownloadsScroller.Visibility = Visibility.Visible; DrawerButton.Content = "Hide"; }
    private void Drawer_Click(object sender, RoutedEventArgs e) { if (DownloadsScroller.Visibility == Visibility.Visible) { DownloadsScroller.Visibility = Visibility.Collapsed; DrawerButton.Content = "Show"; } else ShowDownloads(); }
    private void Header_MouseDown(object sender, MouseButtonEventArgs e) { if (e.ChangedButton == MouseButton.Left) { if (e.ClickCount == 2) WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized; else DragMove(); } }
    private void Minimize_Click(object sender, RoutedEventArgs e) => WindowState = WindowState.Minimized;
    private void Maximize_Click(object sender, RoutedEventArgs e) => WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized;
    private void Close_Click(object sender, RoutedEventArgs e) => Close();
    private void ShowFromTray() { Show(); if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal; Activate(); }
    private void Window_Closing(object? sender, CancelEventArgs e)
    {
        if (_exit) return;
        e.Cancel = true;
        Player.Pause();
        SavePlayback();
        _autoPlayPending = _seeking = false;
        _together?.Hide();
        Hide();
        if (InRoom) _ = RoomCommandAsync("leave");
    }
    internal async Task QuitAsync()
    {
        if (_exit) return; _exit = true; _shelf?.Dispose(); _pollTimer.Stop(); _lifetime.Cancel(); SavePlayback(); _store.SaveSettings(_settings);
        _watchTimer.Stop();
        Player.Pause();
        _together?.Shutdown();
        if (_watch is not null)
        {
            try { await _watch.DisposeAsync(); } catch (Exception ex) { App.Log(ex); }
        }
        try { await _engine.ShutdownAsync(); } catch (Exception ex) { App.Log(ex); }
        _tray.Visible = false; _tray.Dispose(); Player.Dispose(); GoogleView.Dispose(); SourceView.Dispose(); await _engine.DisposeAsync(); Close(); System.Windows.Application.Current.Shutdown();
    }
    private void Fullscreen_Click(object sender, RoutedEventArgs e)
    {
        if (!_fullScreen) { _beforeFullScreen = WindowState; WindowState = WindowState.Maximized; ContentGrid.Margin = new Thickness(0); Grid.SetRow(ContentGrid, 0); Grid.SetRowSpan(ContentGrid, 5); Panel.SetZIndex(ContentGrid, 20); }
        else { WindowState = _beforeFullScreen; ContentGrid.Margin = new Thickness(22, 0, 22, 12); Grid.SetRow(ContentGrid, 2); Grid.SetRowSpan(ContentGrid, 1); Panel.SetZIndex(ContentGrid, 0); }
        _fullScreen = !_fullScreen;
        PlayerYouTube.Visibility = _fullScreen ? Visibility.Visible : Visibility.Collapsed;
    }
    private void Window_KeyDown(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Escape && _fullScreen) { Fullscreen_Click(this, new RoutedEventArgs()); e.Handled = true; return; }
        if (Keyboard.FocusedElement is TextBox) return;
        if (Keyboard.Modifiers == ModifierKeys.Control)
        {
            switch (e.Key)
            {
                case Key.O: OpenFile_Click(this, e); break;
                case Key.Y: YouTube_Click(this, e); break;
                case Key.I: Friends_Click(this, e); break;
                case Key.T: Together_Click(this, e); break;
                default: return;
            }
            e.Handled = true;
            return;
        }
        if (Keyboard.Modifiers != ModifierKeys.None || !CanControlPlayer || Keyboard.FocusedElement is ComboBox or Slider or Button) return;
        if (e.Key == Key.Space) { Player.Toggle(); e.Handled = true; } else if (e.Key == Key.Right) { Player.Seek(Player.PositionSeconds + 10); e.Handled = true; } else if (e.Key == Key.Left) { Player.Seek(Math.Max(0, Player.PositionSeconds - 10)); e.Handled = true; }
    }
}

public sealed class JobCard(DownloadJob job) : INotifyPropertyChanged
{
    public DownloadJob Job { get; } = job;
    public string Title => Job.Movie.Title;
    public int Year => Job.Movie.Year;
    public double Progress => Job.Progress;
    public string StatusText => Job.Message.Length > 0 ? Job.Message : Job.Status == DownloadStatus.Downloading ? $"Downloading · {Job.Progress:P0}" : Job.Status.ToString();
    public string SpeedText => Job.Status == DownloadStatus.Downloading ? $"{Job.DownloadSpeed / 1048576d:0.0} MB/s" + (Job.EtaSeconds > 0 && Job.EtaSeconds < 864000 ? $" · {Math.Ceiling(Job.EtaSeconds / 60d)} min" : "") : "";
    public string ActionText => Job.Status switch { DownloadStatus.Done => "Play", DownloadStatus.Paused => "Resume", DownloadStatus.Error => "Retry", _ => "Pause" };
    public bool CanAct => Job.Status is DownloadStatus.Done or DownloadStatus.Paused or DownloadStatus.Error or DownloadStatus.Downloading or DownloadStatus.Queued;
    public bool CanCancel => Job.Status is not (DownloadStatus.Finding or DownloadStatus.Finishing or DownloadStatus.Done);
    public event PropertyChangedEventHandler? PropertyChanged;
    public void Refresh() => PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(null));
}

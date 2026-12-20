using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using Frame.App.Services;
using Frame.Core;
using Microsoft.Web.WebView2.Core;

namespace Frame.App;

public partial class MainWindow
{
    private const string HomeQuery = "New releases";
    private const string ForumHome = "https://rutracker.org/forum/index.php";
    private const string ForumLogin = "https://rutracker.org/forum/login.php";
    private string _surface = "discover", _query = HomeQuery, _accountName = "";
    private bool _accountReady, _awaitingSignIn, _hasCards, _emptyShelf, _editingTitle;
    private bool _readingAccount, _startingAccount, _openWhenReady, _showSignInPage;
    private ulong _sourceNavigationId;
    private DateTimeOffset _retryAfter;
    private string _emptyMessage = "";
    private DiscoverySearch? _discoverySearch;
    private RuTrackerProvider? _catalogSource;
    private readonly Dictionary<string, (bool Listed, DateTimeOffset Until)> _availability = new(StringComparer.OrdinalIgnoreCase);
    private readonly object _cacheLock = new();
    private ShelfSession? _shelf;

    private sealed class ShelfSession(ListedMovieShelf results, CancellationToken lifetime) : IDisposable
    {
        public ListedMovieShelf Results { get; } = results;
        private readonly CancellationTokenSource _stop = CancellationTokenSource.CreateLinkedTokenSource(lifetime);
        public CancellationToken RequestToken => _stop.Token;
        public bool Loading, NeedsPage = true, NeedsRetry;
        public void Dispose() { _stop.Cancel(); _stop.Dispose(); }
    }

    private void ConfigureDiscovery()
    {
        _discoverySearch = new DiscoverySearch(GoogleView);
        _catalogSource = new RuTrackerProvider(new SourceCatalogBrowser(SourceView));
        Carousel.SelectionChanged += card => SetMovie(card.Movie);
        Carousel.PrimaryAction += async () => await DownloadSelectedAsync();
        Carousel.LoadMore += async () =>
        {
            if (_shelf is { NeedsRetry: false } shelf && !shelf.Results.Exhausted)
            {
                shelf.NeedsPage = true;
                await LoadNextPageAsync();
            }
        };
    }
    private void NavigateShelf(string query, Uri? requested = null, bool show = true)
    {
        if (!_ready || string.IsNullOrWhiteSpace(query)) return;
        _query = query.Trim();
        foreach (var chip in Filters.Children.OfType<Button>())
        {
            bool selected = string.Equals(chip.Tag as string, _query, StringComparison.OrdinalIgnoreCase);
            chip.Foreground = (Brush)FindResource(selected ? "Accent" : "Muted");
            chip.Background = selected ? new SolidColorBrush(Color.FromRgb(44,39,33)) : Brushes.Transparent;
        }
        if (requested is null && _query is HomeQuery or "Action" or "Comedy" or "Thriller" or "Sci-Fi")
        {
            var feed = new NewMovieFeed(_query == HomeQuery ? null : _query);
            StartShelf(feed.NextPageAsync);
        }
        else
        {
            var term = _query;
            StartSingleShelf(ct => _discoverySearch!.GetAsync(term, requested, ct));
        }
        if (show) SetSurface("discover");
        else if (_surface == "discover") _ = LoadNextPageAsync();
    }
    private void StartSingleShelf(Func<CancellationToken, Task<IReadOnlyList<GoogleMovieCard>>> get)
    {
        bool delivered = false;
        StartShelf(async ct =>
        {
            if (delivered) return [];
            var result = await get(ct);
            ct.ThrowIfCancellationRequested();
            delivered = true;
            return result;
        });
    }
    private void StartShelf(Func<CancellationToken, Task<IReadOnlyList<GoogleMovieCard>>> fetch)
    {
        _shelf?.Dispose();
        _shelf = new ShelfSession(new ListedMovieShelf(fetch, CheckAvailabilityAsync), _lifetime.Token);
        _editingTitle = _emptyShelf = _hasCards = false;
        _emptyMessage = "";
        MovieEditor.IsExpanded = false;
        Carousel.SetHasMore(false);
        Carousel.SetCards([]);
        SetMovie(null);
        RetryMore.Visibility = Visibility.Collapsed;
        if (_surface == "discover") ShowStatus("");
        ShowDiscoverySurface();
    }
    private async Task<bool> CheckAvailabilityAsync(Movie movie, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        var now = DateTimeOffset.UtcNow;
        var key = movie.Identity + "|" + movie.Year + "|" + movie.Title;
        lock (_cacheLock)
        {
            if (_availability.TryGetValue(key, out var entry) && entry.Until > now) return entry.Listed;
        }
        bool listed;
        try { listed = await _catalogSource!.HasListingAsync(movie, ct).ConfigureAwait(false); }
        catch (SourceListingInconclusiveException) { return false; }
        lock (_cacheLock)
        {
            ct.ThrowIfCancellationRequested();
            if (_availability.Count >= 1200) _availability.Clear();
            _availability[key] = (listed, DateTimeOffset.UtcNow.AddMinutes(5));
        }
        return listed;
    }

    private async Task LoadNextPageAsync()
    {
        var shelf = _shelf;
        if (shelf is null || shelf.Loading || !shelf.NeedsPage || shelf.NeedsRetry || shelf.Results.Exhausted ||
            _exit || _editingTitle || _searchCancellation is not null || _surface != "discover" || !IsVisible || WindowState == WindowState.Minimized ||
            !_accountReady || _accountName.Length == 0) return;
        var token = shelf.RequestToken;
        shelf.Loading = true;
        int added = 0;
        try
        {
            if (DateTimeOffset.UtcNow < _retryAfter)
            {
                SetShelfError(shelf, "RuTracker is busy. Try again in a moment.");
                return;
            }
            while (added < 12 && !shelf.Results.Exhausted && _searchCancellation is null && _surface == "discover" && IsVisible && WindowState != WindowState.Minimized)
            {
                var confirmed = await shelf.Results.NextBatchAsync(token);
                token.ThrowIfCancellationRequested();
                if (confirmed.Count == 0) continue;
                if (_hasCards) Carousel.AppendCards(confirmed);
                else Carousel.SetCards(confirmed);
                added += confirmed.Count;
                _hasCards = true;
                _emptyShelf = false;
                ShowDiscoverySurface();
            }
            if (shelf.Results.Exhausted && !_hasCards)
            {
                _emptyShelf = true;
                _emptyMessage = "No matching movies on RuTracker.";
            }
            shelf.NeedsPage = added < 12 && !shelf.Results.Exhausted;
        }
        catch (Exception) when (token.IsCancellationRequested) { }
        catch (SourceSignInException) when (!token.IsCancellationRequested)
        {
            // Expired authentication invalidates the whole displayed selection for this account.
            _accountName = "";
            lock (_cacheLock) _availability.Clear();
            NavigateShelf(_query, show: false);
            UpdateAccountButtons();
        }
        catch (SourceCatalogRateLimitException ex) when (!token.IsCancellationRequested)
        {
            _retryAfter = DateTimeOffset.UtcNow + ex.RetryAfter;
            SetShelfError(shelf, "RuTracker is busy. Try again in a moment.");
        }
        catch (SourceUnavailableException) when (_searchCancellation is not null || _surface == "source")
        {
            // Foreground navigation can interrupt this read. Resume the same batch when it finishes.
            shelf.NeedsPage = true;
        }
        catch (Exception ex) when (!token.IsCancellationRequested)
        {
            App.Log(ex);
            SetShelfError(shelf, "Couldn’t check movie availability. Try again.");
        }
        finally
        {
            shelf.Loading = false;
            if (ReferenceEquals(_shelf, shelf) && !_exit)
            {
                Carousel.SetHasMore(!shelf.NeedsRetry && !shelf.Results.Exhausted && _hasCards);
                ShowDiscoverySurface();
            }
        }
    }
    private void SetShelfError(ShelfSession shelf, string message)
    {
        shelf.NeedsRetry = true;
        _emptyMessage = message;
        _emptyShelf = !_hasCards;
        if (_hasCards) { RetryMore.Visibility = Visibility.Visible; ShowStatus(message); }
    }
    private async void RetryPage_Click(object sender, RoutedEventArgs e)
    {
        if (_shelf is not { Loading: false } shelf || _exit) return;
        if (!_accountReady) { OpenAccountWhenReady(); return; }
        if (_accountName.Length == 0) { OpenAccount(); return; }
        if (shelf.Results.Exhausted) { NavigateShelf(_query); return; }
        _emptyShelf = shelf.NeedsRetry = false;
        shelf.NeedsPage = true;
        RetryMore.Visibility = Visibility.Collapsed;
        ShowStatus("");
        ShowDiscoverySurface();
        await LoadNextPageAsync();
    }
    private void Filter_Click(object sender, RoutedEventArgs e)
    {
        if (sender is Button { Tag: string query }) { SearchBox.Clear(); NavigateShelf(query); }
    }
    private void ShowDiscoverySurface()
    {
        bool catalog = _surface == "discover";
        bool signedOut = _accountReady && _accountName.Length == 0;
        DiscoverToolbar.Visibility = catalog && _accountName.Length != 0 ? Visibility.Visible : Visibility.Collapsed;
        AccountToolbar.Visibility = _sourceVisible ? Visibility.Visible : Visibility.Collapsed;
        Carousel.Visibility = catalog && _hasCards && !_editingTitle ? Visibility.Visible : Visibility.Collapsed;
        SelectionPanel.Visibility = catalog && _editingTitle ? Visibility.Visible : Visibility.Collapsed;
        Grid.SetColumnSpan(BrowserBorder, catalog && _editingTitle ? 1 : 2);
        GoogleView.Visibility = Visibility.Hidden;
        SourceView.Visibility = _sourceVisible && _awaitingSignIn && _showSignInPage ? Visibility.Visible : Visibility.Hidden;
        BrowserLoading.Visibility = (catalog && Carousel.Visibility != Visibility.Visible || _sourceVisible && (!_awaitingSignIn || !_showSignInPage)) ? Visibility.Visible : Visibility.Collapsed;
        StartOptions.Visibility = catalog && !_editingTitle && _accountName.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        ShelfActions.Visibility = catalog && _emptyShelf && _ready && !signedOut && !_editingTitle ? Visibility.Visible : Visibility.Collapsed;
        ShelfSignIn.Visibility = catalog && signedOut && !_editingTitle ? Visibility.Visible : Visibility.Collapsed;
        if (_sourceVisible) ShelfMessage.Text = _awaitingSignIn ? "Opening sign-in…" : "Signed in as " + _accountName;
        else if (catalog && _editingTitle) ShelfMessage.Text = "Find a movie";
        else if (catalog && !_hasCards) ShelfMessage.Text = signedOut ? "Sign in to browse the movie catalog." : _emptyShelf ? _emptyMessage
            : !_accountReady ? "Connecting to the movie catalog…" : "Finding available movies…";
    }
    private void EnterTitle_Click(object sender, RoutedEventArgs e)
    {
        _editingTitle = true;
        SetMovie(null);
        MovieEditor.IsExpanded = true;
        ShowDiscoverySurface();
        EditTitle.Text = SearchBox.Text;
        EditTitle.Focus();
    }


    private async Task PrepareAccountBrowserAsync()
    {
        if (_startingAccount || SourceView.CoreWebView2 is not null) return;
        _startingAccount = true;
        try
        {
            var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(App.DataRoot, "browser", "source"));
            await SourceView.EnsureCoreWebView2Async(environment);
            var core = SourceView.CoreWebView2 ?? throw new InvalidOperationException("The account browser could not start.");
            BrowserPolicy.Harden(core, BrowserPolicy.IsSource);
            ConfigureAccount();
        }
        catch (Exception ex)
        {
            App.Log(ex);
            _emptyShelf = true; _emptyMessage = "Couldn’t open the RuTracker connection."; ShowDiscoverySurface();
            if (_openWhenReady) ShowStatus("Close the other RuTracker sign-in window, then open your account again.");
        }
        finally { _startingAccount = false; UpdateAccountButtons(); }
    }
    private void OpenAccountWhenReady()
    {
        if (_accountReady) { OpenAccount(); return; }
        _openWhenReady = true;
        if (SourceView.CoreWebView2 is null) _ = PrepareAccountBrowserAsync();
    }
    private const string ThemeSignIn = """
        (() => {
            if (location.origin !== 'https://rutracker.org' || location.pathname !== '/forum/login.php') return;
            if (!document.querySelector('#login-form-full') || document.getElementById('frame-sign-in-style')) return;
            const style = document.createElement('style');
            style.id = 'frame-sign-in-style';
            style.textContent = `
                :root { color-scheme: dark }
                html, body, #body_container, #page_container, #page_content, #main_content, #main_content_wrap {
                    background: #15191f !important; color: #f4f1ea !important; min-width: 0 !important;
                    border: 0 !important; font-family: "Segoe UI",sans-serif !important;
                }
                #page_header, #page_footer, #nav-panel { display: none !important }
                #main_content_wrap { width: auto !important; max-width: 630px; margin: 28px auto !important }
                #login-form-full { padding: 16px; background: #1c2027; border: 1px solid #363c46; border-radius: 12px }
                #login-form-full table, #login-form-full th, #login-form-full td {
                    background: transparent !important; border-color: transparent !important; color: #edeae5 !important
                }
                #login-form-full *, #main_content_wrap .warnColor1 { font-family: "Segoe UI",sans-serif !important }
                #login-form-full a { color: #eac17a !important }
                #login-form-full input:not([type=hidden]):not([type=checkbox]) {
                    border: 1px solid #49505c; border-radius: 6px; background: #252a33; color: #f4f1ea; padding: 7px 11px
                }
                #login-form-full input[type=submit] { background: #eac17a !important; color: #211a12 !important; cursor: pointer }
                #login-form-full input:focus-visible { outline: 2px solid #eac17a }
            `;
            document.head.append(style);
        })()
        """;


    private void ConfigureAccount()
    {
        var core = SourceView.CoreWebView2;
        core.Settings.IsPasswordAutosaveEnabled = false;
        core.NavigationStarting += (_, e) =>
        {
            _sourceNavigationId = e.NavigationId;
            _showSignInPage = false;
            if (_sourceVisible) ShowDiscoverySurface();
        };
        core.NavigationCompleted += async (_, e) =>
        {
            if (_sourceNavigationId != e.NavigationId) return;
            await ReadAccountAsync(e.NavigationId);
        };
        core.Navigate(ForumHome);
    }
    private async Task ReadAccountAsync(ulong navigationId)
    {
        var core = SourceView.CoreWebView2;
        if (core is null || !Uri.TryCreate(core.Source, UriKind.Absolute, out var url) || !BrowserPolicy.IsSource(url)) return;
        const string readUsername = """
            (() => {
                const account = document.querySelector('#logged-in-username');
                return account?.textContent?.trim().slice(0,80) || '';
            })()
            """;
        try
        {
            var name = JsonSerializer.Deserialize<string>(await core.ExecuteScriptAsync(readUsername)) ?? "";
            if (name.Length == 0 && _sourceVisible && url.AbsolutePath == "/forum/login.php") await core.ExecuteScriptAsync(ThemeSignIn);
            if (navigationId != _sourceNavigationId || _exit) return;
            var first = !_accountReady;
            var changed = !first && !string.Equals(_accountName, name, StringComparison.OrdinalIgnoreCase);
            _accountReady = true;
            _accountName = name;
            if (changed)
            {
                lock (_cacheLock) _availability.Clear();
                NavigateShelf(_query, show: false);
            }
            else { ShowDiscoverySurface(); _ = LoadNextPageAsync(); }
            _showSignInPage = name.Length == 0;
            if (_sourceVisible && _awaitingSignIn && _showSignInPage) ShowDiscoverySurface();
            UpdateAccountButtons();
            if (name.Length > 0 && _sourceVisible && _awaitingSignIn && !_readingAccount)
            {
                _readingAccount = true;
                try
                {
                    _awaitingSignIn = false;
                    var pending = _pendingMovie;
                    _pendingMovie = null;
                    SetSurface("discover");
                    ShowStatus("Signed in as " + name + ".");
                    if (pending is not null) { SetMovie(pending); await DownloadSelectedAsync(); }
                }
                finally { _readingAccount = false; }
            }
            else if (first && (_openWhenReady || App.Arguments.Contains("--source-account")))
            {
                _openWhenReady = false;
                if (name.Length > 0 && _pendingMovie is { } pending)
                {
                    _pendingMovie = null;
                    SetMovie(pending);
                    await DownloadSelectedAsync();
                }
                else OpenAccount();
            }
        }
        catch (Exception ex) { App.Log(ex); _accountReady = true; UpdateAccountButtons(); ShowDiscoverySurface(); }
    }
    private void UpdateAccountButtons()
    {
        var label = _accountName.Length == 0 ? "Sign in to RuTracker" : _accountName;
        AccountButton.Content = _accountName.Length == 0 ? "RuTracker" : label;
        SettingsAccountButton.Content = _accountName.Length == 0 ? label : "RuTracker · " + _accountName;
        AccountButton.ToolTip = SettingsAccountButton.Content;
        AutomationProperties.SetName(AccountButton, SettingsAccountButton.Content.ToString());
        AccountButton.IsEnabled = SettingsAccountButton.IsEnabled = _ready && _searchCancellation is null;
    }
    private void OpenAccount()
    {
        if (!_ready || !_accountReady || _searchCancellation is not null) return;
        _awaitingSignIn = _accountName.Length == 0;
        ShowStatus("");
        SetSurface("source");
        if (_awaitingSignIn) { _showSignInPage = false; ShowDiscoverySurface(); SourceView.CoreWebView2.Navigate(ForumLogin); }
    }
    private void ShowSource()
    {
        _awaitingSignIn = true;
        SetSurface("source");
        if (!Uri.TryCreate(SourceView.CoreWebView2.Source, UriKind.Absolute, out var uri) ||
            !BrowserPolicy.IsSource(uri) || (uri.AbsolutePath != "/forum/login.php" && uri.AbsolutePath != "/forum/tracker.php"))
            SourceView.CoreWebView2.Navigate(ForumLogin);
    }
    private void SourceSignIn_Click(object sender, RoutedEventArgs e) => OpenAccountWhenReady();
    private void SourceContinue_Click(object sender, RoutedEventArgs e)
    {
        _awaitingSignIn = false;
        _pendingMovie = null;
        SetSurface("discover");
        ShowStatus("");
    }
}

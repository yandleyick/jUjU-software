using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Frame.App;
using Frame.App.Services;
using Frame.Core;
using Frame.Together;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

internal sealed partial class WindowsChecks : Frame.App.App
{
    private static int passed;
    private static string scratch = "";
    private static int exitCode = 1;

    [STAThread]
    private static new int Main()
    {
        if (Environment.GetCommandLineArgs().Contains("--startup-assets"))
        {
            // Load the production startup dictionary in isolation without running the normal profile startup code.
            var startup = new Frame.App.App();
            startup.InitializeComponent();
            Check(startup.Resources["Accent"] is SolidColorBrush && startup.Resources["Primary"] is Style,
                "production application theme and resources");
            var names = typeof(TogetherWindow).Assembly.GetManifestResourceNames();
            foreach (var name in new[] { "together.html", "together.css", "together.js" })
                Check(names.Contains("Frame.Together.Web." + name), $"embedded {name}");
            return 0;
        }
        var app = new WindowsChecks();
        app.ShutdownMode = ShutdownMode.OnExplicitShutdown;
        app.Resources = new ResourceDictionary { Source = new Uri("pack://application:,,,/Frame;component/Theme.xaml") };
        app.Run();
        return exitCode;
    }

    protected override async void OnStartup(StartupEventArgs e)
    {
        MainWindow? window = null;
        try
        {
            if (e.Args.Length == 0) throw new ArgumentException("Run tests/Run-WindowsChecks.ps1 to generate test media.");
            scratch = Path.GetFullPath(e.Args[0]);
            var relayIndex = Array.IndexOf(e.Args, "--relay");
            string? relay = relayIndex >= 0 ? e.Args[relayIndex + 1] : null;
            if (relay is not null && (!Uri.TryCreate(relay, UriKind.Absolute, out var endpoint) ||
                endpoint.Scheme != "http" || endpoint.Host != "127.0.0.1" || endpoint.Port <= 1024 || endpoint.UserInfo.Length != 0))
                throw new ArgumentException("The test relay must use 127.0.0.1.");
            Environment.SetEnvironmentVariable("FRAME_TEST_RELAY", relay ?? "http://127.0.0.1:65530/");
            var profile = Path.Combine(scratch, "checks-" + Guid.NewGuid().ToString("N"));
            ConfigureProfile(["--profile", profile, "--no-catalog"]);
            var store = new AppStore(Path.Combine(profile, "frame.db"));
            store.SaveSettings(new AppSettings { DownloadFolder = scratch, Volume = 0 });
            window = new MainWindow(false)
            {
                WindowStartupLocation = WindowStartupLocation.Manual,
                Left = SystemParameters.VirtualScreenLeft - 4500,
                Top = SystemParameters.VirtualScreenTop - 3500,
                ShowActivated = false, ShowInTaskbar = false
            };
            MainWindow = window;
            window.Show();
            await Wait(() => window.StartOptions.IsVisible && window.IsLoaded, "local home without a catalog session");
            Check(!window.IsActive && window.Left < SystemParameters.VirtualScreenLeft, "test window stays offscreen and inactive");
            window.Width = 1260; window.Height = 800;
            Capture(window, "home");
            window.Width = window.MinWidth; window.Height = window.MinHeight;
            await Task.Delay(100);
            Capture(window, "compact-home");
            Check(window.StartOptions.ActualWidth <= window.BrowserBorder.ActualWidth, "compact home actions fit");
            Check(window.FriendsTab.IsVisible && window.YouTubeTab.IsVisible, "friends and import always available");
            Check(window.FriendsTab.TranslatePoint(new Point(window.FriendsTab.ActualWidth, 0), window).X <
                window.YouTubeTab.TranslatePoint(new Point(), window).X, "compact navigation does not overlap");
            Check(Frame.App.MainWindow.IsDiscordLink("https://discord.com/oauth2/authorize?client_id=123") &&
                !Frame.App.MainWindow.IsDiscordLink("https://discord.com.example.org/") && !Frame.App.MainWindow.IsDiscordLink("http://discord.com/") &&
                !Frame.App.MainWindow.IsDiscordLink("https://other@discord.com/") && !Frame.App.MainWindow.IsDiscordLink("file:///video.mp4"),
                "external browser limited to HTTPS Discord");
            var simple = Path.Combine(scratch, "test.mp4");
            var silent = Path.Combine(scratch, "different.mp4");
            window.OpenLocal("https://example.org/file.mp4");
            Check(store.LoadLibrary().Count == 0, "remote URLs never enter the file library");
            window.OpenLocal(simple);
            var player = window.Player;
            await Wait(() => player.IsReady && player.CanPlay && !player.IsPaused && player.PositionSeconds > .25,
                "native D3D11 playback of untagged MP4", () => player.ErrorMessage);
            Check(window.PlayerTogetherButton.IsVisible && window.PlayPauseButton.IsEnabled, "room available from player");
            Click(window.PlayPauseButton);
            await Wait(() => player.IsPaused, "native pause");
            player.Seek(12.625);
            await Wait(() => Math.Abs(player.PositionSeconds - 12.625) < .085, "accurate seek between keyframes");
            Capture(window, "player");
            player.Seek(44.6);
            Click(window.PlayPauseButton);
            await Wait(() => player.IsPaused && player.PositionSeconds >= 44.8, "end of file");
            player.Seek(8.25);
            player.Play();
            await Wait(() => !player.IsPaused && player.PositionSeconds > 8.4 && player.PositionSeconds < 10,
                "seek and play after EOF preserve the requested target");
            window.OpenLocal(simple);
            window.OpenLocal(silent);
            await Wait(() => player.LoadedPath == silent && player.IsReady && player.AudioTracks.Count == 0 &&
                player.PositionSeconds > .2, "equal-duration replacement and video without an audio track");
            Check(!window.AudioBox.IsEnabled && !window.SubtitleBox.IsEnabled, "unavailable track menus disabled");
            var video = new ImportedVideo(Path.Combine(scratch, "import.mkv"), "Two tracks · local fixture", "AB_-cd01234");
            window.AcceptImport(video, true);
            await Wait(() => player.LoadedPath == video.FilePath && player.AudioTracks.Count == 2 && !player.IsPaused,
                "imported MKV opens in the same player");
            window.AudioBox.SelectedIndex = 1;
            await Wait(() => player.SelectedAudioId == 2 && !player.IsPaused, "audio switching keeps the clock running");
            window.AcceptImport(video, true);
            Click(window.LibraryTab);
            await Wait(() => player.IsPaused && window.LibraryPane.IsVisible, "library navigation pauses playback");
            Check(store.LoadLibrary().Count(x => x.Movie.YouTubeId == video.Id) == 1, "YouTube ID deduplication");
            Check(new Movie { Id = "yt:BAD-ID" }.YouTubeId is null && new Movie { Id = "yt:abc%fg01234" }.YouTubeId is null, "malformed YouTube metadata rejected");
            Capture(window, "library");
            Click(window.ReturnToPlayer);
            Check(window.PlayerPane.IsVisible, "return to player without reloading the movie");
            window.Width = 1180; window.Height = 760;
            if (!e.Args.Contains("--skip-panel")) await CheckPanel(window);
            if (relay is not null) await CheckRooms(window, relay);
            int macIndex = Array.IndexOf(e.Args, "--sintel-with-mac");
            if (macIndex >= 0)
            {
                if (relay is null || e.Args.Contains("--skip-panel")) throw new InvalidOperationException("Use a test relay and the local panel for the cross-platform check.");
                await CheckSintel(window, e.Args[macIndex + 1]);
            }
            Check(!File.Exists(Path.Combine(profile, "diagnostics.log")), "no unexpected application errors");
            exitCode = 0;
            Console.WriteLine($"{passed} Windows checks passed.");
        }
        catch (Exception ex) { Console.Error.WriteLine(ex); }
        finally
        {
            if (window is null) Shutdown();
            else await window.QuitAsync();
        }
    }

    private static async Task CheckPanel(MainWindow window)
    {
        Click(window.FriendsTab);
        var panel = window.OwnedWindows.OfType<TogetherWindow>().Single();
        await Wait(() => panel.PanelHost.Children.OfType<WebView2>().Any(x => x.IsVisible && x.CoreWebView2?.Source == TogetherWindow.Page),
            "local WebView2 panel", () => panel.Retry.IsVisible ? panel.Message.Text : "");
        var browser = panel.PanelHost.Children.OfType<WebView2>().Single().CoreWebView2;
        Check(!panel.IsActive && panel.Left < SystemParameters.VirtualScreenLeft, "owned panel stays offscreen and inactive");
        Check(browser.Settings.IsWebMessageEnabled && !browser.Settings.AreHostObjectsAllowed &&
            !browser.Settings.AreDevToolsEnabled && !browser.Settings.IsPasswordAutosaveEnabled, "isolated web bridge settings");
        await Task.Delay(550);
        Check(await browser.ExecuteScriptAsync("typeof window.togetherReceive==='function' && !!document.querySelector('#surface form[data-form=register]')") == "true",
            "local script receives and renders the isolated anonymous profile");
        await CapturePanel(browser, "friends");
        await browser.ExecuteScriptAsync("window.chrome.webview.addEventListener('message', e=>{if(e.data.section) window.testSection=e.data.section; if(e.data.id==='from-cache')window.cacheReply=e.data;});");
        panel.Close();
        Check(!panel.IsVisible, "panel close hides it without ending the session");
        Click(window.YouTubeTab);
        await Task.Delay(400);
        Check(panel.IsVisible && window.OwnedWindows.Count == 1 &&
            await browser.ExecuteScriptAsync("window.testSection") == "\"youtube\"", "reused panel switches to YouTube");
        await CapturePanel(browser, "youtube");
        Click(window.PlayerTogetherButton);
        await Task.Delay(400);
        Check(await browser.ExecuteScriptAsync("window.testSection") == "\"room\"", "player opens room section");
        await CapturePanel(browser, "room");
        panel.Width = 440;
        panel.Height = 440;
        await Task.Delay(300);
        Check(await browser.ExecuteScriptAsync("document.documentElement.scrollWidth <= document.documentElement.clientWidth") == "true",
            "smallest room panel fits without horizontal scrolling");
        await CapturePanel(browser, "compact-room");
        panel.Width = 880;
        panel.Height = 770;
        await browser.ExecuteScriptAsync("location.href='https://blocked.invalid/nope'");
        await Task.Delay(200);
        Check(browser.Source == TogetherWindow.Page && panel.IsVisible, "external document navigation is blocked");
        await browser.ExecuteScriptAsync("window.chrome.webview.postMessage({id:'test',action:'library',args:{}})");
        await Wait(() => window.LibraryPane.IsVisible && !panel.IsVisible, "local bridge opens library and dismisses panel");

        // A local copy emulates the importer's completed commit marker. No third-party API is contacted.
        const string id = "zX-0_123abc";
        var directory = Path.Combine(scratch, "YouTube", Convert.ToHexString(Encoding.ASCII.GetBytes(id)));
        Directory.CreateDirectory(directory);
        var movie = new FileInfo(Path.Combine(directory, "video.mkv"));
        File.Copy(Path.Combine(scratch, "import.mkv"), movie.FullName, overwrite: true);
        await File.WriteAllTextAsync(Path.Combine(directory, "metadata.json"), JsonSerializer.Serialize(new
        {
            Id = id, Title = "Cached playback", movie.Length, ModifiedUtc = movie.LastWriteTimeUtc.Ticks
        }));
        Click(window.YouTubeTab);
        await browser.ExecuteScriptAsync("window.chrome.webview.postMessage({id:'from-cache',action:'import',args:{url:'https://youtu.be/" + id + "'}})");
        await Wait(() => !panel.IsVisible && window.Player.LoadedPath == movie.FullName && window.Player.IsReady &&
            !window.Player.IsPaused, "cached YouTube link opens in native player without a catalog login");
        Check(await browser.ExecuteScriptAsync("window.cacheReply") == "{\"id\":\"from-cache\",\"result\":{}}",
            "import bridge returns success without a local file path");
    }

    private static partial Task CheckRooms(MainWindow window, string relay);
    private static partial Task CheckSintel(MainWindow window, string sidecar);
    private static async Task WaitPage(CoreWebView2 web, string expression, string description)
    {
        var time = Stopwatch.StartNew();
        while (await web.ExecuteScriptAsync("!!(" + expression + ")") != "true")
        {
            if (time.Elapsed.TotalSeconds > 15) throw new TimeoutException(description);
            await Task.Delay(120);
        }
        Check(true, description);
    }
    private static void Click(Button button) => button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
    private static void Check(bool condition, string test)
    {
        if (!condition) throw new InvalidOperationException("Failed " + test);
        passed++;
        Console.WriteLine("PASS " + test);
    }
    private static async Task Wait(Func<bool> ready, string test, Func<string>? error = null)
    {
        var time = Stopwatch.StartNew();
        while (!ready())
        {
            if (error?.Invoke() is { Length: > 0 } message) throw new InvalidOperationException($"{test}: {message}");
            if (time.Elapsed.TotalSeconds >= 16) throw new TimeoutException(test);
            await Task.Delay(40);
        }
        Check(true, test);
    }
    private static void Capture(Window window, string name)
    {
        window.UpdateLayout();
        var target = new RenderTargetBitmap((int)window.ActualWidth, (int)window.ActualHeight, 96, 96, PixelFormats.Pbgra32);
        target.Render(window);
        var encoder = new PngBitmapEncoder();
        encoder.Frames.Add(BitmapFrame.Create(target));
        using var output = File.Create(Path.Combine(scratch, name + ".png"));
        encoder.Save(output);
    }
    private static async Task CapturePanel(CoreWebView2 core, string name)
    {
        await using var file = File.Create(Path.Combine(scratch, name + ".png"));
        await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, file);
    }
}

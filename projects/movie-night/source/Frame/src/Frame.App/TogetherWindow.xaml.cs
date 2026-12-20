using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

namespace Frame.App;

/// <summary>One isolated web panel per Frame window. No filesystem or network route is exposed to the page.</summary>
public partial class TogetherWindow : Window
{
    private const string Origin = "https://together.frame.invalid/";
    internal const string Page = Origin + "together.html";
    private const string Policy = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; " +
        "form-action 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'";
    private static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web);
    private readonly Func<string, JsonElement, Task<object>> _handle;
    private WebView2? _view;
    private bool _shutdown, _loaded;
    private string _section = "friends";

    internal TogetherWindow(Window owner, Func<string, JsonElement, Task<object>> handle)
    {
        InitializeComponent();
        Owner = owner;
        ShowActivated = owner.ShowActivated;
        _handle = handle;
        Loaded += async (_, _) => await LoadPanelAsync();
        PlaceBesideOwner(owner);
    }

    private void PlaceBesideOwner(Window owner)
    {
        var window = new WindowInteropHelper(owner).Handle;
        var bounds = System.Windows.Forms.Screen.FromHandle(window).WorkingArea;
        var dpi = VisualTreeHelper.GetDpi(owner);
        var area = new Rect(bounds.X / dpi.DpiScaleX, bounds.Y / dpi.DpiScaleY,
            bounds.Width / dpi.DpiScaleX, bounds.Height / dpi.DpiScaleY);
        Width = Math.Min(Width, area.Width - 24);
        Height = Math.Min(Height, area.Height - 24);
        var corner = owner.PointToScreen(new Point(0, 0));
        var ownerBounds = new Rect(corner.X / dpi.DpiScaleX, corner.Y / dpi.DpiScaleY, owner.ActualWidth, owner.ActualHeight);
        Left = ownerBounds.Right + 12;
        Top = ownerBounds.Top + (ownerBounds.Height - Height) / 2;
        if (!ownerBounds.IntersectsWith(area)) return;
        // Where the two fit side by side, keep the entire picture in view.
        if (Left + Width > area.Right && ownerBounds.Left - Width - 12 >= area.Left)
            Left = ownerBounds.Left - Width - 12;
        Left = Math.Clamp(Left, area.Left, Math.Max(area.Left, area.Right - Width - 12));
        Top = Math.Clamp(Top, area.Top, Math.Max(area.Top, area.Bottom - Height - 12));
    }

    internal void ShowSection(string section)
    {
        _section = section;
        if (!IsVisible) Show();
        if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
        if (ShowActivated) Activate();
        if (_loaded) Post(new { section });
    }

    private async Task LoadPanelAsync()
    {
        if (_shutdown || _view is not null) return;
        Message.Text = "Opening Watch together…";
        Notice.Visibility = Visibility.Visible;
        Retry.Visibility = Visibility.Collapsed;
        var view = new WebView2
        {
            DefaultBackgroundColor = System.Drawing.Color.FromArgb(17, 21, 28),
            AllowExternalDrop = false,
            Visibility = Visibility.Hidden
        };
        _view = view;
        PanelHost.Children.Add(view);
        try
        {
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(App.DataRoot, "browser", "together"));
            if (view != _view) return;
            await view.EnsureCoreWebView2Async(env);
            if (view != _view) return;
            var core = view.CoreWebView2;
            var settings = core.Settings;
            settings.AreHostObjectsAllowed = false;
            settings.AreDefaultContextMenusEnabled = false;
            settings.AreDefaultScriptDialogsEnabled = false;
            settings.AreBrowserAcceleratorKeysEnabled = false;
            settings.AreDevToolsEnabled = false;
            settings.IsGeneralAutofillEnabled = false;
            settings.IsPasswordAutosaveEnabled = false;
            settings.IsStatusBarEnabled = false;
            settings.IsWebMessageEnabled = true;
            core.Profile.PreferredColorScheme = CoreWebView2PreferredColorScheme.Dark;

            core.NavigationStarting += (_, e) =>
            {
                if (e.Uri != Page || _loaded || e.IsRedirected) e.Cancel = true;
            };
            core.FrameNavigationStarting += (_, e) => e.Cancel = true;
            core.NewWindowRequested += (_, e) => e.Handled = true;
            core.LaunchingExternalUriScheme += (_, e) => e.Cancel = true;
            core.DownloadStarting += (_, e) => { e.Cancel = true; e.Handled = true; };
            core.PermissionRequested += (_, e) => e.State = CoreWebView2PermissionState.Deny;
            core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All, CoreWebView2WebResourceRequestSourceKinds.All);
            core.WebResourceRequested += ServeLocalAsset;
            core.WebMessageReceived += OnMessage;
            core.NavigationCompleted += (_, e) =>
            {
                if (view != _view || _loaded) return;
                if (!e.IsSuccess || core.Source != Page || e.HttpStatusCode != 200)
                {
                    ShowError("The local panel could not open. Try again or reinstall Frame.");
                    return;
                }
                _loaded = true;
                Notice.Visibility = Visibility.Collapsed;
                view.Visibility = Visibility.Visible;
                Post(new { section = _section });
            };
            core.ProcessFailed += (_, e) =>
            {
                if (view == _view && e.ProcessFailedKind is CoreWebView2ProcessFailedKind.BrowserProcessExited
                    or CoreWebView2ProcessFailedKind.RenderProcessExited or CoreWebView2ProcessFailedKind.RenderProcessUnresponsive)
                    ShowError("The local panel stopped responding. Reopen it to continue.");
            };
            core.Navigate(Page);
        }
        catch (Exception ex)
        {
            if (view != _view) return;
            App.Log(ex);
            ShowError("Watch together needs the Microsoft Edge WebView2 Runtime. Repair the runtime, then try again.");
        }
    }

    private static void ServeLocalAsset(object? sender, CoreWebView2WebResourceRequestedEventArgs e)
    {
        if (sender is not CoreWebView2 core) return;
        var type = e.Request.Uri switch
        {
            Page => "text/html",
            Origin + "together.css" => "text/css",
            Origin + "together.js" => "text/javascript",
            _ => null
        };
        if (type is not null && e.Request.Method == "GET" && typeof(TogetherWindow).Assembly
            .GetManifestResourceStream("Frame.Together.Web." + e.Request.Uri[Origin.Length..]) is { } stream)
        {
            e.Response = core.Environment.CreateWebResourceResponse(stream, 200, "OK",
                $"Content-Type: {type}; charset=utf-8\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nContent-Security-Policy: {Policy}");
        }
        else e.Response = core.Environment.CreateWebResourceResponse(null, 403, "Blocked", "Content-Type: text/plain");
    }

    private async void OnMessage(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        // Only the top-level WebView has this handler. Child frames and other WebViews have no bridge.
        if (sender is not CoreWebView2 core || core != _view?.CoreWebView2 || e.Source != Page || core.Source != Page) return;
        string? id = null;
        try
        {
            var payload = e.WebMessageAsJson;
            if (payload.Length > 262_144) return;
            using var json = JsonDocument.Parse(payload, new JsonDocumentOptions { MaxDepth = 16 });
            var root = json.RootElement;
            if (root.ValueKind != JsonValueKind.Object ||
                !root.TryGetProperty("id", out var key) || key.ValueKind != JsonValueKind.String ||
                key.GetString() is not { Length: > 0 and <= 64 } requestId ||
                !root.TryGetProperty("action", out var command) || command.ValueKind != JsonValueKind.String ||
                command.GetString() is not { Length: > 0 and <= 64 } action) return;
            id = requestId;
            root.TryGetProperty("args", out var args);
            // Leave the WebView callback before displaying a native modal picker or clipboard prompt.
            await Dispatcher.Yield(DispatcherPriority.Normal);
            if (_shutdown || core != _view?.CoreWebView2 || core.Source != Page) return;
            if (!IsVisible && action is not ("state" or "tools")) throw new OperationCanceledException();
            var result = await _handle(action, args);
            if (core == _view?.CoreWebView2) Post(new { id, result });
        }
        catch (Exception ex)
        {
            if (_shutdown || id is null || core != _view?.CoreWebView2) return;
            var error = ex switch
            {
                OperationCanceledException => "Cancelled.",
                ArgumentException or InvalidOperationException or InvalidDataException or TimeoutException => ex.Message,
                _ => "Frame could not complete that action. Please try again."
            };
            if (ex is not (ArgumentException or InvalidOperationException or OperationCanceledException)) App.Log(ex);
            Post(new { id, error });
        }
    }

    private void Post(object packet)
    {
        try
        {
            if (!_shutdown && _view?.CoreWebView2 is { Source: Page } core)
                core.PostWebMessageAsJson(JsonSerializer.Serialize(packet, Json));
        }
        catch (Exception ex) when (ex is COMException or InvalidOperationException)
        {
            if (!_shutdown) ShowError("The local panel stopped responding. Reopen it to continue.");
        }
    }

    private void ShowError(string message)
    {
        _loaded = false;
        if (_view is not null) _view.Visibility = Visibility.Hidden;
        Notice.Visibility = Retry.Visibility = Visibility.Visible;
        Message.Text = message;
    }

    private void DisposeView()
    {
        _loaded = false;
        if (_view is not { } old) return;
        _view = null;
        PanelHost.Children.Remove(old);
        old.Dispose();
    }

    private async void Retry_Click(object sender, RoutedEventArgs e) { DisposeView(); await LoadPanelAsync(); }
    private void Maximize_Click(object sender, RoutedEventArgs e) => WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized;
    private void Close_Click(object sender, RoutedEventArgs e) => Hide();
    private void Window_KeyDown(object sender, KeyEventArgs e)
    {
        // A live page handles Escape itself so an open dialog closes before the whole window.
        if (e.Key == Key.Escape && (!_loaded || _view?.IsKeyboardFocusWithin != true)) { Hide(); e.Handled = true; }
    }
    private void Window_Closing(object? sender, CancelEventArgs e) { if (!_shutdown) { e.Cancel = true; Hide(); } }
    internal void Shutdown() { _shutdown = true; DisposeView(); Close(); }
}

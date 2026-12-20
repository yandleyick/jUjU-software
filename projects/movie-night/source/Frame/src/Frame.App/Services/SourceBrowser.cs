using System.Text.Json;
using Frame.Core;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;
using System.Windows.Threading;

namespace Frame.App.Services;

public static class BrowserPolicy
{
    public static bool IsSource(Uri uri) => uri.Scheme == "https" && uri.Host.Equals("rutracker.org", StringComparison.OrdinalIgnoreCase) && uri.AbsolutePath.StartsWith("/forum/", StringComparison.Ordinal);
    public static bool IsDiscovery(Uri uri) => uri.Scheme == "https" && new[] { "www.google.com", "google.com", "consent.google.com", "www.imdb.com", "imdb.com", "m.imdb.com" }.Contains(uri.Host.ToLowerInvariant());
    public static bool IsLocal(Uri uri)
    {
        if (uri.IsLoopback || uri.Host.EndsWith(".local", StringComparison.OrdinalIgnoreCase) || !uri.Host.Contains('.')) return true;
        if (!System.Net.IPAddress.TryParse(uri.Host.Trim('[', ']'), out var ip)) return false;
        if (ip.IsIPv4MappedToIPv6) ip = ip.MapToIPv4();
        if (ip.AddressFamily == System.Net.Sockets.AddressFamily.InterNetworkV6) return ip.IsIPv6LinkLocal || ip.IsIPv6SiteLocal || ip.GetAddressBytes()[0] is 0xfc or 0xfd;
        var bytes = ip.GetAddressBytes(); return bytes[0] is 0 or 10 or 127 || bytes[0] == 169 && bytes[1] == 254 || bytes[0] == 172 && bytes[1] >= 16 && bytes[1] <= 31 || bytes[0] == 192 && bytes[1] == 168;
    }
    public static void Harden(CoreWebView2 core, Func<Uri, bool> allowNavigation)
    {
        core.Settings.AreHostObjectsAllowed = false; core.Settings.IsWebMessageEnabled = false;
        core.Settings.AreDevToolsEnabled = false; core.Settings.AreDefaultContextMenusEnabled = false;
        core.Settings.IsStatusBarEnabled = false;
        core.Profile.PreferredColorScheme = CoreWebView2PreferredColorScheme.Dark;
        core.NavigationStarting += (_, e) => { if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out var uri) || !allowNavigation(uri)) e.Cancel = true; };
        core.NewWindowRequested += (_, e) => { e.Handled = true; if (Uri.TryCreate(e.Uri, UriKind.Absolute, out var uri) && allowNavigation(uri)) core.Navigate(uri.AbsoluteUri); };
        core.PermissionRequested += (_, e) => e.State = CoreWebView2PermissionState.Deny;
        core.DownloadStarting += (_, e) => { e.Cancel = true; e.Handled = true; };
        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
        core.WebResourceRequested += (_, e) =>
        {
            if (Uri.TryCreate(e.Request.Uri, UriKind.Absolute, out var uri) && (uri.Scheme == "file" || (uri.Scheme is "http" or "https" && IsLocal(uri))))
                e.Response = core.Environment.CreateWebResourceResponse(null, 403, "Blocked", "Content-Type: text/plain");
        };
    }
}

public sealed class SourceBrowser(WebView2 view) : ISourceBrowser
{
    private readonly SemaphoreSlim _gate = new(1, 1);
    public async Task<string> GetHtmlAsync(Uri uri, CancellationToken ct = default)
    {
        if (!BrowserPolicy.IsSource(uri)) throw new SourceUnavailableException();
        await _gate.WaitAsync(ct);
        try
        {
            return await view.Dispatcher.InvokeAsync(async () =>
            {
                var core = view.CoreWebView2 ?? throw new SourceUnavailableException("The browser is still starting.");
                var done = new TaskCompletionSource<CoreWebView2NavigationCompletedEventArgs>(TaskCreationOptions.RunContinuationsAsynchronously);
                void Completed(object? sender, CoreWebView2NavigationCompletedEventArgs e) => done.TrySetResult(e);
                core.NavigationCompleted += Completed;
                try
                {
                    core.Navigate(uri.AbsoluteUri);
                    var result = await done.Task.WaitAsync(TimeSpan.FromSeconds(35), ct);
                    if (!BrowserPolicy.IsSource(new Uri(core.Source))) throw new SourceUnavailableException();
                    if (!result.IsSuccess && result.HttpStatusCode != 403) throw new SourceUnavailableException();
                    await Task.Delay(350, ct);
                    var html = JsonSerializer.Deserialize<string>(await core.ExecuteScriptAsync("document.documentElement.outerHTML")) ?? "";
                    if (result.HttpStatusCode == 403 || html.Contains("Just a moment", StringComparison.OrdinalIgnoreCase) || html.Contains("cf-chl-", StringComparison.OrdinalIgnoreCase)) throw new SourceSignInException("Open the source to continue.");
                    return html;
                }
                catch (TimeoutException) { throw new SourceUnavailableException(); }
                finally { core.NavigationCompleted -= Completed; }
            }).Task.Unwrap();
        }
        finally { _gate.Release(); }
    }
    public async Task<byte[]> GetBytesAsync(Uri uri, CancellationToken ct = default)
    {
        if (!BrowserPolicy.IsSource(uri) || uri.AbsolutePath != "/forum/dl.php") throw new SourceUnavailableException();
        await _gate.WaitAsync(ct);
        try
        {
            return await view.Dispatcher.InvokeAsync(async () =>
            {
                var core = view.CoreWebView2 ?? throw new SourceUnavailableException();
                if (!Uri.TryCreate(core.Source, UriKind.Absolute, out var current) || !BrowserPolicy.IsSource(current)) throw new SourceSignInException();
                var key = "__frame_" + Guid.NewGuid().ToString("N");
                var keyJson = JsonSerializer.Serialize(key);
                var urlJson = JsonSerializer.Serialize(uri.AbsoluteUri);
                var script = $$$"""
                    (async()=>{try{const r=await fetch({{{urlJson}}},{credentials:'include'}); const b=new Uint8Array(await r.arrayBuffer()); if(b.length>8000000)throw Error('size');let s=''; for(let i=0;i<b.length;i+=16384)s+=String.fromCharCode(...b.subarray(i,i+16384)); window[{{{keyJson}}}]={status:r.status,data:btoa(s)};}catch{window[{{{keyJson}}}]={status:0};}})();null;
                    """;
                await core.ExecuteScriptAsync(script);
                try
                {
                    for (var i = 0; i < 100; i++)
                    {
                        await Task.Delay(250, ct);
                        if (!BrowserPolicy.IsSource(new Uri(core.Source))) throw new SourceUnavailableException();
                        var raw = await core.ExecuteScriptAsync($"window[{keyJson}] || null");
                        if (raw is "null" or "{}") continue;
                        using var json = JsonDocument.Parse(raw);
                        if (!json.RootElement.TryGetProperty("status", out var status) || status.GetInt32() != 200) throw new SourceSignInException();
                        var bytes = Convert.FromBase64String(json.RootElement.GetProperty("data").GetString() ?? "");
                        if (bytes.Length == 0 || bytes[0] != (byte)'d') throw new SourceSignInException();
                        return bytes;
                    }
                    throw new SourceUnavailableException();
                }
                finally { if (BrowserPolicy.IsSource(new Uri(core.Source))) await core.ExecuteScriptAsync($"delete window[{keyJson}]"); }
            }).Task.Unwrap();
        }
        finally { _gate.Release(); }
    }
}

using System.Globalization;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows.Threading;
using Frame.Core;
using HtmlAgilityPack;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

namespace Frame.App.Services;

public sealed class SourceCatalogRateLimitException(TimeSpan retryAfter)
    : SourceUnavailableException("RuTracker is limiting catalog requests. Please try again later.")
{
    public TimeSpan RetryAfter { get; } = retryAfter;
}

/// <summary>Reads catalog pages in the current source session without navigating the shared browser.</summary>
public sealed class SourceCatalogBrowser(WebView2 view) : ISourceBrowser
{
    private readonly SemaphoreSlim slots = new(2);
    private readonly object cooldownLock = new();
    private DateTimeOffset retryAt;
    private static readonly TimeSpan Timeout = TimeSpan.FromSeconds(25);

    public async Task<string> GetHtmlAsync(Uri uri, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        if (!IsCatalogPage(uri)) throw new SourceUnavailableException("Unsupported catalog page.");
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(ct);
        deadline.CancelAfter(Timeout);
        var token = deadline.Token;
        try
        {
            await slots.WaitAsync(token).ConfigureAwait(false);
            try
            {
                lock (cooldownLock)
                {
                    var remaining = retryAt - DateTimeOffset.UtcNow;
                    if (remaining > TimeSpan.Zero) throw new SourceCatalogRateLimitException(remaining);
                }
                var read = view.Dispatcher.InvokeAsync(() => FetchAsync(uri, token), DispatcherPriority.Background, token);
                var html = await read.Task.Unwrap().WaitAsync(token).ConfigureAwait(false);
                return await Task.Run(() => CheckHtml(html), token).WaitAsync(token).ConfigureAwait(false);
            }
            finally { slots.Release(); }
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            throw new SourceUnavailableException("RuTracker took too long to return a catalog page.");
        }
        catch (Exception ex) when (ex is COMException or InvalidOperationException or JsonException)
        {
            throw new SourceUnavailableException("The source browser could not read this catalog page.");
        }
    }

    public Task<byte[]> GetBytesAsync(Uri uri, CancellationToken ct = default) => ct.IsCancellationRequested
        ? Task.FromCanceled<byte[]>(ct)
        : Task.FromException<byte[]>(new NotSupportedException("The catalog browser reads HTML only."));

    private static bool IsCatalogPage(Uri uri)
    {
        if (!uri.IsAbsoluteUri || !BrowserPolicy.IsSource(uri) || !uri.IsDefaultPort || uri.UserInfo.Length != 0 ||
            uri.Fragment.Length != 0 || uri.Query.Length is < 2 or > 4096) return false;
        var fields = System.Web.HttpUtility.ParseQueryString(uri.Query);
        if (fields.AllKeys.Any(key => key is null || fields.GetValues(key)?.Length != 1)) return false;
        static bool Digits(string? value) => value is { Length: > 0 and <= 12 } && value.All(char.IsAsciiDigit);
        return uri.AbsolutePath switch
        {
            "/forum/tracker.php" => fields.AllKeys.All(key => key is "nm" or "start") &&
                                    !string.IsNullOrWhiteSpace(fields["nm"]) && (fields["start"] is null || Digits(fields["start"])),
            "/forum/viewtopic.php" => fields.Count == 1 && Digits(fields["t"]),
            _ => false
        };
    }

    private async Task<string> FetchAsync(Uri uri, CancellationToken ct)
    {
        var core = view.CoreWebView2;
        if (core is null || !Uri.TryCreate(core.Source, UriKind.Absolute, out var current) ||
            !BrowserPolicy.IsSource(current) || !current.IsDefaultPort || current.UserInfo.Length != 0)
            throw new SourceUnavailableException("The source browser is still opening.");
        using var document = CancellationTokenSource.CreateLinkedTokenSource(ct);
        void Navigating(object? sender, CoreWebView2NavigationStartingEventArgs e) => document.Cancel();
        core.NavigationStarting += Navigating;
        string slot = JsonSerializer.Serialize("__frameCatalog_" + Guid.NewGuid().ToString("N"));
        bool done = false;
        try
        {
            var started = await core.ExecuteScriptAsync(StartRead.Replace("TARGET_URL", JsonSerializer.Serialize(uri.AbsoluteUri))
                .Replace("REQUEST_SLOT", slot)).WaitAsync(document.Token);
            if (started != "true") throw new SourceUnavailableException("The source page changed. Please try again.");
            while (true)
            {
                await Task.Delay(140, document.Token);
                string result = await core.ExecuteScriptAsync($$"""
                    (() => {
                        const task = window[{{slot}}];
                        if (!task) return {state:'gone'};
                        if (!task.result) return null;
                        delete window[{{slot}}];
                        return task.result;
                    })()
                    """).WaitAsync(document.Token);
                if (result is "null") continue;
                using var response = JsonDocument.Parse(result);
                var root = response.RootElement;
                if (!root.TryGetProperty("state", out var state)) throw new SourceUnavailableException();
                done = true;
                switch (state.GetString())
                {
                    case "ok": return root.GetProperty("html").GetString() ?? "";
                    case "auth": throw new SourceSignInException("Open RuTracker and confirm your sign-in.");
                    case "rate":
                        lock (cooldownLock)
                        {
                            var now = DateTimeOffset.UtcNow;
                            var next = RetryUntil(root.GetProperty("retry").GetString(), now);
                            if (next > retryAt) retryAt = next;
                            throw new SourceCatalogRateLimitException(retryAt - now);
                        }
                    case "large": throw new SourceUnavailableException("The catalog page was too large to read.");
                    case "gone": throw new SourceUnavailableException("The source page changed. Please try again.");
                    default: throw new SourceUnavailableException("RuTracker could not return the requested catalog page.");
                }
            }
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            throw new SourceUnavailableException("The source page changed. Please try again.");
        }
        finally
        {
            core.NavigationStarting -= Navigating;
            if (!done)
            {
                try
                {
                    await core.ExecuteScriptAsync($"if (location.origin === 'https://rutracker.org') {{ window[{slot}]?.abort(); delete window[{slot}]; }} void 0;")
                        .WaitAsync(TimeSpan.FromMilliseconds(400));
                }
                catch (Exception ex) when (ex is COMException or InvalidOperationException or TimeoutException or OperationCanceledException) { }
            }
        }
    }

    private static DateTimeOffset RetryUntil(string? header, DateTimeOffset now)
    {
        if (long.TryParse(header, NumberStyles.None, CultureInfo.InvariantCulture, out var seconds))
        {
            var rest = (DateTimeOffset.MaxValue - now).Ticks / TimeSpan.TicksPerSecond;
            return now.AddTicks(Math.Clamp(seconds, 1, rest) * TimeSpan.TicksPerSecond);
        }
        if (DateTimeOffset.TryParse(header, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var date) &&
            date > now) return date;
        return now.AddMinutes(1);
    }

    private static string CheckHtml(string html)
    {
        var document = new HtmlDocument();
        document.LoadHtml(html);
        var root = document.DocumentNode;
        if (root.SelectSingleNode("//input[@name='login_password' or @name='cap_sid']") is not null ||
            root.SelectSingleNode("//form[.//input[@type='password']]") is not null)
            throw new SourceSignInException("Sign in to RuTracker to check movie availability.");
        string title = (root.SelectSingleNode("//title")?.InnerText ?? "").Trim().ToLowerInvariant();
        if (title.StartsWith("вход") || title.StartsWith("авторизац") || title.StartsWith("login") || title.StartsWith("sign in"))
            throw new SourceSignInException("Sign in to RuTracker to check movie availability.");
        if (title.Contains("just a moment") || title.Contains("access denied") || title.Contains("checking your browser") ||
            title.Contains("forbidden") || string.IsNullOrWhiteSpace(html))
            throw new SourceUnavailableException("RuTracker is unavailable for catalog checks.");
        return html;
    }

    private const string StartRead = """
        (() => {
            if (location.origin !== 'https://rutracker.org' || !location.pathname.startsWith('/forum/')) return false;
            const slot = REQUEST_SLOT;
            const cancel = new AbortController();
            const abort = () => cancel.abort();
            const task = {abort, result:null};
            window[slot] = task;
            const limit = 6 * 1024 * 1024;
            const timer = setTimeout(abort, 23000);
            addEventListener('pagehide', abort, {once:true});
            async function read() {
                const response = await fetch(TARGET_URL, {
                    method:'GET', credentials:'same-origin', mode:'same-origin', redirect:'manual', cache:'no-store',
                    signal:cancel.signal, referrerPolicy:'same-origin', headers:{'Accept':'text/html,application/xhtml+xml'}
                });
                // A read that redirects must not follow the browser into an account action.
                if (response.type === 'opaqueredirect' || response.status === 401) return {state:'auth'};
                if (response.status === 429) return {state:'rate', retry:response.headers.get('Retry-After') || ''};
                if (!response.ok || !response.body) return {state:'unavailable'};
                const type = response.headers.get('Content-Type') || '';
                if (type && !/^\s*(?:text\/html|application\/xhtml\+xml)(?:\s*;|$)/i.test(type)) return {state:'unavailable'};
                if (Number(response.headers.get('Content-Length')) > limit) return {state:'large'};
                const reader = response.body.getReader();
                const chunks = [];
                let size = 0;
                for (;;) {
                    const chunk = await reader.read();
                    if (chunk.done) break;
                    size += chunk.value.byteLength;
                    if (size > limit) return {state:'large'};
                    chunks.push(chunk.value);
                }
                const bytes = new Uint8Array(size);
                let offset = 0;
                for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
                const charset = /(?:^|;)\s*charset\s*=\s*["']?\s*([a-z0-9._-]+)/i.exec(type)?.[1];
                const head = new TextDecoder('windows-1252').decode(bytes.subarray(0, 4096));
                const meta = /<meta\b[^>]{0,768}\bcharset\s*=\s*["']?\s*([a-z0-9._-]+)/i.exec(head)?.[1];
                const bom = bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf ? 'utf-8'
                          : bytes[0] === 0xff && bytes[1] === 0xfe ? 'utf-16le'
                          : bytes[0] === 0xfe && bytes[1] === 0xff ? 'utf-16be' : null;
                return {state:'ok', html:new TextDecoder(bom || charset || meta || 'windows-1251').decode(bytes)};
            }
            read().then(result => { task.result = result; }, () => { task.result = {state:'unavailable'}; })
                  .finally(() => {
                      clearTimeout(timer);
                      removeEventListener('pagehide', abort);
                      abort();
                  });
            return true;
        })()
        """;
}


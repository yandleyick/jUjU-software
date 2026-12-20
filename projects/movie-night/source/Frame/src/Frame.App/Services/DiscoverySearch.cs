using System.IO;
using System.Text.Json;
using Frame.Core;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

namespace Frame.App.Services;

internal sealed class DiscoverySearch(WebView2 view)
{
    public async Task<IReadOnlyList<GoogleMovieCard>> GetAsync(string query, Uri? requested, CancellationToken ct)
    {
        var uri = requested ?? new Uri("https://www.google.com/search?hl=en&gl=us&q=" + Uri.EscapeDataString(query));
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(TimeSpan.FromSeconds(6));
        try
        {
            var matches = await ReadBrowserAsync(uri, timeout.Token);
            if (matches.Count > 0) return matches;
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested) { }
        catch (Exception ex) when (!ct.IsCancellationRequested) { App.Log(ex); }
        ct.ThrowIfCancellationRequested();
        return await GooglePlayCatalog.GetCardsAsync(query, ct);
    }

    private async Task<IReadOnlyList<GoogleMovieCard>> ReadBrowserAsync(Uri uri, CancellationToken ct)
    {
        var core = view.CoreWebView2;
        var done = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        ulong? id = null;
        void Starting(object? sender, CoreWebView2NavigationStartingEventArgs e)
        {
            if (Uri.TryCreate(e.Uri, UriKind.Absolute, out var target) && target == uri) id = e.NavigationId;
        }
        void Completed(object? sender, CoreWebView2NavigationCompletedEventArgs e)
        {
            if (id == e.NavigationId) done.TrySetResult(e.IsSuccess);
        }
        core.NavigationStarting += Starting;
        core.NavigationCompleted += Completed;
        try
        {
            ct.ThrowIfCancellationRequested();
            core.Navigate(uri.AbsoluteUri);
            if (!await done.Task.WaitAsync(ct)) return [];
            for (int attempt = 0; attempt < 3; attempt++)
            {
                ct.ThrowIfCancellationRequested();
                if (!Uri.TryCreate(core.Source, UriKind.Absolute, out var current) ||
                    !BrowserPolicy.IsDiscovery(current) || current.AbsolutePath != uri.AbsolutePath ||
                    System.Web.HttpUtility.ParseQueryString(current.Query)["q"] != System.Web.HttpUtility.ParseQueryString(uri.Query)["q"]) return [];
                var raw = await core.ExecuteScriptAsync("document.documentElement.outerHTML").WaitAsync(ct);
                var html = JsonSerializer.Deserialize<string>(raw) ?? "";
                var dump = Array.IndexOf(App.Arguments, "--capture-google-html");
                if (dump >= 0 && dump + 1 < App.Arguments.Length) await File.WriteAllTextAsync(Path.GetFullPath(App.Arguments[dump + 1]), html, ct);
                var cards = await Task.Run<IReadOnlyList<GoogleMovieCard>>(() =>
                {
                    var list = GoogleCarouselParser.Parse(html, current);
                    if (list.Count > 0) return list;
                    var one = GoogleMovieParser.Parse(html, current);
                    return one is null ? [] : [new GoogleMovieCard(one, "", "", "")];
                }, ct);
                if (cards.Count > 0) return cards;
                if (attempt < 2) await Task.Delay(450, ct);
            }
            return [];
        }
        finally { core.NavigationStarting -= Starting; core.NavigationCompleted -= Completed; }
    }
}


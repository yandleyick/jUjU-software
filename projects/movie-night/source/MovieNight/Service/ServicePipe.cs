using System.Collections.Concurrent;
using System.Text.Json;
using Frame.Core;

namespace MovieNight;

internal sealed class ServicePipe : ISourceBrowser
{
    private static readonly JsonSerializerOptions Options = new(JsonSerializerDefaults.Web);
    private readonly SemaphoreSlim _slots = new(2);
    private readonly ConcurrentDictionary<string, TaskCompletionSource<string>> _requests = new();
    private readonly object _writeLock = new();
    public void Send(object message)
    {
        string line = JsonSerializer.Serialize(message, Options);
        lock (_writeLock) Console.WriteLine(line);
    }
    public void Receive(JsonElement message)
    {
        if (!message.TryGetProperty("fetchId", out var keyValue) || keyValue.ValueKind != JsonValueKind.String) return;
        var key = keyValue.GetString() ?? "";
        if (!_requests.TryRemove(key, out var source)) return;
        if (message.TryGetProperty("error", out var error) && error.ValueKind == JsonValueKind.String)
        {
            string text = error.GetString()!;
            source.TrySetException(text == "Sign in to RuTracker." ? new SourceSignInException(text) : new SourceUnavailableException(text));
        }
        else if (message.TryGetProperty("data", out var data) && data.ValueKind == JsonValueKind.String)
            source.TrySetResult(data.GetString() ?? "");
        else source.TrySetException(new SourceUnavailableException("The source returned an incomplete response."));
    }
    public Task<string> GetHtmlAsync(Uri uri, CancellationToken ct = default) => FetchAsync(uri, false, ct);
    public async Task<byte[]> GetBytesAsync(Uri uri, CancellationToken ct = default) =>
        Convert.FromBase64String(await FetchAsync(uri, true, ct));
    private async Task<string> FetchAsync(Uri uri, bool bytes, CancellationToken ct)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(TimeSpan.FromSeconds(38));
        await _slots.WaitAsync(timeout.Token);
        string id = Guid.NewGuid().ToString("N");
        try
        {
            var source = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
            _requests[id] = source;
            Send(new { fetchId = id, url = uri.AbsoluteUri, bytes });
            return await source.Task.WaitAsync(timeout.Token);
        }
        finally { _requests.TryRemove(id, out _); _slots.Release(); }
    }
}

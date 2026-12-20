using System.Diagnostics;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Frame.Core;

/// <summary>Controls the bundled macOS qBittorrent-nox 5.2.4 through its private loopback Web API.</summary>
public sealed class QBitDownloadEngine : IDownloadEngine
{
    private readonly string _executable;
    private readonly string _profile;
    private readonly SemaphoreSlim _lifetime = new(1);
    private readonly SemaphoreSlim _adds = new(1);
    private FileStream? _profileLock;
    private Process? _process;
    private HttpClient? _http;
    private volatile bool _ready;
    private bool _disposed;

    public QBitDownloadEngine(string executablePath, string profilePath)
    {
        _executable = Path.GetFullPath(executablePath);
        _profile = Path.GetFullPath(profilePath);
    }

    public async Task StartAsync(CancellationToken ct = default)
    {
        await _lifetime.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            ObjectDisposedException.ThrowIf(_disposed, this);
            if (_ready && _process is { HasExited: false }) return;
            ReleaseResources();
            if (!File.Exists(_executable)) throw new FileNotFoundException("movie night's download engine is missing.", _executable);
            Directory.CreateDirectory(_profile);
            if (!OperatingSystem.IsWindows())
                File.SetUnixFileMode(_profile, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
            try
            {
                _profileLock = new FileStream(Path.Combine(_profile, "movie-night-engine.lock"), FileMode.OpenOrCreate,
                    FileAccess.ReadWrite, FileShare.None);
            }
            catch (IOException ex)
            {
                throw new IOException("movie night could not open the download profile. Another copy may be using it.", ex);
            }

            int port;
            using (var reservation = new TcpListener(IPAddress.Loopback, 0))
            {
                reservation.Start();
                port = ((IPEndPoint)reservation.LocalEndpoint).Port;
            }
            var user = "mn-" + Convert.ToHexString(RandomNumberGenerator.GetBytes(8));
            var password = Convert.ToHexString(RandomNumberGenerator.GetBytes(32));
            WriteProfile(port, user, password);
            _process = StartSupervisedHelper();

            var address = new Uri($"http://127.0.0.1:{port}/");
            var client = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false })
            {
                BaseAddress = new Uri(address, "api/v2/"), Timeout = TimeSpan.FromSeconds(15)
            };
            _http = client;
            client.DefaultRequestHeaders.Referrer = address;
            client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Basic",
                Convert.ToBase64String(Encoding.ASCII.GetBytes(user + ":" + password)));
            // Verify the effective native settings before exposing a running engine.
            var timer = Stopwatch.StartNew();
            while (true)
            {
                ct.ThrowIfCancellationRequested();
                if (_process.HasExited) throw new IOException($"The download engine exited during startup ({_process.ExitCode}).");
                try
                {
                    var prefs = await ReadJsonAsync(client, "app/preferences", ct).ConfigureAwait(false);
                    if (prefs.GetProperty("web_ui_username").GetString() != user ||
                        prefs.GetProperty("web_ui_address").GetString() != "127.0.0.1" ||
                        prefs.GetProperty("bypass_local_auth").GetBoolean() ||
                        !prefs.GetProperty("queueing_enabled").GetBoolean() ||
                        prefs.GetProperty("max_active_downloads").GetInt32() != 2 ||
                        prefs.GetProperty("max_active_torrents").GetInt32() != 2 ||
                        prefs.GetProperty("max_active_uploads").GetInt32() != 0 ||
                        prefs.GetProperty("dont_count_slow_torrents").GetBoolean() ||
                        !prefs.GetProperty("max_ratio_enabled").GetBoolean() ||
                        prefs.GetProperty("max_ratio").GetDouble() != 0 ||
                        !prefs.GetProperty("max_seeding_time_enabled").GetBoolean() ||
                        prefs.GetProperty("max_seeding_time").GetInt32() != 0 ||
                        prefs.GetProperty("max_ratio_act").GetInt32() != 0)
                        throw new InvalidDataException("The download engine did not apply movie night's transfer settings.");
                    _ready = true;
                    break;
                }
                catch (HttpRequestException ex) when (ex.StatusCode == null && timer.Elapsed < TimeSpan.FromSeconds(30))
                {
                    await Task.Delay(160, ct).ConfigureAwait(false);
                }
            }
        }
        catch
        {
            try { await TerminateOwnedProcessAsync().ConfigureAwait(false); }
            finally { ReleaseResources(); }
            throw;
        }
        finally { _lifetime.Release(); }
    }

    private Process StartSupervisedHelper()
    {
        // The stdin pipe has exactly one writer, held by movie night. EOF reaches the watcher even on owner crash.
        // The shell receives paths as separate arguments. Its fixed program never interpolates user-supplied text.
        const string supervisor = """
            exec 3<&0
            "$@" </dev/null 3<&- >/dev/null 2>&1 &
            helper=$!
            ( IFS= read -r _ <&3; kill -TERM "$helper" 2>/dev/null || : ) &
            watcher=$!
            exec 3<&-
            wait "$helper"
            result=$?
            kill "$watcher" 2>/dev/null || :
            wait "$watcher" 2>/dev/null || :
            exit "$result"
            """;
        var start = new ProcessStartInfo("/bin/sh")
        {
            UseShellExecute = false, RedirectStandardInput = true,
            WorkingDirectory = Path.GetDirectoryName(_executable)!
        };
        start.ArgumentList.Add("-c");
        start.ArgumentList.Add(supervisor.Replace("\r\n", "\n", StringComparison.Ordinal));
        start.ArgumentList.Add("movie-night-download");
        start.ArgumentList.Add(_executable);
        start.ArgumentList.Add("--profile=" + _profile);
        start.ArgumentList.Add("--configuration=MovieNight");
        start.ArgumentList.Add("--confirm-legal-notice");
        return Process.Start(start) ?? throw new IOException("movie night could not start the download engine.");
    }

    private void WriteProfile(int port, string user, string password)
    {
        // Configuration is generated for this named profile. Resume records live in its separate data folder.
        var directory = Path.Combine(_profile, "qBittorrent_MovieNight", "config");
        Directory.CreateDirectory(directory);
        var salt = RandomNumberGenerator.GetBytes(16);
        var digest = Rfc2898DeriveBytes.Pbkdf2(password, salt, 100_000, HashAlgorithmName.SHA512, 64);
        var secret = Convert.ToBase64String(salt) + ":" + Convert.ToBase64String(digest);
        var configuration = $"""
            [Preferences]
            WebUI\Enabled=true
            WebUI\Address=127.0.0.1
            WebUI\Port={port}
            WebUI\UseUPnP=false
            WebUI\LocalHostAuth=true
            WebUI\Username={user}
            WebUI\Password_PBKDF2="@ByteArray({secret})"
            WebUI\CSRFProtection=true
            WebUI\HostHeaderValidation=true
            WebUI\ServerDomains=127.0.0.1
            WebUI\SecureCookie=false
            Connection\ResolvePeerCountries=false

            [FileLogger]
            Enabled=false

            [BitTorrent]
            Session\QueueingSystemEnabled=true
            Session\MaxActiveDownloads=2
            Session\MaxActiveTorrents=2
            Session\MaxActiveUploads=0
            Session\IgnoreSlowTorrentsForQueueing=false
            Session\GlobalMaxRatio=0
            Session\GlobalMaxSeedingMinutes=0
            Session\ShareLimitAction=Stop
            Session\AddTorrentStopped=true

            [Meta]
            MigrationVersion=8
            """;
        var config = Path.Combine(directory, "qBittorrent.ini");
        var temp = Path.Combine(directory, "movie-night-config.tmp");
        File.WriteAllText(temp, configuration + Environment.NewLine, new UTF8Encoding(false));
        File.Move(temp, config, true);
        // qBittorrent can prefer this intermediate INI after a power failure. Its content is fully generated above.
        File.Delete(Path.Combine(directory, "qBittorrent_new.ini"));
    }

    private HttpClient Client => _ready && _http is not null && _process is { HasExited: false }
        ? _http : throw new InvalidOperationException("The download engine is offline.");

    private static async Task<JsonElement> ReadJsonAsync(HttpClient client, string path, CancellationToken ct)
    {
        using var response = await client.GetAsync(path, ct).ConfigureAwait(false);
        response.EnsureSuccessStatusCode();
        using var doc = JsonDocument.Parse(await response.Content.ReadAsByteArrayAsync(ct).ConfigureAwait(false));
        return doc.RootElement.Clone();
    }

    public async Task<string> AddAsync(TorrentDescriptor descriptor, string savePath, CancellationToken ct = default)
    {
        var magnet = descriptor.Bytes == null;
        if (descriptor.Bytes is { Length: 0 } || (magnet &&
            (!Uri.TryCreate(descriptor.MagnetUri, UriKind.Absolute, out var uri) || uri.Scheme != "magnet" ||
                descriptor.MagnetUri!.Any(char.IsControl))))
            throw new ArgumentException("A release needs a torrent file or a magnet link.", nameof(descriptor));
        var folder = Path.GetFullPath(savePath);
        var sourceId = SHA256.HashData(descriptor.Bytes ?? Encoding.UTF8.GetBytes(descriptor.MagnetUri!));
        var tag = "mn-" + Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(
            folder + "|" + Convert.ToHexString(sourceId)))).ToLowerInvariant();
        await _adds.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            var client = Client;
            var existing = await ReadJsonAsync(client, "torrents/info?tag=" + tag, ct).ConfigureAwait(false);
            if (existing.GetArrayLength() != 0) return existing[0].GetProperty("hash").GetString()!;
            Directory.CreateDirectory(folder);
            using var form = new MultipartFormDataContent();
            form.Add(new StringContent(folder), "savepath");
            form.Add(new StringContent(tag), "tags");
            form.Add(new StringContent("false"), "autoTMM");
            form.Add(new StringContent("false"), "forced");
            form.Add(new StringContent("0"), "ratioLimit");
            form.Add(new StringContent("0"), "seedingTimeLimit");
            form.Add(new StringContent("Stop"), "shareLimitAction");
            // libtorrent's metadata-only phase is allowed to run. qBittorrent stops it before payload selection.
            form.Add(new StringContent(magnet ? "false" : "true"), "stopped");
            if (magnet)
            {
                form.Add(new StringContent("MetadataReceived"), "stopCondition");
                form.Add(new StringContent(descriptor.MagnetUri!), "urls");
            }
            else
            {
                var content = new ByteArrayContent(descriptor.Bytes!);
                content.Headers.ContentType = new MediaTypeHeaderValue("application/x-bittorrent");
                form.Add(content, "torrents", "release.torrent");
            }
            // Past this point a cancellation must not lose the ID of an accepted native operation.
            // Return it to the coordinator so it can persist the job and stop the transfer.
            ct.ThrowIfCancellationRequested();
            using var response = await client.PostAsync("torrents/add", form, CancellationToken.None).ConfigureAwait(false);
            if (response.StatusCode == HttpStatusCode.Conflict)
                throw new InvalidOperationException("This torrent is already in movie night's queue, or the engine rejected it.");
            response.EnsureSuccessStatusCode();
            using var json = JsonDocument.Parse(await response.Content.ReadAsByteArrayAsync().ConfigureAwait(false));
            var ids = json.RootElement.GetProperty("added_torrent_ids");
            if (ids.GetArrayLength() != 1) throw new IOException("The download engine did not add this release.");
            var hash = RequireHash(ids[0].GetString());
            var timer = Stopwatch.StartNew();
            while (timer.Elapsed < TimeSpan.FromSeconds(15))
            {
                var info = await ReadJsonAsync(client, "torrents/info?hashes=" + hash, CancellationToken.None).ConfigureAwait(false);
                if (info.GetArrayLength() > 0) return hash;
                await Task.Delay(100).ConfigureAwait(false);
            }
            throw new IOException("The release did not appear in the download engine.");
        }
        finally { _adds.Release(); }
    }

    private static string RequireHash(string? hash)
    {
        if (hash == null || (hash.Length != 40 && hash.Length != 64) || !hash.All(char.IsAsciiHexDigit))
            throw new ArgumentException("The torrent identifier is invalid.");
        return hash;
    }

    public async Task<IReadOnlyList<TorrentSnapshot>> GetSnapshotsAsync(CancellationToken ct = default)
    {
        var info = await ReadJsonAsync(Client, "torrents/info", ct).ConfigureAwait(false);
        return info.EnumerateArray().Select(Snapshot).ToArray();
    }

    private static TorrentSnapshot Snapshot(JsonElement torrent)
    {
        var state = torrent.GetProperty("state").GetString() ?? "unknown";
        var remaining = torrent.GetProperty("amount_left").GetInt64();
        var progress = torrent.GetProperty("progress").GetDouble();
        var complete = remaining == 0 && torrent.GetProperty("size").GetInt64() > 0 &&
            state is "stoppedUP" or "queuedUP" or "uploading" or "stalledUP" or "forcedUP";
        var eta = torrent.GetProperty("eta").GetInt64();
        return new TorrentSnapshot(RequireHash(torrent.GetProperty("hash").GetString()), state, progress,
            torrent.GetProperty("dlspeed").GetInt64(), remaining, eta >= 8_640_000 ? -1 : eta,
            torrent.GetProperty("content_path").GetString() ?? "", complete, state is "stoppedUP" or "stoppedDL");
    }

    public async Task<IReadOnlyList<TorrentFile>> GetFilesAsync(string hash, CancellationToken ct = default)
    {
        var files = await ReadJsonAsync(Client, "torrents/files?hash=" + RequireHash(hash), ct).ConfigureAwait(false);
        return files.EnumerateArray().Select(f => new TorrentFile(f.GetProperty("index").GetInt32(),
            f.GetProperty("name").GetString() ?? "", f.GetProperty("size").GetInt64(),
            f.GetProperty("progress").GetDouble())).ToArray();
    }

    public async Task SelectFilesAsync(string hash, IReadOnlyList<int> indexes, CancellationToken ct = default)
    {
        hash = RequireHash(hash);
        var chosen = indexes.ToHashSet();
        var filesPath = "torrents/files?hash=" + hash;
        var files = await ReadJsonAsync(Client, filesPath, ct).ConfigureAwait(false);
        var ids = files.EnumerateArray().Select(f => f.GetProperty("index").GetInt32()).ToHashSet();
        if (chosen.Count == 0 || !chosen.IsSubsetOf(ids))
            throw new ArgumentException("Select at least one valid file from the release.", nameof(indexes));
        // Only send changes, in bounded batches even for unusually large packs.
        foreach (var priority in new[] { 1, 0 })
        {
            var changed = files.EnumerateArray().Where(f =>
                chosen.Contains(f.GetProperty("index").GetInt32()) == (priority == 1) &&
                f.GetProperty("priority").GetInt32() != priority).Select(f => f.GetProperty("index").GetInt32());
            foreach (var batch in changed.Chunk(256))
                await CommandAsync("torrents/filePrio", new() { ["hash"] = hash, ["id"] = string.Join('|', batch),
                    ["priority"] = priority.ToString() }, ct).ConfigureAwait(false);
        }
        for (int attempt = 0; attempt < 25; attempt++)
        {
            var verified = await ReadJsonAsync(Client, filesPath, ct).ConfigureAwait(false);
            if (verified.GetArrayLength() == ids.Count && verified.EnumerateArray().All(f =>
                (f.GetProperty("priority").GetInt32() > 0) == chosen.Contains(f.GetProperty("index").GetInt32())))
                return;
            await Task.Delay(120, ct).ConfigureAwait(false);
        }
        throw new IOException("The download engine did not confirm the file selection.");
    }

    public async Task ResumeAsync(string hash, CancellationToken ct = default)
    {
        hash = RequireHash(hash);
        var info = await ReadJsonAsync(Client, "torrents/info?hashes=" + hash, ct).ConfigureAwait(false);
        if (info.GetArrayLength() == 0) throw new InvalidOperationException("This release is no longer in the queue.");
        if (Snapshot(info[0]).IsComplete) return;
        await CommandAsync("torrents/start", new() { ["hashes"] = hash }, ct).ConfigureAwait(false);
    }

    public Task StopAsync(string hash, CancellationToken ct = default) =>
        CommandAsync("torrents/stop", new() { ["hashes"] = RequireHash(hash) }, ct);

    public Task RemoveAsync(string hash, bool deleteFiles, CancellationToken ct = default) =>
        CommandAsync("torrents/delete", new() { ["hashes"] = RequireHash(hash),
            ["deleteFiles"] = deleteFiles ? "true" : "false" }, ct);

    private async Task CommandAsync(string path, Dictionary<string, string> parameters, CancellationToken ct)
    {
        using var form = new FormUrlEncodedContent(parameters);
        using var response = await Client.PostAsync(path, form, ct).ConfigureAwait(false);
        response.EnsureSuccessStatusCode();
    }

    public async Task ShutdownAsync(CancellationToken ct = default)
    {
        await _lifetime.WaitAsync(ct).ConfigureAwait(false);
        try { await ShutdownCoreAsync(ct).ConfigureAwait(false); }
        finally { _lifetime.Release(); }
    }

    private async Task ShutdownCoreAsync(CancellationToken ct)
    {
        _ready = false;
        try
        {
            if (_process is { HasExited: false } && _http != null)
            {
                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(ct);
                deadline.CancelAfter(TimeSpan.FromSeconds(15));
                try
                {
                    try
                    {
                        using var body = new FormUrlEncodedContent([]);
                        using var response = await _http.PostAsync("app/shutdown", body, deadline.Token).ConfigureAwait(false);
                        response.EnsureSuccessStatusCode();
                    }
                    catch (HttpRequestException) { /* The API can disconnect while the child flushes resume data. */ }
                    await _process.WaitForExitAsync(deadline.Token).ConfigureAwait(false);
                }
                catch (OperationCanceledException) when (!ct.IsCancellationRequested) { }
            }
        }
        finally
        {
            try { await TerminateOwnedProcessAsync().ConfigureAwait(false); }
            finally { ReleaseResources(); }
        }
    }

    private async Task TerminateOwnedProcessAsync()
    {
        if (_process is not { HasExited: false } child) return;
        child.StandardInput.Close();
        using var grace = new CancellationTokenSource(TimeSpan.FromSeconds(8));
        try { await child.WaitForExitAsync(grace.Token).ConfigureAwait(false); return; }
        catch (OperationCanceledException) when (grace.IsCancellationRequested) { }
        try { child.Kill(entireProcessTree: true); }
        catch (InvalidOperationException) when (child.HasExited) { }
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        await child.WaitForExitAsync(deadline.Token).ConfigureAwait(false);
    }

    private void ReleaseResources()
    {
        _ready = false;
        _http?.Dispose();
        _http = null;
        _process?.Dispose();
        _process = null;
        _profileLock?.Dispose();
        _profileLock = null;
    }

    public async ValueTask DisposeAsync()
    {
        await _lifetime.WaitAsync().ConfigureAwait(false);
        try
        {
            _disposed = true;
            await ShutdownCoreAsync(CancellationToken.None).ConfigureAwait(false);
        }
        finally { _lifetime.Release(); }
    }
}

using System;
using System.Buffers.Binary;
using System.IO;
using System.Net.Http;
using System.Net.Http.Json;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace Frame.Together;

internal sealed record Person(string Id, string Device, string Name, string Code, string? Discord);
internal sealed record Friend(string Id, string Name, string Status, string? Discord, string? DiscordId);
internal sealed record Invitation(string Id, string Host, string Name, string Title, string Media, double Duration, int Joined);
internal sealed record Device(string Id, string Platform, long Seen);
internal sealed record Roster(Person Me, Friend[] Friends, Invitation[] Invites, Device[] Devices);
internal sealed record Seat(string Id, string Name, int Joined, int Ready, int Online);
internal sealed record RoomSample(string Id, string Name, string Title, string Media, double Duration,
    double Position, bool Paused, long Seq, long Age);
internal sealed class RelayError(int status, string message) : InvalidOperationException(message)
{
    public int Status { get; } = status;
}

internal sealed class WatchStorage : IDisposable
{
    public const string Origin = "https://frame-movie-night.jpodjuju.chatgpt.site/";
    private readonly HttpClient _http;
    private readonly string _folder;
    private string KeyFile => Path.Combine(_folder, "device.key");
    private string CacheFile => Path.Combine(_folder, "friends.json");

    public WatchStorage(string root)
    {
        var server = new Uri(Origin);
        var folder = "Together";
        // Local tests cannot use a real profile or redirect a real credential.
        if (Uri.TryCreate(Environment.GetEnvironmentVariable("FRAME_TEST_RELAY"), UriKind.Absolute, out var test)
            && test.Scheme == "http" && test.Host == "127.0.0.1" && test.Port > 1024 && test.UserInfo.Length == 0)
        {
            server = new Uri($"http://127.0.0.1:{test.Port}/");
            folder = "Together.test." + test.Port;
        }
        _folder = Path.Combine(root, folder);
        _http = new HttpClient(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false })
        {
            BaseAddress = new Uri(server, "api/v1/"), Timeout = TimeSpan.FromSeconds(9),
            MaxResponseContentBufferSize = 512 * 1024
        };
        _http.DefaultRequestHeaders.UserAgent.ParseAdd("FrameMovieNight/1.0");
    }

    public async Task<T> Post<T>(string action, object payload, string? key, CancellationToken ct)
    {
        using var req = new HttpRequestMessage(HttpMethod.Post, action) { Content = JsonContent.Create(payload) };
        if (key is not null) req.Headers.Add("X-Frame-Key", key);
        using var res = await _http.SendAsync(req, ct).ConfigureAwait(false);
        if (!res.IsSuccessStatusCode)
        {
            string message = "Can’t reach Movie Night. Check your connection and try again.";
            try
            {
                var failure = await res.Content.ReadFromJsonAsync<JsonElement>(ct).ConfigureAwait(false);
                if (failure.TryGetProperty("error", out var e) && e.GetString() is { Length: > 0 and < 240 } text)
                    message = text;
            }
            catch (Exception ex) when (ex is JsonException or InvalidOperationException or NotSupportedException) { }
            throw new RelayError((int)res.StatusCode, message);
        }
        return await res.Content.ReadFromJsonAsync<T>(ct).ConfigureAwait(false)
            ?? throw new InvalidOperationException("The relay didn’t return a response.");
    }
    public void Dispose() => _http.Dispose();

    public string? ReadKey()
    {
        if (!File.Exists(KeyFile)) return null;
        var bytes = File.ReadAllBytes(KeyFile);
        var key = Encoding.ASCII.GetString(OperatingSystem.IsWindows() ? Protect(bytes, false) : bytes);
        if (key.Length != 43) throw new InvalidDataException();
        return key;
    }
    public Roster? ReadCache()
    {
        if (!File.Exists(CacheFile)) return null;
        return JsonSerializer.Deserialize<Roster>(File.ReadAllBytes(CacheFile));
    }
    public void SaveKey(string key)
    {
        var bytes = Encoding.ASCII.GetBytes(key);
        Write(KeyFile, OperatingSystem.IsWindows() ? Protect(bytes, true) : bytes);
    }
    public void SaveCache(Roster roster)
    {
        // Pending invitations, device lists and playing history do not belong in an offline address book.
        var bytes = JsonSerializer.SerializeToUtf8Bytes(roster with { Invites = [], Devices = [] });
        if (!File.Exists(CacheFile) || !bytes.AsSpan().SequenceEqual(File.ReadAllBytes(CacheFile))) Write(CacheFile, bytes);
    }
    public void Clear()
    {
        File.Delete(KeyFile);
        File.Delete(CacheFile);
    }
    private void Write(string path, byte[] data)
    {
        if (OperatingSystem.IsWindows()) Directory.CreateDirectory(_folder);
        else Directory.CreateDirectory(_folder, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
        string temp = Path.Combine(_folder, Guid.NewGuid().ToString("N") + ".tmp");
        try
        {
            var opts = new FileStreamOptions { Mode = FileMode.CreateNew, Access = FileAccess.Write, Share = FileShare.None };
            if (!OperatingSystem.IsWindows()) opts.UnixCreateMode = UnixFileMode.UserRead | UnixFileMode.UserWrite;
            using (var stream = new FileStream(temp, opts)) { stream.Write(data); stream.Flush(true); }
            File.Move(temp, path, true);
        }
        finally { File.Delete(temp); }
    }

    // Windows DPAPI protects device access for the current Windows account.
    [StructLayout(LayoutKind.Sequential)]
    private struct Blob { public int Length; public IntPtr Pointer; }
    [DllImport("crypt32.dll", SetLastError=true)]
    private static extern bool CryptProtectData(ref Blob data, IntPtr description, IntPtr entropy,
        IntPtr reserved, IntPtr prompt, int flags, out Blob result);
    [DllImport("crypt32.dll", SetLastError=true)]
    private static extern bool CryptUnprotectData(ref Blob data, IntPtr description, IntPtr entropy,
        IntPtr reserved, IntPtr prompt, int flags, out Blob result);
    [DllImport("kernel32.dll")] private static extern IntPtr LocalFree(IntPtr data);
    private static byte[] Protect(byte[] data, bool protect)
    {
        var pin = GCHandle.Alloc(data, GCHandleType.Pinned);
        var input = new Blob { Length = data.Length, Pointer = pin.AddrOfPinnedObject() };
        Blob output = default;
        try
        {
            var ok = protect ? CryptProtectData(ref input, 0,0,0,0,1,out output)
                             : CryptUnprotectData(ref input, 0,0,0,0,1,out output);
            if (!ok) throw new CryptographicException("Windows could not open the private Movie Night profile.");
            var bytes = new byte[output.Length]; Marshal.Copy(output.Pointer, bytes, 0, bytes.Length);
            return bytes;
        }
        finally { pin.Free(); if (output.Pointer != IntPtr.Zero) LocalFree(output.Pointer); }
    }

    // Fast identification for large local media, not a file-integrity check. No file paths or bytes leave this device.
    internal static string MediaId(string path, string? youtubeId)
    {
        if (youtubeId?.Length == 11 && YouTubeImporter.TryGetId(youtubeId, out var id)) return "yt:" + id;
        using var f = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
        var length = f.Length;
        if (length == 0) throw new InvalidDataException();
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> size = stackalloc byte[8];
        BinaryPrimitives.WriteInt64LittleEndian(size, length);
        hash.AppendData(size);
        var block = new byte[(int)Math.Min(65536, length)];
        foreach (var offset in new[] { 0L, (length-block.Length)/2, length-block.Length })
        {
            f.Position = offset;
            f.ReadExactly(block);
            hash.AppendData(block);
        }
        if (length != f.Length) throw new IOException();
        return "file:" + Convert.ToHexStringLower(hash.GetHashAndReset());
    }
}

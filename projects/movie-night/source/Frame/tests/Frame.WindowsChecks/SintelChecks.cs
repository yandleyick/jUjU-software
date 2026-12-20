using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using Frame.App;
using Frame.App.Playback;
using Frame.Together;
using Microsoft.Web.WebView2.Wpf;

internal sealed partial class WindowsChecks
{
    // Optional opt-in test. Both apps import the same public Blender Foundation trailer
    // independently. The Mac service runs on .NET here, with a second muted mpv decoder
    // standing in for the Cocoa video view. It does not validate the Mac renderer.
    private static async partial Task CheckSintel(MainWindow window, string sidecar)
    {
        const string id = "HOfdboHvshg";
        const string link = "https://www.youtube.com/watch?v=" + id;
        if (Path.GetFileName(sidecar) != "movie-night-service.dll" || !File.Exists(sidecar))
            throw new ArgumentException("Pass a trusted build of movie-night-service.dll.");
        var local = window.Watch!;
        var root = Path.Combine(scratch, "Sintel");
        var movies = Directory.CreateDirectory(Path.Combine(root, "Windows")).FullName;
        var other = Directory.CreateDirectory(Path.Combine(root, "Mac")).FullName;
        var support = Directory.CreateDirectory(Path.Combine(root, "support-" + Guid.NewGuid().ToString("N"))).FullName;
        local.SetMoviesDirectory(movies);
        var panel = window.OwnedWindows.OfType<TogetherWindow>().Single();
        var web = panel.PanelHost.Children.OfType<WebView2>().Single().CoreWebView2;
        Click(window.YouTubeTab);
        await WaitPage(web, "document.querySelector('#video')", "YouTube form ready for a public import");
        await web.ExecuteScriptAsync("document.querySelector('#video').value='" + link + "';document.querySelector('#video').form.requestSubmit()");
        var timer = Stopwatch.StartNew();
        bool captured = false;
        while (panel.IsVisible)
        {
            if (timer.Elapsed.TotalMinutes > 4) throw new TimeoutException("Windows trailer import");
            var message = await web.ExecuteScriptAsync("document.querySelector('#ytError:not([hidden])')?.textContent||''");
            if (message != "\"\"") throw new InvalidOperationException("Windows import failed " + message);
            if (!captured && await web.ExecuteScriptAsync("!!document.querySelector('#transfer:not([hidden])')") == "true")
            {
                captured = true;
                await CapturePanel(web, "sintel-import");
            }
            await Task.Delay(200);
        }
        var player = window.Player;
        await Wait(() => player.LoadedPath.StartsWith(movies, StringComparison.OrdinalIgnoreCase) && player.IsReady &&
            !player.IsPaused && player.PositionSeconds > .25 && player.AudioTracks.Count != 0,
            "public YouTube trailer opens with video and audio in FRAME", () => player.ErrorMessage);
        Click(window.PlayPauseButton);
        await Wait(() => player.IsPaused, "Windows host pauses the trailer");
        player.Seek(6.25);
        await Wait(() => Math.Abs(player.PositionSeconds - 6.25) < .09, "Windows host selects a trailer cue");
        Console.WriteLine($"FRAME media {new FileInfo(player.LoadedPath).Length} bytes, {player.DurationSeconds:F3} seconds");

        var options = new JsonSerializerOptions(JsonSerializerDefaults.Web);
        async Task<JsonElement> Host(string action, object? args = null) => JsonSerializer.SerializeToElement(
            await local.HandleAsync(action, JsonSerializer.SerializeToElement(args ?? new { })), options);
        using var process = new Process
        {
            StartInfo = new ProcessStartInfo("dotnet")
            {
                WorkingDirectory = root,
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true,
                StandardInputEncoding = new UTF8Encoding(false), StandardOutputEncoding = new UTF8Encoding(false),
                ArgumentList = { Path.GetFullPath(sidecar), support, other, Path.Combine(root, "no-engine") }
            }
        };
        process.Start();
        int serial = 0;
        async Task<JsonElement> Call(string method, object? data = null)
        {
            var key = (++serial).ToString();
            await process.StandardInput.WriteLineAsync(JsonSerializer.Serialize(new { id = key, method, @params = data ?? new { } }));
            await process.StandardInput.FlushAsync();
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(method == "together" ? 240 : 12));
            while (await process.StandardOutput.ReadLineAsync(timeout.Token) is { } line)
            {
                using var reply = JsonDocument.Parse(line);
                var packet = reply.RootElement;
                if (packet.TryGetProperty("eventName", out _)) continue;
                if (packet.GetProperty("id").GetString() != key) throw new InvalidOperationException("Unexpected service reply.");
                if (packet.TryGetProperty("error", out var error)) throw new InvalidOperationException("Mac service " + error.GetString());
                return packet.GetProperty("result").Clone();
            }
            throw new InvalidOperationException("Mac service closed unexpectedly.");
        }
        Task<JsonElement> Mac(string action, object? args = null) => Call("together", new { action, args = args ?? new { } });
        var guest = new MpvVideoHost { Volume = 0 };
        var viewer = new Window
        {
            Content = guest, Width = 640, Height = 360, WindowStartupLocation = WindowStartupLocation.Manual,
            Left = SystemParameters.VirtualScreenLeft - 5000, Top = SystemParameters.VirtualScreenTop - 4500,
            ShowInTaskbar = false, ShowActivated = false
        };
        try
        {
            await Mac("register", new { name = "Mac viewer" });
            var me = (await Host("state")).GetProperty("me");
            var macUser = (await Mac("state")).GetProperty("value").GetProperty("me");
            var person = macUser.GetProperty("id").GetString();
            await Mac("request", new { code = me.GetProperty("code").GetString() });
            await Host("refresh");
            await Host("accept", new { person });
            await Mac("refresh");
            Check((await Mac("state")).GetProperty("value").GetProperty("friends").GetArrayLength() == 1,
                "Windows and Mac service profiles are friends");
            var imported = await Mac("import", new { url = link });
            Check(imported.GetProperty("kind").GetString() == "imported", "Mac service imports the same video independently");
            var itemId = imported.GetProperty("id").GetString();
            var video = await Call("play", new { id = itemId });
            var path = video.GetProperty("path").GetString()!;
            Check(path.StartsWith(other, StringComparison.OrdinalIgnoreCase) && File.Exists(path),
                "Mac service resolves a distinct local movie");
            var session = Guid.NewGuid().ToString();
            await Call("watchMedia", new { session, id = itemId });
            viewer.Show();
            guest.Load(path, localMedia: true);
            await Wait(() => guest.IsReady && guest.CanPlay && guest.IsPaused && guest.DurationSeconds > 20,
                "second native decoder ready for Mac service samples", () => guest.ErrorMessage);
            Console.WriteLine($"Mac service media {new FileInfo(path).Length} bytes, {guest.DurationSeconds:F3} seconds");
            await Host("host");
            await Host("invite", new { person });
            var room = (await Host("state")).GetProperty("room");
            Check(room.GetProperty("youtube").GetString() == id, "room identifies the canonical YouTube ID");
            await Mac("join", new { room = room.GetProperty("id").GetString() });
            async Task Follow(Func<bool> condition, string label)
            {
                var timeout = Stopwatch.StartNew();
                while (timeout.Elapsed.TotalSeconds < 15)
                {
                    var sample = await Call("watchTick", new
                    {
                        session, position = guest.PositionSeconds, duration = guest.DurationSeconds,
                        paused = guest.IsPaused, ready = guest.IsReady && guest.CanPlay && !guest.IsBuffering
                    });
                    if (sample.TryGetProperty("seek", out var seek) && seek.ValueKind == JsonValueKind.Number) guest.Seek(seek.GetDouble());
                    if (sample.TryGetProperty("pause", out var pause))
                    {
                        if (pause.ValueKind == JsonValueKind.True) guest.Pause();
                        else if (pause.ValueKind == JsonValueKind.False) guest.Play();
                    }
                    if (condition())
                    {
                        Check(true, label);
                        Console.WriteLine($"Host {player.PositionSeconds:F3}s / guest {guest.PositionSeconds:F3}s");
                        return;
                    }
                    await Task.Delay(180);
                }
                throw new TimeoutException(label);
            }
            double Difference() => Math.Abs(player.PositionSeconds - guest.PositionSeconds);
            await Follow(() => guest.IsPaused && Difference() < .15, "Mac service guest finds the Windows trailer cue");
            Click(window.PlayPauseButton);
            await Follow(() => !guest.IsPaused && !player.IsPaused && guest.PositionSeconds > 8 && Difference() < .35,
                "paired trailer playback advances in sync");
            player.Seek(20.5);
            await Follow(() => guest.PositionSeconds > 20 && !guest.IsPaused && Difference() < .38, "paired trailer seek follows");
            Click(window.PlayPauseButton);
            await Follow(() => guest.IsPaused && player.IsPaused && Difference() < .2, "paired trailer pause follows");
            Click(window.PlayerTogetherButton);
            await WaitPage(web, "document.querySelector('button[data-act=shareRoom]') && document.querySelector('main').innerText.includes('Mac viewer')",
                "Windows room lists Mac viewer");
            await CapturePanel(web, "sintel-host");
            Click(window.LeaveRoomButton);
            await Follow(() => !local.Badge.InRoom, "native leave ends the trailer room");
        }
        finally
        {
            guest.Dispose();
            viewer.Close();
            if (!process.HasExited)
            {
                // Shutdown has no reply. The service closes its input loop immediately.
                try { await process.StandardInput.WriteLineAsync("{\"id\":\"quit\",\"method\":\"shutdown\",\"params\":{}}"); }
                catch (IOException) { }
                process.StandardInput.Close();
                await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(12));
            }
        }
    }
}

using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Windows.Threading;
using Frame.App;
using Frame.Together;
using Microsoft.Web.WebView2.Wpf;

internal sealed partial class WindowsChecks
{
    private static async partial Task CheckRooms(MainWindow window, string relay)
    {
        if (Environment.GetEnvironmentVariable("FRAME_TEST_RELAY") != relay) throw new InvalidOperationException("Local relay required.");
        var local = window.Watch ?? throw new InvalidOperationException("No local watch profile.");
        await using var peer = new WatchHub(Path.Combine(scratch, "peer-" + Guid.NewGuid().ToString("N")), scratch);
        static async Task<JsonElement> Call(WatchHub hub, string action, object? args = null)
        {
            var options = new JsonSerializerOptions(JsonSerializerDefaults.Web);
            return JsonSerializer.SerializeToElement(await hub.HandleAsync(action, JsonSerializer.SerializeToElement(args ?? new { })), options);
        }
        static async Task<JsonElement> Until(WatchHub hub, Func<JsonElement, bool> match, string test)
        {
            var clock = Stopwatch.StartNew();
            while (clock.Elapsed.TotalSeconds < 24)
            {
                var state = await Call(hub, "state");
                if (match(state)) { Check(true, test); return state; }
                await Task.Delay(250);
            }
            throw new TimeoutException(test);
        }
        var panel = window.OwnedWindows.OfType<TogetherWindow>().SingleOrDefault();
        var browser = panel?.PanelHost.Children.OfType<WebView2>().Single().CoreWebView2;
        if (browser is null) await Call(local, "register", new { name = "Frame guest" });
        else
        {
            Click(window.FriendsTab);
            await WaitPage(browser, "document.querySelector('#name')", "registration form available");
            await browser.ExecuteScriptAsync("document.querySelector('#name').value='Windows viewer';document.querySelector('#name').form.requestSubmit()");
            await WaitPage(browser, "document.querySelector('#surface button[data-act=add]')", "registration from the native panel");
        }
        await Call(peer, "register", new { name = "Frame host" });
        var peerIdentity = (await Call(peer, "state")).GetProperty("me");
        var localIdentity = (await Call(local, "state")).GetProperty("me");
        var localId = localIdentity.GetProperty("id").GetString();
        if (browser is null) await Call(local, "request", new { code = peerIdentity.GetProperty("code").GetString() });
        else
        {
            var code = JsonSerializer.Serialize(peerIdentity.GetProperty("code").GetString());
            await browser.ExecuteScriptAsync("document.querySelector('#surface button[data-act=add]').click()");
            await WaitPage(browser, "document.querySelector('#formField')", "add friend dialog");
            await browser.ExecuteScriptAsync($"document.querySelector('#formField').value={code};document.querySelector('#formField').form.requestSubmit()");
            await WaitPage(browser, "!document.querySelector('#modal').open", "friend request sent from native panel");
        }
        await Call(peer, "accept", new { person = localId });
        await Until(local, x => x.GetProperty("friends").GetArrayLength() == 1 &&
            x.GetProperty("friends")[0].GetProperty("status").GetString() == "friend", "friend request accepted");
        window.OpenLocal(Path.Combine(scratch, "different.mp4"));
        await Wait(() => window.Player.IsReady && !window.Player.IsPaused, "unrelated movie initially playing");
        peer.SetMedia(Path.Combine(scratch, "other name.mp4"), "Host fixture");
        double position = 3.375;
        bool paused = true;
        var clock = Stopwatch.StartNew();
        var timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(180) };
        timer.Tick += (_, _) =>
        {
            if (!paused) position += clock.Elapsed.TotalSeconds;
            clock.Restart();
            var tick = peer.Tick(position, 45, paused, true);
            if (tick.Seek is { } seek) position = seek;
            if (tick.Pause is { } pause) paused = pause;
        };
        timer.Start();
        try
        {
            await Until(peer, x => x.GetProperty("media").GetProperty("ready").GetBoolean(), "host media ready");
            await Call(peer, "host");
            await Call(peer, "invite", new { person = localId });
            var invited = await Until(local, x => x.GetProperty("invites").GetArrayLength() == 1, "local invitation received");
            await Wait(() => window.InviteBadge.IsVisible, "invitation badge visible in native header");
            if (browser is null) await Call(local, "join", new { room = invited.GetProperty("invites")[0].GetProperty("id").GetString() });
            else
            {
                await WaitPage(browser, "document.querySelector('button[data-act=join]')", "join button on native invitation");
                await CapturePanel(browser, "invited-friends");
                await browser.ExecuteScriptAsync("document.querySelector('button[data-act=join]').click()");
                await WaitPage(browser, "document.querySelector('button[data-act=end]')", "room opened by the invitation");
            }
            await Wait(() => local.Badge.Guest && window.Player.IsPaused && !window.PlayPauseButton.IsEnabled &&
                !window.SeekSlider.IsEnabled && window.ResyncButton.IsVisible && window.VolumeSlider.IsEnabled, "wrong movie paused and guest timing locked");
            Capture(window, "wrong-media");
            if (browser is not null) await CapturePanel(browser, "unmatched-room");
            window.OpenLocal(Path.Combine(scratch, "test.mp4"));
            await Wait(() => window.Player.IsReady && window.Player.IsPaused && Math.Abs(window.Player.PositionSeconds - position) < .35,
                "matching renamed copy seeks to host");
            paused = false;
            await Wait(() => !window.Player.IsPaused && window.Player.PositionSeconds > 4, "guest follows host play");
            position = 22.25;
            await Wait(() => Math.Abs(window.Player.PositionSeconds - position) < .6, "guest follows a large host seek");
            paused = true;
            await Wait(() => window.Player.IsPaused && Math.Abs(window.Player.PositionSeconds - position) < .5, "guest follows host pause");
            position = 10.125;
            Click(window.ResyncButton);
            await Wait(() => Math.Abs(window.Player.PositionSeconds - position) < .35, "native resync to paused host");
            Capture(window, "joined");
            if (browser is not null)
            {
                await WaitPage(browser, "document.querySelector('button[data-act=resync]')", "ready guest controls in the room panel");
                await CapturePanel(browser, "guest-room");
            }
            paused = false;
            await Wait(() => !window.Player.IsPaused, "resume before removal");
            await Call(peer, "kick", new { person = localId });
            await Wait(() => !local.Badge.InRoom && window.Player.IsPaused && window.PlayPauseButton.IsEnabled,
                "removal pauses and restores local controls");

            await Call(peer, "leave");
            window.Player.Seek(15.5);
            await Wait(() => Math.Abs(window.Player.PositionSeconds - 15.5) < .08, "host chooses start position");
            await Until(local, state =>
            {
                var media = state.GetProperty("media");
                return media.GetProperty("ready").GetBoolean() && media.GetProperty("paused").GetBoolean()
                    && Math.Abs(media.GetProperty("position").GetDouble() - 15.5) < .1;
            }, "native host media ready");
            if (browser is null)
            {
                await Call(local, "host");
                await Call(local, "invite", new { person = peerIdentity.GetProperty("id").GetString() });
            }
            else
            {
                await WaitPage(browser, "document.querySelector('button[data-act=host]:not(:disabled)')", "host button unlocked for local video");
                await browser.ExecuteScriptAsync("document.querySelector('button[data-act=host]').click()");
                await WaitPage(browser, "document.querySelector('button[data-act=end]') && document.querySelector('button[data-act=invite]')",
                    "invitation controls in hosted room");
                await browser.ExecuteScriptAsync("document.querySelector('button[data-act=invite]').click()");
            }
            var peerInvite = await Until(peer, x => x.GetProperty("invites").GetArrayLength() == 1, "native host sends invitation");
            await Call(peer, "join", new { room = peerInvite.GetProperty("invites")[0].GetProperty("id").GetString() });
            await Wait(() => peer.Badge.Guest && window.LeaveRoomButton.IsVisible &&
                window.PlayPauseButton.IsEnabled && paused && Math.Abs(position - 15.5) < .1, "guest follows native host start");
            if (browser is not null)
            {
                window.OpenLocal(Path.Combine(scratch, "different.mp4"));
                Check(local.Badge.InRoom && !local.Badge.Guest && window.Player.LoadedPath == Path.Combine(scratch, "test.mp4"),
                    "host cannot silently switch a room to an unrelated movie");
            }
            Click(window.PlayPauseButton);
            await Wait(() => !window.Player.IsPaused && !paused && position > 16, "native play reaches guest");
            window.Player.Seek(28);
            await Wait(() => position >= 28 && Math.Abs(window.Player.PositionSeconds - position) < .55, "native seek reaches guest");
            Click(window.PlayPauseButton);
            await Wait(() => window.Player.IsPaused && paused && Math.Abs(window.Player.PositionSeconds - position) < .35,
                "native pause reaches guest");
            Capture(window, "hosting");
            if (browser is not null)
            {
                await WaitPage(browser, "document.querySelector('button[data-act=shareRoom]')", "Discord reminder available for invited friend");
                await CapturePanel(browser, "host-room");
            }
            Click(window.PlayPauseButton);
            await Wait(() => !window.Player.IsPaused && !paused, "host playing before closing to tray");
            window.Close();
            await Wait(() => !window.IsVisible && !local.Badge.InRoom && !peer.Badge.InRoom && window.Player.IsPaused,
                "closing to tray pauses and ends a hosted session");
            window.Show();
            await Wait(() => window.PlayerPane.IsVisible && window.Player.IsPaused, "reopening from tray keeps the player paused");
        }
        finally { timer.Stop(); }
    }
}

# GAMEDAY

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Private build**

I built GAMEDAY to rewind a play while a game is still in progress. The Windows and Mac clients share the playback interface. I keep the host configuration and pairing link private.

## Trying the player

The built-in **4K test feed** uses a 3840 × 2160 H.264 picture and stereo sound. Select **Watch**, let the timeline fill, then use **−10 s** to replay a moment. Drag the playhead farther back or select **Go live** to catch up. Other feeds use the resolution supplied by their source.

## What happens to the recording

In local test mode and direct-feed mode, the host records each active channel once. A viewer can rewind while that recording continues. When the last live viewer leaves or the connection expires, the host finishes the recording. **Recordings** opens the saved playback timeline.

The shared-screen mode works differently. Paired clients control the same channel and playhead, so a seek affects everyone watching that screen.

The private build archive contains a Windows executable, a Mac app bundle and source. I haven’t verified a full two-computer playback session on native macOS.

[Other playback interfaces](../website-app-design/README.md) · [FRAME and movie night](../movie-night/README.md)

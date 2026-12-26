# Harmony

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Browser demo · shared lobby · self-hosting**

I built Harmony so a few friends could move from a message to a voice call and share a screen. Someone can also drop into an open voice room without ringing the whole group.

**[Try the sample room](https://yandleyick.com/harmony/?via=github-software#demo)** · [See the benchmarks](https://yandleyick.com/harmony/?via=github-software#benchmarks) · [Explore hosting costs](https://yandleyick.com/harmony/?via=github-software#hosting)

## Try it in the browser

Send a message in the lobby, switch to a direct message, then join a voice room and try screen sharing. The demo uses sample accounts and keeps messages in the tab. It simulates calls without opening your microphone or capturing your screen.

The live app has five voice rooms with four seats each. Private conversations support two to four people. The [Harmony repository](https://github.com/yandleyick/harmony) includes the Go server, browser client and self-hosting instructions. You can [join Harmony Main](https://harmony.yandleyick.com/#join) when spots are open. Everyone in that lobby can see your display name and profile.

## What I measured

In four Chrome tests, the signed-out page transferred a median of **95.2 KB** on a first visit. That figure covers the sign-in page. The [test data](https://yandleyick.com/harmony/public.json) reports call and screen sharing measurements separately.

[How access works](https://yandleyick.com/harmony/?via=github-software#privacy) · [Watch a movie together](../movie-night/README.md)

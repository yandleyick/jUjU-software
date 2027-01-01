# Automatic clipping plugin

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Private plugin**

I built this plugin for individual licensing. The package and license terms remain private.

## What I check before distribution

I use one recording with a known event time and a shorter copy that starts partway through the same recording. Both should lead back to the same moment in the original.

- Check the first and last frames of the proposed clip. Can I see what started the play and how it ended?
- Compare the source time with the time in the trimmed copy plus its offset.
- Replay the surrounding footage to catch a duplicated event, a replay or a change of viewpoint.

For a public example of how I find clips, the [Overwatch scanner](../overwatch-scanner/README.md) includes [source code](https://github.com/yandleyick/candlestick-creator-toolkit/tree/main/scripts/overwatch) and a [review guide](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/OVERWATCH.md).

[How I find candidate plays](../automatic-clipping-agents/README.md) · [How I review shots](../montage-grades/README.md)

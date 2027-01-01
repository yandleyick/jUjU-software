# Overwatch scanner

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Public source**

Two quick final blows and a third later in the fight can belong to the same life. The scanner looks for that pattern in the kill feed of a recorded first-person Tracer game.

## Check the feed before scanning a whole recording

I start with 30 seconds and sample the feed every half second. At 1920 × 1080 I check whether the portrait and name boxes line up with the actual HUD. A different interface scale, aspect ratio or stream overlay can move them.

The scanner keeps the original video timestamps and groups possible final blows by life. I replay the full span of each candidate, check who landed the final blows and look for a missed death, round change or replay. A long pause by itself doesn’t end a streak.

[Scanner guide](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/OVERWATCH.md) · [Source](https://github.com/yandleyick/candlestick-creator-toolkit/tree/main/scripts/overwatch) · [Automatic Clipping Agents](../automatic-clipping-agents/README.md)

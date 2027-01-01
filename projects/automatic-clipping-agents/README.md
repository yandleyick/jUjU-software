# Automatic Clipping Agents

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Public tools and private builds**

Two quick final blows and a third after a long chase can belong to the same life. I want to find that play even if the kill feed goes quiet between the second and third events.

## Finding a Tracer streak

1. The [Overwatch scanner](../overwatch-scanner/README.md) reads the kill feed and saves possible events with timestamps.
2. The [candidate builder](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/scripts/overwatch/build_life_candidates.py) groups events until a possible death or a manually reviewed boundary. It flags three or more possible events without a maximum gap between them. It also flags cases where repeated events may have merged.
3. I replay the whole span. I check the killer name and portrait, look for a missed death or round change and rule out assists, duplicate feed entries and replays.

For long streams I also use bursts of chat activity to find footage worth checking. The reaction can land several seconds after the play, so I rewind before choosing the start frame.

## Keep the source time

If a local file starts 12 minutes into a stream and the event occurs 35 seconds into that file, the original stream time is **12:35**. I keep the offset with the clip so I can return to the whole fight during review.

[Scanner setup and review steps](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/OVERWATCH.md) · [Private clipping plugin](../clipping/README.md) · [Review a stream edit](../stream-review/README.md) · [Grade candidates](../automatic-grading-agents/README.md)

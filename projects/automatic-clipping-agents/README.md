# Automatic Clipping Agents

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Public tools and private builds**

Three final blows can happen in a few seconds or across an entire fight. I want to find both kinds of play without watching a whole stream from the beginning.

## Finding a streak

1. The [Overwatch scanner](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/OVERWATCH.md) reads the kill feed and looks for possible Tracer final blows.
2. It groups events from the same life, keeping their timestamps on the original recording.
3. I jump back to the start of the fight, check the play and set the clip boundaries. Overlapping names and compressed text can fool the scanner.

For longer streams, I also use bursts of chat activity as a signal to review the preceding footage. The [scanner source](https://github.com/yandleyick/candlestick-creator-toolkit/tree/main/scripts/overwatch) is public. My separate [clipping plugin](../clipping/README.md) is private.

[Compare the candidates](../automatic-grading-agents/README.md) · [Edit the selected clips](../automatic-editing-agents/README.md)

# Cutaway editor

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Private build**

A cutaway replaces the picture while the dialogue keeps playing. An insert makes the edit longer. If I add a two-second insert, every later cue moves two seconds, including the chapter marks and subtitles.

## Comparing two exports

My placement sheet records **64 cutaways** with separate times for the 720p and 4K edits. It also keeps the original times before inserts. The end time is the first frame outside the cut.

| Export checked | Picture | Sound | Chapters | Subtitle cues |
| --- | --- | --- | ---: | ---: |
| Review | 1280 × 720 at 24 fps | 5.1 FLAC | 17 | 2,642 |
| 4K verification render | 3840 × 2160 at 60 fps | 5.1 FLAC | 17 | 2,642 |

Both verification reports list a separate SubRip subtitle track. I compare the same spoken line near a chapter boundary in both exports. Two seconds occupy 48 frames in the review copy and 120 frames in the 4K render, so the time matters more than the frame number when I move between them.

I keep the footage, placement sheet and rendered versions in the private edit archive.

[How I time an edit](../automatic-editing-agents/README.md) · [Trace dialogue and picture separately](../stream-review/README.md)

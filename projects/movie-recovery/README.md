# Movie Maker and Premiere recovery

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Prototype**

I started with an inventory of **43 saved project records** containing **194 timeline cards**. A card can point to media that has moved or disappeared. I keep the project record, the source file and any candidate replacement separate.

## What I recovered in one test

I rebuilt a 14-card sequence as Final Cut Pro 7 XML for import into Premiere. It runs **3,610 frames at 30 fps**, about two minutes. It contains 13 video cuts and a ten-second black end card.

I parsed the XML and compared all 14 card positions and durations with the saved project data. I also checked the 13 source in-points and clip mute settings. The recovery report still lists **10 missing files**. Premiere import and a working native project remain unverified.

## How I check a relink

I start from a copy of the project, match the surviving file to its recorded duration and inspect the first and last frames used in the cut. When I can’t identify a file, I keep the missing reference visible so the next person opening the sequence can see the gap.

The [editing guide](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/FREESTYLE.md#5-finish-the-edit) describes the public CSV and JSON handoff tools. I keep the recovery XML and original media private.

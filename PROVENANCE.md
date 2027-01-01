# How I counted the archive

[^jUjU software](README.md) · [Project guides](projects/README.md) · December 31, 2026

## Freestyle transcripts

I can trace **at least 201 distinct transcribed recordings** to source files totaling **21h 36m 47s**. One recording can supply a full take and several shorter edits. I count that recording once, even when it appears in more than one collection.

| What I checked | Count | How I got there |
| --- | ---: | --- |
| Original source inventory | 226 entries | I checked the SHA-256 hash of each file and found 218 distinct files. |
| Entries eligible for transcription | 209 | I excluded 17 entries before checking the transcripts. |
| Transcripts with timed words | 204 | Four eligible files had no audio stream and one was silent. |
| Distinct recordings in that batch | 198 | Six transcript entries repeated source files. The distinct files run for 19h 53m 27s. |
| Additional full recordings | 3 | Seven November 28 transcript and subtitle pairs cover three April 2023 sessions and four shorter cuts. Only the three distinct full recordings add time, about 1h 43m 21s. |
| Total | **201** | I added the original durations before rounding to the nearest second. |

The first batch contains **164,728 indexed words** across all 204 transcript entries, including repeats. Automatic transcription can pick up conversation, other voices and recorded music. I haven’t verified every word or attributed every line to a speaker.

### From a session to a Vault entry

I checked the start and end times for each [Vault selection](projects/vault/README.md) against the source recordings. **202 shorter selections and all 49 full takes** contain at least one timestamped word within the cut. Those 251 matches come from **65 source files**. The other 42 entries remain outside that count.

The current catalog has **228 videos and 65 audio-only entries**. Playing all 293 in sequence takes about **11h 44m 01s**, including overlapping edits. The [scorebook](projects/scorebook/README.md) covers 292 ranked entries, each with three grades, for **876 ratings**. The silent introduction has no score. The 39 BandLab entries come from 16 sessions and include eight standalone tracks and 31 cuts.

An older October 30 catalog contained 177 cuts across 36 source labels and ran for 2h 04m 38s. Collections share material, so I keep each edition’s playback time separate. I also left 51 December video files out of the source total because I couldn’t establish which represented additional complete recordings.

## Julian + Tale and writing

The [Julian + Tale](https://antiantipsychotics.com/) catalog lists **161 distinct IDs** across 81 freestyle entries, 79 documentary entries and one introduction. They run for **2h 55m 33s** combined. All 33 featured entries already appear in the main catalog.

I counted whitespace-separated words in my songwriting document, created April 27, 2022. Its December 2026 revision contains **4,483 words across 444 nonempty lines**. This includes headings, notes, eight YouTube links and one SoundCloud link. The earlier grouping of 17 drafts and a separate extra-credit section was a manual classification. I haven’t recounted the five earlier notebooks.

## Broadcasts and posts

| Source | What the count represents |
| --- | --- |
| [TwitchTracker](https://twitchtracker.com/candlestick/statistics) | **5,728 hours streamed** across **934 active days**. |
| [Public Twitch clips](https://www.twitch.tv/candlestick/clips?filter=clips&range=all) | I searched by date using [Twitch Clips Searcher](https://clipsearch.grinnz.com/) and counted **1,520 distinct clip IDs**. Their combined runtime is **10h 47m 16s**. Two clips can cover the same moment. |
| [Wayback Machine](https://web.archive.org/web/*/https://twitter.com/yandleyick/status/*) | I counted **2,692 distinct status IDs** across Twitter and X URL variants. The IDs date **1,865** posts to 2020. At least one capture returned HTTP 200 for **1,995** IDs. Media files can be missing even when the page responded. |

The November 23 Discord search counted **2,301 messages** with images, video or sound in one server. Of those, 1,931 had images, 365 had video and seven had sound. Two matched both image and video. Including other attachment types raised the count to 2,307. This is a dated snapshot of one server.

## Personal media

| Collection | December 31 inventory | Method and limits |
| --- | ---: | --- |
| Local video | **10,676** distinct files by fingerprint | After accounting for hard links, 13,695 files passed a video container header check. I grouped matching sizes and content fingerprints. A re-encode can count separately. |
| Local camera photos | **281** likely matches | I looked for camera filenames, metadata and file types. Untagged photos can be missed. |
| Local screenshots | **3,643** likely matches | Filename and folder clues identify likely screenshots. Other images can share those folders. |
| Main Google Drive | **4,664** owned image records | I counted distinct file IDs outside the trash. The computer backup accounts for 3,771 and other folders for 893. |
| Main Google Photos | **1,000+** | Google Dashboard displayed a lower bound. |

The local scan covered selected folders on two SSDs. It skipped 91 candidate videos that did not pass the header check and encountered one scan error. A storage record alone doesn’t establish authorship. The same file may be on a phone, an SSD and in more than one cloud account.

I haven’t combined these figures or estimated a current cloud video total. The [November 23 inventory](https://github.com/yandleyick/jUjU-software/blob/917801aef9e77a0a24b711e7d2ae4f58a31f1848/README.md#archive-provenance-and-ownership) preserves the earlier second-account and Discord figures. The private recordings, messages and file inventories stay private.

## Mahasamadhi

I compared the eight Fellowship figure files loaded at full detail with their eight Lite counterparts. The full set totals **44,926,696 bytes** and the Lite set **4,963,036 bytes**, a reduction of about **89%**. This measures the figure assets alone. Textures, sound and other scene assets also contribute to the download.

[Read the engine review and try Shader Lab](projects/mahasamadhi/README.md#shader-lab)

# [Harmony](https://yandleyick.com/harmony/)

[^jUjU software](../../README.md) · [Project directory](../README.md) · **0.4 Beta · Server 1.3.0 · Windows launcher 1.7.1**

I built Harmony so a few friends could move from a message to a voice call and share a screen. You can drop into a voice room without ringing the whole group.

**[Download Harmony for Windows](https://yandleyick.com/harmony/#desktop)** · [Join Harmony Main](https://harmony.yandleyick.com/#join) · [Host your own server](https://yandleyick.com/harmony/#server-downloads) · [Source code](https://github.com/yandleyick/harmony)

## Start a call

Open the Windows app or join Harmony Main in a browser if registration is open. Send a direct message, start a group of up to four people or use the shared lobby. Each of the five voice rooms has four seats. One person can share a screen at 1080p at a time, visible to the people in that room.

In [0.4 Beta](https://github.com/yandleyick/harmony/blob/main/docs/0.4.md), choose **Share audio only** to let friends hear a tab while you keep your screen private. Select the tab and enable **Share tab audio** in the browser picker. Audio and screen sharing use the same presenter slot. You can also block a contact, and admins can mute, deafen or ban members.

## Run your own community

The [Windows launcher](https://github.com/yandleyick/harmony/blob/main/windows/README.md) loads the app from the selected server. If you already use build 1.7.1, finish your calls and transfers, save drafts and reopen the community after its host updates.

Hosts can [download Server 1.3.0](https://yandleyick.com/harmony/#server-downloads) for Linux, Windows or macOS on x64 or ARM64. [Check the archive](https://github.com/yandleyick/harmony/tree/main/verification/v1.3.0), then [try it locally](https://github.com/yandleyick/harmony#try-it-on-this-computer) or [set up a public server](https://github.com/yandleyick/harmony/tree/main/deploy). See [how access works](https://yandleyick.com/harmony/#privacy) and [estimate hosting costs](https://yandleyick.com/harmony/#hosting).

## Desktop tests

I compared **Harmony 0.3 and Discord** on one Windows 11 PC before the 0.4 release. I ran the sessions separately. Harmony used generated audio and a local viewer. Discord used a live call and a remote viewer.

| Presenter activity | Harmony 0.3 private RAM | Discord private RAM | Harmony 0.3 CPU | Discord CPU |
| --- | ---: | ---: | ---: | ---: |
| Voice call | 137.2 MiB | 990.0 MiB | 0.243% | 0.279% |
| 1080p screen sharing with one viewer | 236.9 MiB | 1,104.9 MiB | 1.203% | 0.626% |

Harmony used less private RAM in both sessions. Discord used less CPU while sharing. RAM is the median private working set. CPU is the presenter’s average share of the whole PC.

[Compare the results](https://yandleyick.com/harmony/#benchmarks) · [Read the test setup](https://yandleyick.com/harmony/#active-method) · [Download all 854 readings](https://yandleyick.com/harmony/desktop-comparison.csv) · [Inspect the Windows sampler](https://github.com/yandleyick/harmony/tree/main/windows/benchmarks)

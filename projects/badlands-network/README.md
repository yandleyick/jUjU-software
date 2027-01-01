# Badlands · hit registration lab

[^jUjU software](../../README.md) · [Project directory](../README.md) · **AIM GOD · Earlier network tests**

When a player crosses the railgun’s line of fire, they can move clear of it before the shot reaches the server. I use a network simulator to repeat that shot. The server checks the position it recorded at the time of the shot and the target’s position when the shot arrived.

I keep the simulator, timing scripts and test builds in the private [AIM GOD](../aimgod/README.md) project.

## What the two clients saw

The **December 20, 2026 Windows playtest** used two clients. The shots into cover and along a clear sightline give the moving-target result a baseline.

| Test | Result |
| --- | --- |
| Rail shot into cover | Both clients saw the shot stop at cover. |
| Clear line of sight | Both clients recorded 80 damage. |
| Target crossing the canal | The same shot hit the earlier pose and missed the current one. |
| Strafe with three reversals | The visible body and its collision shape crossed the same markers on each client. |

## What the test tells me

Rewinding the target changed the outcome of the canal shot. That gives me a specific case to repeat at different delays. I still need to measure how often the two positions disagree as latency changes.

For a closer look at the target itself, open **Collision viewer.html** in the [Windows alpha](../aimgod/README.md#inside-a-duel). Switch between standing and crouched views and use the 50 cm guides to compare shoulder and head height.

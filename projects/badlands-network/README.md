# Badlands · hit registration lab

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Prototype**

I use a network simulator and repeatable shots to check where the shooter saw a target and where the server recorded the hit.

The simulator sits alongside [AimGod](../aimgod/README.md). I keep the timing scripts and test builds in the game project.

## What the two clients saw

In the December 20 Windows playtest, both clients saw cover stop a rail shot. On a clear line of sight, both recorded 80 damage. When the target crossed the canal, the server traced the same shot against two positions. It hit the earlier pose and missed the current one.

I also checked a strafe with three reversals. The collision shape and the visible body crossed the same markers on each client.

## Next step

Replay the same shot across several latency settings and compare the results.

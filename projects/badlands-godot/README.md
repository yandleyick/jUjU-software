# Badlands Duel · Godot

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Archived prototype · Godot 4.7.2**

I built the early version of Badlands Duel in Godot. The **0.4** archive includes a Windows build and a Linux server. The playable scene, arena scripts and test harness let me compare movement, network timing and shot rewind with the later [AIM GOD project in Unreal Engine](../aimgod/README.md).

## What a duel felt like in 0.4

Both players started with 150 health. A rail shot dealt 80 damage, so two clean shots could end a fight. The railgun took 1.5 seconds to fire again. The rocket launcher held four rounds, and the lightning gun gave you a reason to stay on target between shots.

At full speed a player covered 9 meters per second. Crouching cut that in half. Walking off a ledge left the midair jump available, so you could delay the jump until you were already falling.

## Comparing the builds

I keep Badlands Mid as a common reference. A useful movement check is to time a strafe between two fixed points, repeat it crouched, then step off the edge and jump. The [network lab](../badlands-network/README.md) covers what the second player sees when a target reverses direction.

The archived build also had Lijiang and aim_redline. The [current Windows download](https://yandleyick.com/aimgod/) is the Unreal alpha.

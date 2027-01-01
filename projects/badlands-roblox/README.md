# Badlands Duel · Roblox

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Roblox prototype · Luau**

I ported Badlands Duel to Roblox to see how the same arena and roster would play with separate client and server scripts. I keep the Roblox place file, Luau movement code and map checks separate from the [Unreal project](../aimgod/README.md).

## Two-player test plan

The exported place still needs a two-client playtest and a review of the mesh sources. Here’s the sequence I want to run.

1. Join the same arena from two clients and check that each sees the other player’s fighter and spawn position.
2. Have one player strafe past a fixed edge and reverse direction three times. Record where the second player sees each turn.
3. Repeat with the players swapped. Compare the visible edges of cover with the places where the map stops movement.

The [hit registration lab](../badlands-network/README.md) documents the earlier Windows comparison. The [Godot prototype](../badlands-godot/README.md) gives me a movement baseline.

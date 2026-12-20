# AimGod

[^jUjU software](../../README.md) · [Project directory](../README.md) · **In development**

If I click on a player just as they change direction, does the shot land where I saw it land? I built AimGod around that question.

The Unreal Engine project is called **Badlands Duel**. I use it for solo practice and two-player duels. The 43 fighters in the expanded roster have different weapons, movement options and hitboxes.

## Inside a duel

- **Movement.** I can switch fighters and repeat the same strafe, jump or turn against a different target.
- **Aiming.** The world and the first-person weapon have separate field-of-view controls. I can shrink the weapon on screen without changing how far away the target looks.
- **Hit registration.** The collision viewer shows standing and crouched hitboxes from multiple angles. The [network tests](../badlands-network/README.md) compare the target on the shooter's screen with the position the server checked.

## Windows playtests

I keep two builds for different tests. Both the source and the downloads are private.

| Build | What I test |
| --- | --- |
| Expanded roster · 2026.12.18.1 | Switch among 43 fighters, search the ability guide and compare 100 views in the collision viewer. |
| Regional playtest · 2026.12.18.3 | Test jump timing, projectile trails and impact effects with 19 fighters on matching client and server builds. |

In the regional build, firing into a wall shows where each pellet struck. Those sparks are visual feedback. The hit marker and damage number tell me whether the server registered a hit on a player.

The next test is to repeat the same change of direction at several network delays and compare both players’ views with the server’s result.

[Godot prototype](../badlands-godot/README.md) · [Roblox prototype](../badlands-roblox/README.md) · [Single-player aim trainer](../story-fps/README.md)

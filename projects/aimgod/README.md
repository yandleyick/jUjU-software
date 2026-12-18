# AimGod

[^jUjU software](../../README.md) · [Project directory](../README.md) · **In development**

If I click on a player just as they change direction, does the shot land where I saw it land? I built AimGod around that question.

The Unreal Engine project is called **Badlands Duel**. The Windows build supports solo practice and two-player duels. The 43 fighters have different weapons, movement options and hitboxes.

## Inside a duel

- **Movement.** I can switch fighters and repeat the same strafe, jump or turn against a different target.
- **Aiming.** The world and the first-person weapon have separate field-of-view controls. I can shrink the weapon on screen without changing how far away the target looks.
- **Hit registration.** The collision viewer shows standing and crouched hitboxes from multiple angles. The [network tests](../badlands-network/README.md) compare the target on the shooter's screen with the position the server checked.

## Playtest build

The December 18 Windows build is **2026.12.18.1**. It includes a searchable ability guide and a collision viewer with 100 views. I’m keeping the build and source private during development.

The next test is to repeat the same change of direction at several network delays and compare both players’ views with the server’s result.

[Godot prototype](../badlands-godot/README.md) · [Roblox prototype](../badlands-roblox/README.md) · [Single-player aim trainer](../story-fps/README.md)

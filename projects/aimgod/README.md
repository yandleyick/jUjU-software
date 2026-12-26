# AIM GOD

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Public preview · private Windows playtest**

If I click on a player just as they change direction, does the shot land where I saw it land? I built AIM GOD around that question.

**[Watch the gameplay trailer](https://yandleyick.com/aimgod/?via=github-software)** · [Explore the roster and arenas](https://yandleyick.com/aimgod/?via=github-software#features) · [Read the campaign concept](https://yandleyick.com/aimgod/?via=github-software#campaign)

The first player to 20 eliminations wins. On the website, pick a fighter to compare weapons, eye height and jump height. Switch to one of nine arenas or try a crosshair against a game frame. The trailer contains flashing lights and fast motion.

**AIM GOD 2026.12.20.1** brings the full 43-fighter roster and menus together with the movement and projectile effects from the earlier playtest. The Unreal Engine project still uses the name **Badlands Duel**.

## Inside a duel

- **Movement.** I can switch fighters in the same spot and see how eye height changes a sightline. At 120 simulation steps per second, 39 fighters jumped 98 cm and the other four reached about 106 cm.
- **Aiming.** The world and the first-person weapon have separate field-of-view controls. I can shrink the weapon on screen without changing how far away the target looks.
- **Hit registration.** The collision viewer has 100 views of standing and crouched hitboxes. The [network tests](../badlands-network/README.md) compare the target on the shooter's screen with the position the server checked.

## Windows playtest

I use this build for solo practice and private duels. Both players need the same version. I kept the Windows build and Unreal source private and left the public servers on their previous version.

The final Unreal run passed **209 of 209 checks**. Five passed with HTTP warnings. The tests included jump arcs at 30 and 120 simulation steps per second and shots against the rendered fighter models.

In a separate two-client test, a fighter crossed the firing line. The server checked the same shot against the fighter’s earlier and current positions. Only the earlier position registered a hit.

The next test is to repeat the same change of direction at several network delays and compare both players’ views with the server’s result.

[Godot prototype](../badlands-godot/README.md) · [Roblox prototype](../badlands-roblox/README.md) · [Single-player aim trainer](../story-fps/README.md)

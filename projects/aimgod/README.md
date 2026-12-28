# [AIM GOD](https://yandleyick.com/aimgod/?via=github-software)

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Free Windows alpha · 2026.12.28.2**

If I click on a player just as they change direction, does the shot land where I saw it land? I built AIM GOD around that question.

**[Download AIM GOD for Windows x64](https://yandleyick.com/aimgod/?via=github-software)** · [Fighters and arenas](https://yandleyick.com/aimgod/?via=github-software#features) · [Signature and checksum](https://yandleyick.com/aimgod/?via=github-software#download-checks) · [Campaign concept](https://yandleyick.com/aimgod/?via=github-software#campaign)

The public alpha is out. Choose from **43 fighters and 26 arenas**. Practice against a bot or play a one-on-one duel online. The first player to 20 eliminations wins. The game and trailer contain flashing lights and fast motion.

## Your first duel

1. Extract the whole ZIP. Keep the **Engine** and **AimGod** folders beside **AIM GOD.exe**. The ZIP includes the Unreal Engine 5.8 files you need.
2. Open **AIM GOD.exe**, press a key at the title screen and press **Enter** to practice. Press **Tab** to choose your fighter.
3. Press **F3** for Match Setup. Check the ping and open seats for Atlanta or Los Angeles, then choose **Play** or **Spectate**. Each room has space for two fighters and four spectators.

[First duel guide](https://yandleyick.com/aimgod/?via=github-software#playtest) · [Gameplay trailer](https://yandleyick.com/aimgod/?via=github-software)

## Inside a duel

- **Movement.** I can switch fighters in the same spot and see how eye height changes a sightline. At 120 simulation steps per second, 39 fighters jumped 98 cm and the other four reached about 106 cm.
- **Aiming.** The world and the first-person weapon have separate field-of-view controls. I can shrink the weapon on screen without changing how far away the target looks.
- **Hit registration.** The collision viewer has 100 views of standing and crouched hitboxes. The [network tests](../badlands-network/README.md) compare the target on the shooter's screen with the position the server checked.

## Earlier playtest results

The Unreal Engine project uses the name **Badlands Duel**. I keep the Unreal source private.

The Unreal test run for build 2026.12.20.1 passed **209 of 209 checks**. Five passed with HTTP warnings. The tests included jump arcs at 30 and 120 simulation steps per second and shots against the rendered fighter models.

In a separate two-client test, a fighter crossed the firing line. The server checked the same shot against the fighter’s earlier and current positions. Only the earlier position registered a hit.

[Godot prototype](../badlands-godot/README.md) · [Roblox prototype](../badlands-roblox/README.md) · [Single-player aim trainer](../story-fps/README.md)

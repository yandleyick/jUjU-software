# [AIM GOD](https://yandleyick.com/aimgod/)

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Free Windows alpha · 2026.12.28.2**

If I click on a player just as they change direction, does the shot land where I saw it land? I built AIM GOD around that question.

**[Download AIM GOD for Windows x64](https://yandleyick.com/aimgod/)** · [Fighters and arenas](https://yandleyick.com/aimgod/#features) · [Signature and checksum](https://yandleyick.com/aimgod/#download-checks) · [Campaign concept](https://yandleyick.com/aimgod/#campaign)

Choose from **43 fighters and 26 arenas**. Practice against a bot or play a one-on-one duel online. A standard duel goes to 20 eliminations. The training arenas include airshot practice, control points and two-on-two basketball. The game and trailer contain flashing lights and fast motion.

## Your first duel

1. Extract the whole ZIP. Keep the **Engine** and **AimGod** folders beside **AIM GOD.exe**. The ZIP includes the Unreal Engine 5.8 files you need.
2. Open **AIM GOD.exe**, press a key at the title screen and check the version at the bottom of the menu. Everyone in an online match needs **2026.12.28.2**.
3. Press **Enter** to practice. Press **Tab** to choose a fighter and **Page Up** or **Page Down** to browse the roster. You switch immediately in solo practice and on your next spawn in a live match with another player.
4. Press **F3** for Match Setup. Check the ping and open seats for Atlanta or Los Angeles, then choose **Play** or **Spectate**. Duels seat two players and BBall seats four. Both allow four spectators.

[First duel guide](https://yandleyick.com/aimgod/#playtest) · [Gameplay trailer](https://yandleyick.com/aimgod/)

## Three ways to practice

In solo practice or as host, press **F3** and then **F4** to preview the 18 MGE arenas. Select a row and press **Enter** to load it. The main map list includes eight more arenas.

| Arena | What to try |
| --- | --- |
| 04 · Badlands Mid | Take the timber ramp out of the gorge. Change fighters in the same spot and compare how much of the lane you can see over cover. |
| 17 · Endif | Launch your opponent with a direct hit, then land another while their feet are at least 1.2 m off the ground. First to five wins. |
| 18 · BBall 2v2 | Pick up the ball at center, ride a lift plate and drop through the other team’s hoop. First to ten baskets wins. In solo practice, press **F6** and enter `bots 3` to fill the other seats. |

## Inside a duel

The Windows ZIP includes the tools I use to check a shot. Open them in the extracted **AIM GOD** folder.

- **Movement and heights.csv** lists standing eye height, jump height and landing time. At 120 simulation steps per second, 39 fighters jumped 98 cm. Vector, Mortar, Volt and Relay reached 106.33 cm.
- **Collision viewer.html** shows **176 views** across 44 forms. The roster has 43 fighters, and the viewer counts the mech and its pilot separately. Each form has front and right-side views, standing and crouched. Choose **Compare with** to put two silhouettes side by side. **Body measurements.csv** has the numbers behind each view.
- **Console commands.md** lists independent controls for the world and weapon fields of view. Try `viewmodel_fov 90` in the **F6** console to enlarge the weapon without changing how far away the target looks. Use `viewmodel_fov 103` to restore the original framing.

The [hit registration lab](../badlands-network/README.md) follows a shot from the shooter’s screen to the position the server checked.

## Earlier playtest results

The Unreal Engine project uses the name **Badlands Duel**. I keep the Unreal source private. The trailer shows all 26 arenas in build **2026.12.27.4**, recorded with scripted inputs in practice. The player offers 1440p at 120 fps and 1080p at 60 fps.

The Unreal test run for build 2026.12.20.1 passed **209 of 209 checks**. Five passed with HTTP warnings. The tests included jump arcs at 30 and 120 simulation steps per second and shots against the rendered fighter models.

In a separate two-client test, a fighter crossed the firing line. The server checked the same shot against the fighter’s earlier and current positions. Only the earlier position registered a hit.

[Godot prototype](../badlands-godot/README.md) · [Roblox prototype](../badlands-roblox/README.md) · [Single-player aim trainer](../story-fps/README.md)

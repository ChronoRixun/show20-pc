# show20-pc

MLB The Show 20 (PS4, CUSA17357, base game 01.00) running natively on Windows PC.

The original game code runs on a PS4 runtime with a Vulkan renderer: the same engine as
[show23-pc](https://github.com/ChronoRixun/show23-pc) 0.2.x (the `show23` branch of
[ChronoRixun/mlb_pc](https://github.com/ChronoRixun/mlb_pc)), with the changes Show 20 needs.
This repository holds those changes as patches, the scripts to build the engine and to play,
and the port notes. No game files are included.

## Status (work in progress)

| Area | State |
|---|---|
| Boot, menus, presentation | Works: title screen, main menu, team/stadium/starter selection, lineup and pitcher intros |
| Exhibition game | Plays; batting runs at about 15-23 FPS, menus and most other scenes 40-60 FPS |
| Player equipment textures | **Known bug**: cleats, gloves and catcher gear change between designs from frame to frame |
| Franchise, March to October, Road to the Show, Home Run Derby | Not tested yet |
| Diamond Dynasty and online modes | Not available (a later phase) |

Tested on one PC (Windows 11, NVIDIA RTX 5070).

## Disclaimer

This is an unofficial fan project. It is not affiliated with, endorsed by or sponsored by Sony
Interactive Entertainment, San Diego Studio, Major League Baseball, the MLB Players Association
or any of their partners. "MLB The Show" and the related names are trademarks of their owners;
they appear here only to say which game this port works with.

- No game files are included in this repository, and none will be.
- You need your own legally obtained copy of the game, unpacked to a folder (the one with
  `eboot.bin`, `PS4\`, `sce_module\` and `sce_sys\`). This project does not provide or explain
  how to obtain game files, decryption keys or tools that bypass copy protection.

## Build the engine

Requirements: Windows 10/11 64-bit, a Vulkan 1.3 GPU, Git and
[MSYS2](https://www.msys2.org) with the CLANG64 toolchain and libraries listed in the engine's
README (the `pacman` line under "Building").

In the **MSYS2 CLANG64** shell, from this repository:

```bash
bash engine/build.sh            # clones the engine at the pinned commit, applies engine/patches, builds
```

The engine ends up in `engine/work/mlb_pc` (executable `out/bb-probe.exe`).

## Play

```bash
bash play/show20.sh /c/Games/CUSA17357
```

The first start prepares the game executable and takes a minute or two; later starts are
faster. Saves and shader caches are kept in `play/data/`. Controller: any controller SDL3
supports (Xbox, DualShock 4, DualSense) or keyboard and mouse.

## Repository layout

- `engine/BASE`: the engine commit the patches apply to.
- `engine/patches/`: the Show 20 changes, one patch per commit (`git am` order).
- `engine/build.sh`: fetch, patch and build.
- `play/show20.sh`: start the game with the settings Show 20 needs.
- `docs/NOTES.md`: what was changed and why, measurements, known problems.

## Licence

The scripts and documentation in this repository are under the MIT licence (`LICENSE`). The
engine patches modify GPL-2.0-or-later code and are under the same licence as the engine
(see the engine's `LICENSE`).

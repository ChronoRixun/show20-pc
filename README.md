# show20-pc

MLB The Show 20 (PS4, CUSA17357, base game 01.00) running natively on Windows PC.

The original game code runs on a PS4 runtime with a Vulkan renderer: the same engine as
[show23-pc](https://github.com/ChronoRixun/show23-pc) 0.2.x (tag `show23-0.2.0` of
[ChronoRixun/show24-pc](https://github.com/ChronoRixun/show24-pc), which was named mlb_pc), with the
changes Show 20 needs.
This repository holds those changes as patches, the scripts to build the engine and to play,
and the port notes. No game files are included.

## Status (work in progress)

| Area | State |
|---|---|
| Boot, menus, presentation | Works: title screen, main menu, team/stadium/starter selection, lineup and pitcher intros |
| Exhibition game | Plays; batting about 36 FPS, presentation and most other scenes 40-60 FPS |
| Player textures | Steady; the finest texture detail is capped at 512 pixels (see docs/NOTES.md) |
| Road to the Show | Works: player creation, Scout Day games, the draft and the clubhouse |
| March to October | Works: season setup, the first moments (played and simulated), leaving the mode |
| Franchise | Started once: a franchise created, one game played and saved (before 0.1.0); not tested further |
| Home Run Derby, Postseason, Retro | Not tested yet |
| Diamond Dynasty | Experimental, single player on a local server: team creation, hub, cards built from your game files, collections (Live Series rewards up to Mantle), squad editing, games vs CPU, the Show Shop (every pack type, no purchase limits), the XP Reward Path (to Level 100, then repeatable), missions, programs (First Inning, Curtis Granderson) and Moments (starter, Granderson, Topps Now). Conquest (Fenway Foothold, Run It Back), Exchanges and Showdown (Starter, Run It Back) are on by default |
| Other online modes | Not available |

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

## Play with the show-pc launcher

The [show-pc launcher](https://github.com/ChronoRixun/show-pc-launcher) ([1.3.0](https://github.com/ChronoRixun/show-pc-launcher/releases/tag/v1.3.0) and later) has an
MLB The Show 20 tile. Set it up from your unpacked copy of the game, then choose **Download engine and server** on the game's page. They come from this repository's `set-v` releases. **Play** starts the game with Diamond Dynasty on this PC. The sections below build and run the port by hand.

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

## Diamond Dynasty (experimental)

The online service for Show 20 is gone. `server/` is a local stand-in: the game signs in to it
on this PC (the engine swaps in a locally generated server key; the game's own checks stay on).
It answers sign-in, rosters (from your game folder), the wallet, team creation, the hub, the
card collection (every card, built on first start from your game folder), squad editing and
games against the CPU (a finished game pays 200 Stubs and 500 XP once; a quit pays nothing).
In Play vs CPU your team wears its own kit (not tested yet in other modes). If a graphics card can't
build it and it comes out blank, the engine falls back to Boston's kit by itself. The Show Shop sells every pack type the
live game offered, with no purchase limits (prices and odds are stand-ins); duplicates are kept.
Programs, collections and Moments follow the 2020 season where it is documented; where it is not,
the server uses local stand-ins (marked in the server's data files). Conquest, Exchanges and
Showdown are on by default; start the server with `--disable conquest,exchanges,showdown` to switch them
off. In Exchanges, a smaller trade keeps its value until the goal is reached, as in the original game,
and copies beyond the goal are never taken. The server can also serve the 1.08 update
(`--version 1.08`, with its own profile); the engine runs either version.

Requirements: Python 3 and the one
server dependency, installed into `server/.deps` from its official release with pinned hashes:

```bash
cd server && python -m pip install --target .deps -r requirements.txt
bash play/show20-dd.sh /c/Games/CUSA17357
```

The first start generates the local server key in `play/data/server/keys`. Your DD team and
wallet are saved in `server/profiles/`. To start over, use **Start over** in the launcher (1.9.16-beta.3 or later), or close the game and the
launcher, then move every file whose name starts with `player.` to another folder.

### Special cards (optional download)

The Show 20 card site is gone, so the cards added during the 2020 season (Topps Now, Monthly
Awards, Postseason, Prestige, Future Stars, program rewards and others) are not in the game files.
In the show-pc launcher (1.6.0 and later), **Cards > Download special cards** fetches about 360 of
them on your PC from archived copies of showzone.gg card pages at the Internet Archive
(`https://web.archive.org/web/<capture>id_/https://showzone.gg/players/<card>`), at most two pages
at a time with a 3 to 5 second pause after each. It takes about 20 minutes, you can keep using your
PC, and it continues where it left off if you cancel. The local server then builds each card from
the same player's card in your game files, with the archived ratings and edition; no card pictures
are downloaded.

From server 0.1.2 a second, separate download brings about 460 Live Series cards up to their
archived end-of-season ratings (about 25 more minutes, in launchers that offer it). It is optional
too: until it finishes, Live cards keep the ratings in your game files.

Both downloads are optional and stay in your install folder; nothing is sent anywhere. Pages that
the archive no longer has are skipped. Please mind the Internet Archive's and showzone.gg's terms.
This repository ships only the lists of page addresses (`server/card_import.py`), never card data,
ratings or pictures.

## Repository layout

- `engine/BASE`: the engine commit the patches apply to.
- `engine/patches/`: the Show 20 changes, one patch per commit (`git am` order).
- `engine/build.sh`: fetch, patch and build.
- `play/show20.sh`: start the game with the settings Show 20 needs.
- `play/show20-dd.sh`: start the local DD server and the game in local mode.
- `server/`: the local Diamond Dynasty server (`dd-entry.md` lists the requests it answers).
- `docs/NOTES.md`: what was changed and why, measurements, known problems.

## Licence

The scripts, documentation and local server are under the [MIT licence](LICENSE).
The engine patches are under [GPL-2.0-or-later](LICENSE-GPL-2.0), the licence of the
[pinned engine](https://github.com/ChronoRixun/show24-pc/tree/show23-0.2.0).
The fetched engine and its dependencies retain their own licence and copyright notices.

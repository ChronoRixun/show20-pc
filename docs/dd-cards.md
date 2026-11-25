# Show 20 Diamond Dynasty cards and squad

CUSA17357 01.00. The local catalogue has **3,368 cards**. The base roster supplies 2,865 Live cards and 211 disc legends. A further 292 variants have an official archived item page, market listing, or both. Each variant links to a usable disc player record. The listener grants the entire catalogue in the default `--collection all` mode.

## Start the next run

Use the existing Show 20 build and game environment from [the local sign-in guide](phase1-run.md). Restart the listener on the same port with the same signing key and profile. From the server directory:

```powershell
Set-Location <repo>/server
python -B cards.py --game '<game folder>' --archive '<archived official pages (optional)>'
$env:PYTHONPATH = (Resolve-Path .deps-3.23).Path
python -B server.py --port 10200 --collection all --profile player --roster-source '<game folder>/FRONTEND/STATS' --openssl '<path to openssl.exe>'
```

The generator writes `catalogue-local.json`. The listener picks it up automatically. Look for `catalog=3368 owned=3368 squad=26` on an existing DD team. On a new team the initial line shows `squad=0`, then team creation seeds and saves the 26 players. The runtime should reach `auth_state … value=4` and `register_send` as before.

1. Open **Diamond Dynasty**. The hub receives a pitcher, eight fielders and a DH from `arena_home.panels`. The existing team and wallet come from the same profile.
2. Open **Manage Squad**. Check 9 batting positions including DH, 4 bench players, 5 starters and 8 relievers. The saved squad tested here promotes Jeff Bagwell to DH. Open the substitution list, page it, replace one player, and change the batting order. Re-enter Manage Squad and restart the listener once to confirm persistence. The log should show replies to `arena_squad.view_lineup`, `arena_squad.filter_inventory`, `arena_squad.assign_player`, `arena_squad.swap_player` or `arena_squad.swap_position` as each action runs.
3. Press **Triangle** on a player in Manage Squad. Expect the card to open without the server-error timeout and Community Rank to be empty. Check for replies to both `inventory.view_item` and `leaderboard.get_mlb_player_stats`. Check Mariano Rivera under Pitchers for his disc photo.
4. Open **Collections → Live Series → Orioles**. With `--collection all`, expect **27/27** and one 77 OVR José Iglesias with **SS | R/R**. The listener should reply to `collection.view_groups`, `collection.view_collections` and `collection.view`.

`live_games.tickers`, `high_priority_news_updates.view` and `announcement.list_main_menu_images` return empty feeds. `UNANSWERED <name>` still identifies a missing route. To test the restricted starter grant, use a new profile name with `--collection fresh`. That mode grants 26 disc Live cards upon team creation. Existing ownership and lineup choices are retained when reopening a profile.

## Card fields and provenance

| Data | Source and client contract |
| --- | --- |
| Identity | The Show 20 reader at `0x7e11a0` takes `response/player` for `inventory.view_item`. The core reader at `0x13ac830` takes numeric `id`, `roster_player_id`, first and last names and name IDs in its required field sequence. `roster_player_id` is the LE26 `PLAYER_ID` at player row +32. Item IDs are stable local integers. Archived variants retain the official UUID. |
| Card ratings and player detail | The 36-byte `PLR_ATT` table contains 20 rating bytes at +3. The 32-byte `PLR_PITCH_ATT` rows follow the order of pitchers in the player table, with 1,508 active entries followed by empty slots. The packed fields are sent as `PLR_ATTRIBUTES\|PITCH_TYPES\|PITCHER_ATTS` with lengths 20, 6 and 24. The 235-byte `D_PLAYER_APP` fields provide the named appearance groups consumed by `0x13ae630`. Card detail uses numeric hand codes, while the squad renders R/L/S. |
| Series, rarity and overall | Live defaults use disc rank and overall-to-rarity bands. The market selectors supply official IDs and the listing rows identify series by UUID. Exact archived ratings override the disc field where an item page has them. The generated record names the pinned input files and overrides in `_source`. Of the 292 variants, 170 have item detail and 158 have a listing. |
| Art | The generator looks up matching on-disc TX4 handles with the native asset aliases and normalized player names. 1,720 catalogue entries have a matched action shot, 1,394 have a matched mug, and unmatched action shots use the disc's generic card image. Club tile stems are checked against the disc's collection textures. |
| Squad and collections | `0xa71500` reads the four lineup groups and numeric slot and rarity attributes. `0xa70b40` reads `arena_cards/arena_card` and sends the position, role, type and optional page parameters. `0x97e590` reads inventory items and the three named dynamic filters. `0xb23300`, `0xb23390` and `0xb23440` read the themed collection group, list and details. Clubs use local collection IDs and the disc Live membership. |

### Input fingerprints

- `FRONTEND/STATS/ROSTER.DAT` SHA-256 `e90df9f32093f99dd79e3173147b3f5d4818b70eb88db8cfed747fb9da775e16`
- `archive-official/manifest.tsv` SHA-256 `bb8d16a85d1552bb57969e9f24f43caffb0d02e8ac777f7c82f15b98e01c891c`. Each consumed HTML file is checked against its recorded SHA-256.

## Verification and remaining work

The first run confirmed real cards and ratings on the lineup and pitching tabs and working team collection navigation. Requests 45 and 47 in `logs/show20/server-171141.log` timed out on the missing Community Rank reply. [First run log](../../../logs/show20/server-171141.log)

The follow-up passed 39 focused tests. Checks against the real catalogue returned 27 distinct owned Orioles cards with one disc Iglesias. A copy of the existing profile migrated from 8+5 to 9+4 while retaining its 26 players, fielding order, and inventory. The generator still produces the same 3,368-card catalogue byte for byte.

| Follow-up change | Base-game evidence |
| --- | --- |
| Community Rank | The card script calls `leaderboard.get_mlb_player_stats` at frontend offset `0x211b3a` with `item_ids`. Its `COMSTATS` paths at `0x210dfc–0x210ed8` use `stat_names/stat@name` and `players/player/stat@rank`. The reply sends both containers empty. LE26 `STATS.BIN` has 3,145 batting rows, including real 2019 season data. The local profile has no community ranks. |
| Collection progress and hands | The counter at `0xb23f73–0xb23f7d` counts `collection_index` values 1 and 2. The reply uses state 1 for each locally owned item, sends its actual `quantity`, and supplies owned and required progress on the club tile and detail. The shared Card label at frontend offset `0x7156fc` formats `display_position`, `bat_hand`, and `throw_hand` from operands at `0x7155d4`, `0x7155f4`, and `0x715614`. Lists send hand letters and player detail sends numeric codes. |
| Live Series membership | The first eligible MLB Live row per roster player ID is used across all clubs. Disc rows come first. Verified archived Live cards can fill an otherwise missing MLB slot, including Mountcastle. The two Iglesias rows shared roster ID 14431. Archive variants remain in the inventory. |
| DH slot | The squad script reads `ONLINE.LINEUPS.HAS_DH` at frontend offset `0x5385d5`. The reader at `0xa71500` places each `new_position` in its squad slot. The server now enables slot 9 for the DH and keeps 26 players by moving one reserve hitter. |
| Art | The disc alias for Rivera's roster ID 17241 is `RIVERA_MARIANOL`. Its action-shot TX4 has a distinct payload from `ACTIONGENERIC`. The live payload now includes the action-shot flag as well as that handle in card lists. Searches by name, alias, roster ID and archived item and image IDs found no 2D disc matches for Devin Williams or Ryan Mountcastle. Both have 3D head assets and still use the generic card image. |

Native DH slot display, the Triangle transition and Rivera's art selection still need a game check. The archive is a partial snapshot. 134 matched archive cards have no verified series and appear under Archived. Variant attributes absent from the archive fall back to the matching disc record. The local collections count ownership and grant no reward. The separate on-field roster used to start a DD game still needs validation.

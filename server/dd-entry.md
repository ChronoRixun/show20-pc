# Show 20 Diamond Dynasty entry

This profile is for the base Show 20 service. The last recorded run reached `arena_team.check_arena_state` after applying the live roster. [Run log](../../logs/show20/server-161116.log)

## Next run

From this directory, start the listener with the existing local keys and roster source. The game can use the current runtime build and the same local-mode and content-directory settings.

```powershell
$env:PYTHONPATH = (Resolve-Path .deps-3.23).Path
python -B server.py --port 10200 --profile player --collection all --roster-source '<game folder>/FRONTEND/STATS'
```

- A fresh profile returns `has_team=0` and `needs_draft=0` in `TEAMSTATE.container.hash`. Enter team creation and submit the name, abbreviation and location. The server should log a reply to `arena_team.create`, which returns team ID `10001`.
- After creation, `arena_team.check_arena_state` returns `has_team=1` and `onramp_done=1`. `arena_team.view` returns the saved choices. The local tutorial replies report completion so onboarding can proceed with an empty inventory. Test that the client opens the hub, then open Manage Squad, Collections, and Programs.
- Restart with the same `--profile` to return to the saved team. State lives in `profiles/<name>.json`. The first profile write records the configured starting wallet. Later starts read the saved wallet. Profile names select independent state files.
- `UNANSWERED <name>` identifies a route outside the dispatch table. `DECLINED <name>` accompanies an explicit service status for an action that requires content or gameplay state.

## Response evidence

| Path | Reader and reply |
|---|---|
| Entry and team | Both `dd_NavDiamondDynasty` scripts read the `TEAMSTATE.container.hash` flags. `arena_team.create` at `0x9a19b0` reads `arena_team@id`. `arena_team.view` at `0xa526c0` reads `arena_team` and `onramp_step`. Team writes save names, colors, audio choices and received uniform and stadium selections. The logo upload caller at `0xa33550` sends `data` and `image` attachments. The profile saves those bytes and the logo version. |
| Onboarding | `arena_tutorial.check_y2y` at `0xa53b00` reads `y2y_tutorial@complete`. Progress at `0xa53590` reads `dd_tutorial_tasks` and its task rows. The local entry state keeps the creation draft closed while player items are unavailable. |
| Hub and squad | `arena_squad.view_lineup` at `0xa71500` checks `arena_lineups` and each of `lineup`, `bench`, `starters` and `relief` before iterating positions. The reply provides these containers, squad identity and name. The rarity response includes all 12 position groups and five rarity buckets used by `dd_MySquad`. `arena_home.panels` at `0x9cc750` receives an empty roster and the missions refresh field. |
| Collection and missions | `inventory.view_collection` at `0x97e590` reads `items` and the filter children. Collection scripts receive group, collection and reward containers. Mission filters get `mission_groups` or `missions`, and native Moments readers receive the case-sensitive `SinglesMissionSet` or `SinglesMissionProgress` container. |
| Programs | `ol_ProgramGroups` reads `DATA_PG.programs.display_mode` and counts programs. The reply provides an empty list. A program detail read at `0xb56c10` branches on the optional `program` child, which is absent until definitions exist. |

The request list covers both hub script variants. Its 71 distinct names include the 17 action routes that return status 1 without a local mutation. Slots, list sizes and state transitions still need a guest run. [Screen calls](../../reports/show20/20-base-screens.tsv) · [Handler addresses](../../reports/show20/20-base-handlers.tsv) · [Reader fields](../../reports/show20/20-base-fields.tsv) · [Show 23 comparison](../../reports/show20/23-base-vs-20-base.tsv) · [Title sizing](../../reports/show20/title-sizing.md)

### Base executable reply audit

The 71 routes include 59 with named native callbacks and 12 whose wire paths are documented by the front-end census. Some native callbacks stash the whole XML response or only write request parameters. Those callbacks establish where the data goes. Field names for their later consumers come from the screen paths. [Separate Show 20 project](../show20-ghidra/project/show20.gpr)

| Changed reply | Base executable evidence |
|---|---|
| `playnow_settings.view` | `0x836200` writes twelve 32-bit float coefficients `coeff_f1a` through `coeff_f6b` whenever `playnow_settings` exists. The array of outputs is local to the callback and each lookup writes only on a match. The empty reply leaves the configured game defaults in place. |
| `mission.view_slots` and `mission.view_group` | `0xb546b0` and `0xb528a0` look up `timed_tab` as a 32-bit numeric attribute and `timed_remaining` as a 64-bit attribute on each `mission` row. `missions@refresh_time` is a 64-bit optional field that registers a refresh timer in `view_slots`. The empty lists carry no timing fields. |
| `arena_squad.generate_lineup`, `arena_squad.view_lineup` and the shared `arena_squad.change` reply | The readers at `0x9ac9d0` and `0x9acb30` fetch 32-bit numeric `draft_state`, `wins` and `losses` from `arena_lineups`. All three now accompany the empty position groups. |
| `arena_team.view` and shared team replies | The team reader at `0x13927e0` reads 32-bit color fields and passes the per-part `uniform_*` strings to `0x13897c0`. The team XML uses these fields. Selector aliases accepted by the local editor are saved in the profile. |

Confirmed contracts include the unsigned 32-bit `arena_team@id` on create, numeric `onramp_step` under `arena_team` on view, and the case-sensitive `y2y_tutorial` and `dd_tutorial_tasks` children. The hub reader at `0x9cc500` walks `roster/position` and optionally `best/player`. The squad reader at `0xa71500` and filter readers at `0xa70b40` and `0xa711b0` use the emitted position, card, and search-filter containers.

Collection readers at `0xb23300`, `0xb23390`, and `0xb23440` look for `collection_groups`, `collections`, and `collection`, respectively. Detail uses `items/item` and `rewards@progress_max`. The program reader at `0xb56c10` checks `program` before reading numeric stage and timer fields, then visits `stages/stage` and `rewards/reward`. The list reply supplies the script's `active_program` and `programs` paths. The Moments readers check case-sensitive `SinglesMissionSet`, `Situation`, and `SinglesMissionProgress/Mission` children. Full rows require the catalogue and mission data.

Startup inventory replies match the templates update check for `info` at `0x8387c0`, the quantities reader's `items` at `0xb8b170`, and the rewards reader's `items` at `0xa29120`. The wallet reader at `0x8a2490` uses five float-converted balances and numeric `stub_cap_reached` under `wallet`. The stock roster path retains the eight metadata attributes at `0x14894c0`.

The script-only set is `arena_season.view`, `arena_squad.change`, `arena_squad.creation_card_picks`, `arena_squad.creation_pick_a_card`, `arena_squad.delete`, `arena_squad.dupe`, `arena_squad.rarity_counts`, `arena_squad.rename`, `arena_team.check_arena_state`, `arena_team.get_season_rewards`, `compendium.view` and `mlb_quest.trigger`. The current fixtures follow the screen paths available for those routes. Guest acceptance and the response shapes for populated content remain open.

## Request coverage

| Screen | Requests |
|---|---|
| `dd_CreateDraft` | `arena_squad.creation_card_picks`, `arena_squad.creation_pick_a_card`, `playnow_settings.view` |
| `dd_EditTeam` | `arena_audio.view`, `arena_team.create`, `arena_team.edit_team`, `arena_team.update_uniform`, `arena_team.view` |
| `dd_MySquad` | `arena_squad.assign_player`, `arena_squad.change`, `arena_squad.delete`, `arena_squad.dupe`, `arena_squad.filter_inventory`, `arena_squad.generate_lineup`, `arena_squad.get_filter`, `arena_squad.rarity_counts`, `arena_squad.rename`, `arena_squad.swap_player`, `arena_squad.swap_position`, `arena_squad.view_lineup`, `arena_tutorial.ping`, `mission.trigger` |
| `dd_NavDiamondDynasty` | `arena_created_player.view`, `arena_home.panels`, `arena_season.view`, `arena_squad.generate_lineup`, `arena_team.check_arena_state`, `arena_team.get_season_rewards`, `arena_team.view`, `arena_tutorial.check_y2y`, `arena_tutorial.debug.advance`, `arena_tutorial.debug.complete`, `arena_tutorial.debug.reset`, `arena_tutorial.get_user_progress`, `arena_tutorial.ping`, `arena_tutorial.singles_mission.view_groups`, `arena_tutorial.singles_mission.view_missions`, `arena_tutorial.singles_mission.view_sets`, `arena_tutorial.singles_mission.view_situations`, `mlb_players.original_teams`, `mlb_quest.trigger`, `playnow_settings.view`, `textures.screen` |
| `dd_createdplayer` | `arena_created_player.view` |
| `ol_CardCollection` | `arena_tutorial.ping`, `dynamic_tiles.view`, `inventory.client`, `inventory.quick_sell`, `inventory.view_collection`, `mlb_master.debug_operation`, `mlb_quest.trigger`, `show_shop_product.redeem_all`, `universal_profile.update_currency` |
| `ol_Collections` | `arena_tutorial.ping`, `collection.advance`, `collection.view`, `collection.view_collections`, `collection.view_groups`, `mission.trigger`, `mlb_master.debug_operation`, `universal_profile.update_currency` |
| `ol_DailyLogin` | `mlb_login.check_daily`, `player_profile.survey_says` |
| `ol_LoginMisc` | `content_update.latest`, `content_update.latest_retirement` |
| `ol_MissionExchange` | `mission.advance`, `mission.view_exchange`, `universal_profile.update_currency` |
| `ol_MissionGroup` | `mission.view_group`, `mission.view_groups`, `mlb_master.debug_operation` |
| `ol_Missions` | `mission.discard`, `mission.view_slots`, `mlb_master.debug_operation` |
| `ol_OnlineEntry` | `inventory.client`, `inventory.view`, `mlb_login.post_update`, `universal_profile.update`, `universal_profile.update_currency` |
| `ol_Program` | `arena_tutorial.ping`, `arena_tutorial.singles_mission.view_situations`, `mlb_master.debug_operation`, `program.view`, `singles_mission.reset_mission`, `singles_mission.view_missions_by_ids`, `singles_mission.view_progress` |
| `ol_ProgramGroups` | `arena_tutorial.ping`, `compendium.view`, `mlb_master.debug_operation`, `program.list` |
| `ol_RewardPopup` | `arena_squad.assign_player`, `arena_squad.view_lineup`, `inventory.check_for_rewards`, `inventory.quick_sell`, `marketplace.submit_order`, `universal_profile.update_currency` |

The adjacent editor routes `arena_team.upload_creation`, `arena_team.view_uniform`, `arena_team.update_uniform_id`, `arena_team.update_stadium`, `arena_team.update_home_stadium`, `arena_buy_stadiums.unlocked_stadiums`, `arena_buy_stadiums.unlocked_stadiums2` and `player.view_unlocks` also receive replies.

## Cards and Phase 2

`--collection all` grants one of every card in a supplied local `--card-catalog` file. `--collection fresh` grants only records marked `starter: true` after team creation. Both operate by item ID, so retries and restarts preserve quantities. An existing profile keeps its saved collection when the setting changes.

The catalogue is a JSON array. Each row supplies numeric `id`, `roster_player_id`, `team_id`, `position` and `rarity_id`, with optional verified item attributes and a Boolean `starter` field. The disc roster gives player records. The existing item research still needs its item-UUID-to-native-ID crosswalk. Without the catalogue, the hub fixtures contain an empty inventory, one empty squad, and no available collections, missions, or programs. [Item research](../../reports/show20/dd-research/sources.md)

Phase 2 needs that crosswalk, full per-card ratings and appearance fields, starter batting and pitching slots, and definitions for rewards, program stages, missions and collection membership. Catalogue ownership currently feeds the inventory and rarity readers. Lineup placement, on-field attributes and logo retrieval need separate verification.

## Imported special cards (opt-in, set 0.1.1)

The disc catalogue lacks about 360 special editions that the 2020 live game added. `card_import.py` lets a player build them locally. It ships only a list of facts that identify each card: the ShowZone page slug, the official item UUID, a Wayback Machine capture timestamp and the disc player to clone. It ships no ratings, names or biographies.

- **Endpoint.** Each card is read from the Wayback Machine's replay of a showzone.gg card page, `https://web.archive.org/web/<capture>id_/https://showzone.gg/players/<slug>`. Only redirects to another capture of the same page are followed. Players who run the import should mind the Internet Archive's terms of use and showzone.gg's terms. The import is a one-time personal download, run only when the player asks for it.
- **Pace.** One request at a time, 3–5 s apart, with a generic `User-Agent` that carries no personal details. A 429, a 5xx or a timeout backs off exponentially (5, 10, 20 and 40 s, longer when `Retry-After` asks for it). After five failed tries on one page the import stops with exit code 2 and keeps every finished page. A full run takes about 30 minutes.
- **Command.** `python -u card_import.py import-cards --install <install root> [--pictures]`, with the server folder as the working directory. `--pictures` is accepted and ignored. Card art, appearance, animations and pitches come from the player's own game files. Output is `import: page 0/M`, then `import: page N/M` after every page (cached pages count, so a resumed run starts at its real position), an optional `import: reused K pages from an earlier import` and `import: done <count> cards`. Errors go to stderr as `import: network error: …` or `import: …`. Exit codes are 0 complete, 2 network failure and 1 for any other failure.
- **Cache.** `<install>/data/import-cache/showzone-pages/<uuid>.json` holds one extracted record per page, written atomically, so the process can be stopped at any moment and a rerun replays those pages with no network. A finished run writes `<install>/data/import-cache/<UTC date>/showzone-cards.json` and then `manifest.json` with `{"complete": true, "cards": <count>, "date": "<YYYY-MM-DD>", "finished_utc": "<ISO>"}`. The count is the cards whose disc player is in the install's catalogue (`data/profiles/default/server/catalogue-local.json`) once that exists.
- **Ratings mapping.** ShowZone stores 12 of its 27 rating fields under shifted names. Contact and power left/right are swapped. Its `pitching_clutch`, `hits_per_bf`, `k_per_bf`, `bb_per_bf` and `hr_per_bf` hold our `hits_per_bf`, `k_per_bf`, `bb_per_bf`, `hr_per_bf` and `pitching_clutch`. Its `pitch_velocity`, `pitch_control` and `pitch_movement` hold our `pitch_control`, `pitch_movement` and `pitch_velocity`. Its `hitting_durability` feeds `durability`. Empty or 0 values, the pitching block of hitters and the durability of pitchers keep the base card's value.
- **Server merge.** At start the server reads the newest complete import. Under the launcher it finds `<install>/data/import-cache` from its profile folder `<install>/data/profiles/default/server/profiles`. Elsewhere `--import-cache <folder>` names it. Each card is an INFERRED stand-in: a copy of its disc player's card, keeping appearance, animations, art handles, pitch arsenal and quirks, with the archived OVR, ratings, edition and edition id, club, rarity and positions laid over it. Stand-ins live only in memory, so the catalogue files never change. Their item ids are 1,100,000,000 + (first 8 hex digits of the UUID mod 400,000,000), which keeps them stable between imports and clear of disc cards (1,000,000 + roster id), archived cards (2,000,000 to 1,001,999,999) and pack offers (from 1,600,000,000). The server keeps each card's source URL and capture timestamp.
- **Obtaining them.** Stand-ins join the existing series and name pools by edition: the Topps Now, Monthly Awards, Postseason, Players League, Home Run Derby and inning boss/henchman choice packs, Flashbacks and the special Diamond fallbacks. Four packs appear only when an import supplies their cards: Prestige Choice (9,000), Future Stars and Prospect Choice (3,200), Home Run Derby Archive Choice (4,500) and Special Editions Choice (4,000). Collections gain a Special Editions group with one collection per imported series. These collections give no reward. Without a complete import, replies, packs and collections are unchanged, and `disabled-replies.json` stays the baseline.

## Live ratings download and download changes (opt-in, set 0.1.2)

- **Two independent downloads.** `import-cards` (360 card pages, unchanged command) and `import-ratings` (464 Live Series pages), both run as `python -u card_import.py <action> --install <install root> [--pictures]` with the server folder as the working directory; `--pictures` is ignored. Either can be skipped. `RATINGS_LIST` ships only facts: page slug, official item UUID, capture timestamp and the disc Live item id to update. One mapping is a surname change (Dee Strange-Gordon is Dee Gordon on the 2020 disc). Rows whose archived player is a different person, or whose archived card is a hitter on a disc pitcher, are left out.
- **Fetching.** Raw `id_` snapshot URLs from the shipped timestamps, at most two requests in flight, each followed by a 3–5 s pause, shared back-off on 429/5xx honouring `Retry-After`. Three network failures in a row pause the run. Measured on 2026-12-05 (no 429s): about 20 min for cards and 27 min for ratings on a fresh install.
- **Resume.** Every page, progress file and manifest is written atomically, so a kill at any point loses at most the page in flight. Each action replays its own page cache (`import-cache/showzone-pages/`, `import-cache/showzone-live-pages/`) without network.
- **Output.** Every page prints `import: page N/M` and one `progress: {"step":"cards"|"ratings","done":N,"total":M,"failed":F,"eta_s":S|null,"elapsed_s":E}` line (compact JSON). A run with gaps prints `import: N of M <step> pages done, run again to get the rest`. The last line is `import: done C cards` or `import: done C ratings`.
- **Exit codes.** 0 when every page is cached or is missing from the archive (no card data, no capture); the record is published with `missing` set. 2 when pages are still pending because of network failures; no new record is published and a rerun fetches only those pages. 1 for any other failure.
- **Records.** Cards: `import-cache/<UTC date>/manifest.json` as before, plus `cards_by_version` (`"1.00"`, `"1.08"`); before the first Play the count is the 1.00 count (one card's base exists only in 1.08). Ratings: `import-cache/ratings/<UTC date>/manifest.json` with `complete`, `date`, `ratings`, `finished_utc` and `missing`, written last.
- **Server merge.** At start the server overlays the newest complete ratings record on the matching disc Live cards in memory: ratings (same field mapping as above) and OVR; ids, teams, positions, hands, art, pitches and rarity stay. The catalogue files never change. Without a record nothing changes and `disabled-replies.json` stays the baseline.

## Two-way cards and role changes (set 0.1.3)

- **Optional modes on by default.** Conquest, Exchanges and Showdown are served unless switched off: `--enable` defaults to all of them, `--disable MODE[,MODE...]` or `--enable none` turns them off, and the server logs `[show20] modes=...` at start. The launcher passes no mode switches, so players get all three.

- **List modes.** A `RATINGS_LIST` row may end with a mode. `hitter` turns the disc card into a position player at the archived primary position, with its field secondaries and the archived hitting ratings and OVR (Cronenworth, a reliever on the March 2020 disc, plays 2B in the 2020 season). `two-way` lays only the hitting, fielding and baserunning fields over the disc card and keeps its pitching, role and OVR (Ohtani).
- **Squads.** A pitcher card with at least one field position among its secondaries is two-way: besides its pitching group it may fill the lineup at DH or a listed field position, and the bench, and the card picker offers it there. A player still fills one squad slot. Squad averages count him once: as a hitter when he is in the lineup or bench, as a pitcher when he is on the staff.
- **In game.** Play vs CPU uses the no-DH batting order, so a two-way card bats from a field slot; the pregame lineup lists that row as "Random Pitcher", the label the client uses for pitcher cards there, while the at-bat shows the player.
- **List fingerprint.** The ratings manifest also records `list_sha256`, a SHA-256 of the ordered `RATINGS_LIST` facts and modes; `python card_import.py ratings-list-sha256` prints the installed server's value. A launcher can compare the two to offer the ratings download again when a newer server's list changes. A player can also rerun it with **Download special cards**: cached pages are reused and only new pages are fetched.
- **Saved squads.** If a reliever card becomes a hitter, a saved bullpen slot holding it is refilled with the best owned, unused reliever at load; the card stays in the collection.

## 2020 season content (set 0.1.4)

- **Modules.** `april_content.py` (2nd Inning program 10102, Kaline/Gibson/Posada Player Programs 10202-10204, April Monthly Awards 10301), `may_content.py` (3rd Inning program 10103, Hernandez/Dawson Player Programs, May Monthly Awards) and `topps_content.py` (Topps Now September 11 Moments set 61320 and its choose-three pack). Modes `april-content`, `may-content` and `topps-content` are on by default with conquest, exchanges and showdown; `--disable` or `--enable none` switches them off, and with every mode off the replies match `disabled-replies.json`. Sets whose cards are not in the installed catalogue are left out.
- **Inning credit.** A finished Play vs CPU game credits the 1st, 2nd and 3rd Inning programs at the same time, each on its own ladder (retail may have credited only the current inning; unverified). After each ladder's last tier, every further 100 stars pays five Show packs.
- **Player Programs and Monthly Awards.** Short local Moments plus one All-Star-or-higher win against a named club; stage locks gate the Monthly tracks. Program and Moment structure follows contemporary guides; local starts and objectives are marked INFERRED in the source.
- **Reward cards.** Each named reward prefers an imported special edition (card_import.py) and falls back to the same player's disc card, marked INFERRED, where the 2020 edition is not archived. The 3rd Inning Henchman Choice Pack offers Sutter and Griffey Sr.
- **Art.** On 1.08 the 3rd Inning program tile uses the game's `COLLECT_3RDINNING` image; 1.00 uses generic program art.
- **Names.** Situation and Moment names are sent as UTF-8 text: a JSON unicode escape in a name stalls the 01.00 situations reader and blanks the Moments sets screen.

## User Settings

Leaving User Settings (`UserSettingsMain`) sends `player_profile.update`. Its handler at `0x8382e0` reads no reply fields, since the field census lists none for it. The Show 23 server answers the same route with the empty reply. The server now returns `<response/>` with status 0. Before this change the route went unanswered and the client showed a server error. The settings stay in the client's own save.

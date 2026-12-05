"""Opt-in import of archived Show 20 special cards for the local server.

Usage (run by the launcher with the server folder as the working directory):

    python -u card_import.py import-cards --install <install root> [--pictures]

The curated list CARD_LIST (end of this file) names 360 special editions that are missing from the
disc catalogue. It holds only facts that identify each page: the ShowZone page slug, the official
item UUID (the ShowZone card id is the UUID plus "-20"), a Wayback Machine capture timestamp and
the disc player to clone. No ratings, names or biographies are shipped. This
script reads each page from the Wayback Machine's replay of showzone.gg
(https://web.archive.org/web/<capture>id_/https://showzone.gg/players/<slug>), one request every
3-5 seconds, and keeps what it extracts in <install>/data/import-cache/. --pictures is accepted
for the launcher and ignored: card art comes from the player's own game files.

The server merges a complete import at start (merge_stand_ins). Each card is an INFERRED local
stand-in: the disc player's card (appearance, animations, art handles, pitches, quirks) with the
archived OVR, ratings, edition, team, rarity and positions laid over it.

Exit codes: 0 complete, 2 network failure (pages kept, rerun resumes), 1 any other failure.
"""

import argparse
import datetime
import json
import os
import random
import re
import sys
import time
import uuid as uuidlib
import zlib
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

# Embedded Python omits the script directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cards import PITCH_ROLES, PITCHER_RATINGS, POSITIONS, RATINGS, fallback_rarity, pack_ratings  # noqa: E402

CACHE = Path("data") / "import-cache"
SERVER_DATA = Path("data") / "profiles" / "default" / "server"
PAGES = "showzone-pages"
CARDS_FILE = "showzone-cards.json"
RECORD_FORMAT = 1
DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
UUID = re.compile(r"[0-9a-f]{32}\Z")
SLUG = re.compile(r"20-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
CAPTURE = re.compile(r"\d{14}\Z")
ORIGINAL = "https://showzone.gg/players/{slug}"
REPLAY = "https://web.archive.org/web/{capture}id_/https://showzone.gg/players/{slug}"
REDIRECT = re.compile(r"https://web\.archive\.org/web/(\d{14})(?:id_)?/https?://(?:www\.)?showzone\.gg/players/"
                      r"(20-\d{2}-[a-z0-9-]+)\Z")
USER_AGENT = "show20-local-card-import/0.1.1"
MAX_PAGE = 8 * 1024 * 1024
TIMEOUT = 60
TRIES = 5
PAUSE = (3.0, 5.0)

# Local item IDs for stand-ins (documented in dd-entry.md). Disc cards use 1,000,000 + roster id,
# archived official cards 2,000,000 to 1,001,999,999, pack offers and instances 1.6e9 and above.
STAND_IN_BASE = 1_100_000_000
STAND_IN_SPAN = 400_000_000

# ShowZone keeps 12 of its 27 rating fields under shifted names, checked against the official item
# pages of cards in the local catalogue: contact and power left/right are swapped, the per-9
# pitching block is rotated by one and velocity, control and movement are rotated.
RATING_MAP = (
    ("contact_left", ("contact_right",)), ("contact_right", ("contact_left",)),
    ("power_left", ("power_right",)), ("power_right", ("power_left",)),
    ("plate_vision", ("plate_vision",)), ("plate_discipline", ("plate_discipline",)),
    ("batting_clutch", ("batting_clutch",)), ("bunting_ability", ("bunting_ability",)),
    ("drag_bunting_ability", ("drag_bunting_ability",)),
    ("hitting_durability", ("hitting_durability", "durability")),
    ("fielding_ability", ("fielding_ability",)), ("arm_strength", ("arm_strength",)),
    ("arm_accuracy", ("arm_accuracy",)), ("reaction_time", ("reaction_time",)),
    ("blocking", ("blocking",)), ("speed", ("speed",)),
    ("baserunning_ability", ("baserunning_ability",)),
    ("baserunning_aggression", ("baserunning_aggression",)),
    ("stamina", ("stamina",)),
    ("pitching_clutch", ("hits_per_bf",)), ("hits_per_bf", ("k_per_bf",)),
    ("k_per_bf", ("bb_per_bf",)), ("bb_per_bf", ("hr_per_bf",)),
    ("hr_per_bf", ("pitching_clutch",)),
    ("pitch_velocity", ("pitch_control",)), ("pitch_control", ("pitch_movement",)),
    ("pitch_movement", ("pitch_velocity",)),
    ("pitching_durability", ()),  # always 0 in ShowZone's Show 20 data
)
RATING_FIELDS = tuple(field for _, fields in RATING_MAP for field in fields)
PITCHING_FIELDS = {"stamina", "pitching_clutch", "hits_per_bf", "k_per_bf", "bb_per_bf", "hr_per_bf",
                   "pitch_velocity", "pitch_control", "pitch_movement"}
RARITY = {"Common": 0, "Bronze": 1, "Silver": 2, "Gold": 3, "Diamond": 4}
# Series ids from the archived market filter, under the labels the local catalogue uses.
SERIES = {
    "Rookie": ("Rookie", 10001), "Breakout": ("Breakout", 10002), "Veteran": ("Veteran", 10003),
    "All-Star": ("All-Star", 10004), "Awards": ("Awards", 10005), "Postseason": ("Postseason", 10006),
    "Monthly Awards": ("Monthly Awards", 10007), "Future Stars": ("Future Stars", 10008),
    "Signature": ("Signature", 10009), "Face of the Franchise": ("Faces of the Franchise", 10012),
    "Prime": ("Prime", 10013), "Prospect": ("Prospect", 10015), "Prestige": ("Prestige", 10016),
    "Topps Now": ("Topps Now", 10017), "Finest": ("Finest", 10018), "Players League": ("Players League", 10019),
    "Home Run Derby": ("Home Run Derby", 10021), "2020 Postseason": ("2020 Postseason", 10022),
}
TEAM_NAMES = {"Guardians": "Indians"}
FIELD_POSITIONS = POSITIONS[1:9]
CARD_POSITIONS = POSITIONS[1:] + PITCH_ROLES
TEXT = re.compile(r"[A-Za-z0-9 .&'-]{1,40}\Z")

_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_NEXT_F = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', re.S)


class NetworkError(Exception):
    pass


class BadPage(ValueError):
    pass


def install_paths(install):
    """The import cache and the launcher-run server's data folder inside an install."""
    install = Path(install)
    return install / CACHE, install / SERVER_DATA


def cache_from_profile_dir(profile_dir):
    """<install>/data/import-cache for the launcher layout <install>/data/profiles/default/server/profiles."""
    state = Path(profile_dir).parent
    if (state.name == "server" and state.parent.parent.name == "profiles"
            and state.parent.parent.parent.name == "data"):
        return state.parent.parent.parent / "import-cache"
    return None


def stand_in_id(item_uuid):
    return str(STAND_IN_BASE + int(item_uuid[:8], 16) % STAND_IN_SPAN)


def original_url(entry):
    return ORIGINAL.format(slug=entry["slug"])


def replay_url(entry):
    return REPLAY.format(capture=entry["capture"], slug=entry["slug"])


def load_list(text=None):
    """The curated list as entries: id, slug, uuid, capture and base (a disc card's item id)."""
    lines = [line.split() for line in (CARD_LIST if text is None else text).splitlines() if line.strip()]
    if not 0 < len(lines) <= 5000:
        raise ValueError("invalid special card list")
    entries, seen, ids = [], set(), set()
    for fields in lines:
        if (len(fields) != 4 or not SLUG.fullmatch(fields[0]) or not UUID.fullmatch(fields[1])
                or not CAPTURE.fullmatch(fields[2]) or not fields[3].isdigit()
                or not 1_000_000 < int(fields[3]) < 2_000_000):
            raise ValueError("invalid special card list entry")
        entry = {"id": fields[1] + "-20", "slug": fields[0], "uuid": fields[1], "capture": fields[2],
                 "base": int(fields[3])}
        entries.append(entry)
        if entry["uuid"] in seen or stand_in_id(entry["uuid"]) in ids:
            raise ValueError("duplicate special card list entry")
        seen.add(entry["uuid"])
        ids.add(stand_in_id(entry["uuid"]))
    return entries


def parse_html(html):
    """The page's player object, from either archived page format, or None."""
    found = _NEXT_DATA.search(html)
    if found:
        try:
            player = (json.loads(found.group(1)).get("props") or {}).get("pageProps", {}).get("player")
        except (ValueError, AttributeError):
            player = None
        if isinstance(player, dict) and player.get("card_id"):
            return player
    chunks = _NEXT_F.findall(html)
    if chunks:
        parts = []
        for chunk in chunks:
            try:
                parts.append(json.loads('"' + chunk + '"'))
            except ValueError:
                parts.append("")
        stream = "".join(parts)
        start = stream.find('{"player":{"card_id"')
        if start >= 0:
            try:
                found, _ = json.JSONDecoder().raw_decode(stream, start)
            except ValueError:
                return None
            player = found.get("player") if isinstance(found, dict) else None
            if isinstance(player, dict):
                return player
    return None


def rating(value):
    """A 1-125 rating, or None for ShowZone's 0 or empty ("keep the base card's value")."""
    if type(value) is int and 0 < value <= 125:
        return value
    return None


def extract(player, entry, capture, fetched):
    """Reduce a page's player object to a stand-in record with the corrected field mapping."""
    if player.get("card_id") != entry["id"] or player.get("tsn_id") not in (None, entry["uuid"]):
        raise BadPage("page belongs to a different card")
    position = player.get("display_position")
    if position not in CARD_POSITIONS:
        raise BadPage("page has no card position")
    pitcher = position in PITCH_ROLES
    ratings = {}
    for source, fields in RATING_MAP:
        for field in fields:
            value = rating(player.get(source))
            if (not pitcher and field in PITCHING_FIELDS) or (pitcher and field in ("hitting_durability", "durability")):
                value = None
            ratings[field] = value
    secondary = player.get("display_secondary_positions") or []
    team = player.get("team") or ""
    record = {
        "format": RECORD_FORMAT, "uuid": entry["uuid"], "id": entry["id"], "slug": entry["slug"],
        "base": entry["base"], "ovr": player.get("overall"), "rarity": player.get("rarity"),
        "series": player.get("series"), "team": TEAM_NAMES.get(team, team), "position": position,
        "secondary": [pos for pos in secondary if pos in CARD_POSITIONS] if isinstance(secondary, list) else [],
        "pitcher": pitcher, "ratings": ratings,
        "source_url": original_url(entry), "replay_url": REPLAY.format(capture=capture, slug=entry["slug"]),
        "capture": capture, "fetched_utc": fetched,
    }
    return validate_record(record)


def validate_record(record, entry=None):
    """Check a cached or imported record before it is used. Raises BadPage."""
    try:
        ok = (isinstance(record, dict) and record.get("format") == RECORD_FORMAT
              and isinstance(record.get("uuid"), str) and UUID.fullmatch(record["uuid"])
              and record.get("id") == record["uuid"] + "-20"
              and isinstance(record.get("slug"), str) and SLUG.fullmatch(record["slug"])
              and type(record.get("base")) is int and 1_000_000 < record["base"] < 2_000_000
              and type(record.get("ovr")) is int and 1 <= record["ovr"] <= 99
              and record.get("rarity") in RARITY
              and isinstance(record.get("series"), str) and TEXT.fullmatch(record["series"])
              and isinstance(record.get("team"), str) and (record["team"] == "" or TEXT.fullmatch(record["team"]))
              and record.get("position") in CARD_POSITIONS
              and isinstance(record.get("secondary"), list) and len(record["secondary"]) <= 12
              and all(pos in CARD_POSITIONS for pos in record["secondary"])
              and record.get("pitcher") is (record["position"] in PITCH_ROLES)
              and isinstance(record.get("ratings"), dict) and set(record["ratings"]) == set(RATING_FIELDS)
              and all(value is None or (type(value) is int and 0 < value <= 125) for value in record["ratings"].values())
              and isinstance(record.get("capture"), str) and CAPTURE.fullmatch(record["capture"])
              and record.get("source_url") == ORIGINAL.format(slug=record["slug"])
              and record.get("replay_url") == REPLAY.format(capture=record["capture"], slug=record["slug"])
              and isinstance(record.get("fetched_utc"), str) and len(record["fetched_utc"]) <= 40)
    except (TypeError, AttributeError, KeyError):
        ok = False
    if not ok:
        raise BadPage("invalid special card record")
    if entry is not None:
        if any(record[key] != entry[key] for key in ("uuid", "id", "slug")):
            raise BadPage("cached record belongs to a different list entry")
        # The list chooses the disc player, so a later list can re-base a cached page.
        record = dict(record, base=entry["base"])
    return record


class ArchiveRedirect(HTTPRedirectHandler):
    """Follow the archive's redirect to a nearby capture of the same page, nothing else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = REDIRECT.fullmatch(req.full_url), REDIRECT.fullmatch(newurl)
        if not old or not new or old.group(2) != new.group(2):
            raise BadPage("unexpected redirect away from the archived page")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_body(reply):
    data = reply.read(MAX_PAGE + 1)
    if len(data) > MAX_PAGE:
        raise BadPage("archived page exceeds the size limit")
    if (reply.headers.get("Content-Encoding") or "").lower() == "gzip":
        inflate = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            data = inflate.decompress(data, MAX_PAGE + 1)
        except zlib.error as error:
            raise BadPage("archived page is not valid gzip") from error
        if len(data) > MAX_PAGE or inflate.unconsumed_tail:
            raise BadPage("archived page exceeds the size limit")
    return data


class Fetch:
    """One archive request at a time, 3-5 s apart, with exponential back-off on refusals."""

    def __init__(self, *, sleep=time.sleep, clock=time.monotonic, pause=PAUSE, tries=TRIES, opener=None):
        self.sleep = sleep
        self.clock = clock
        self.pause = pause
        self.tries = tries
        self.opener = opener or build_opener(ArchiveRedirect())
        self.last = None

    def wait(self):
        if self.last is not None:
            self.sleep(max(0.0, random.uniform(*self.pause) - (self.clock() - self.last)))

    def __call__(self, url):
        """Returns (final URL, body), or None when the archive has no such capture."""
        delay = 5
        for attempt in range(1, self.tries + 1):
            self.wait()
            try:
                request = Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
                with self.opener.open(request, timeout=TIMEOUT) as reply:
                    return reply.geturl(), read_body(reply)
            except HTTPError as error:
                error.close()
                if error.code in (404, 410):
                    return None
                if error.code != 429 and error.code < 500:
                    raise NetworkError(f"HTTP {error.code}") from None
                problem = f"HTTP {error.code}"
                after = (error.headers.get("Retry-After") or "") if error.headers else ""
                wait = min(max(delay, int(after)), 600) if after.isdecimal() else delay
            except (URLError, TimeoutError, ConnectionError, HTTPException, OSError) as error:
                if isinstance(error, URLError) and isinstance(error.reason, BadPage):
                    raise error.reason from None
                problem = str(getattr(error, "reason", error)) or type(error).__name__
                wait = delay
            finally:
                # The pause runs from the end of one request to the start of the next.
                self.last = self.clock()
            if attempt == self.tries:
                raise NetworkError(f"{problem} after {self.tries} tries")
            self.sleep(wait)
            delay *= 2
        raise NetworkError("no reply")


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.{uuidlib.uuid4().hex}.part")
    try:
        with part.open("xb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(part, path)
    finally:
        try:
            part.unlink()
        except FileNotFoundError:
            pass


def write_json(path, value):
    atomic_write(path, (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))


def read_cached(path, entry):
    try:
        return validate_record(json.loads(path.read_text(encoding="utf-8")), entry)
    except (OSError, ValueError):
        return None


def disc_bases(install):
    """Disc card ids of the install's server catalogue, or None before its first Play."""
    _, server = install_paths(install)
    try:
        records = json.loads((server / "catalogue-local.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(records, list):
        return None
    return {row.get("id") for row in records if isinstance(row, dict)}


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def import_cards(install, *, entries=None, fetch=None, output=print, now=utc_now):
    """Fetch or replay every listed page, then write the dated completion record. Returns the card count."""
    install = Path(install)
    if not install.is_dir():
        raise ValueError("the install folder does not exist")
    entries = load_list() if entries is None else entries
    fetch = fetch or Fetch()
    cache, _ = install_paths(install)
    pages = cache / PAGES
    pages.mkdir(parents=True, exist_ok=True)
    total = len(entries)
    cached = [read_cached(pages / f"{entry['uuid']}.json", entry) for entry in entries]
    reused = sum(record is not None for record in cached)
    if reused:
        output(f"import: reused {reused} pages from an earlier import")
    records, skipped = [], 0
    for number, (entry, record) in enumerate(zip(entries, cached), 1):
        if record is None:
            try:
                fetched = fetch(replay_url(entry))
            except BadPage as error:
                print(f"import: skipped {entry['slug']}: {error}", file=sys.stderr, flush=True)
                fetched = False
            stamp = now().isoformat()
            if fetched:
                final, body = fetched
                match = REDIRECT.fullmatch(final or "")
                capture = match.group(1) if match and match.group(2) == entry["slug"] else entry["capture"]
                try:
                    player = parse_html(body.decode("utf-8", "replace"))
                    if player is None:
                        raise BadPage("page has no card data")
                    record = extract(player, entry, capture, stamp)
                except BadPage as error:
                    print(f"import: skipped {entry['slug']}: {error}", file=sys.stderr, flush=True)
                else:
                    write_json(pages / f"{entry['uuid']}.json", record)
            elif fetched is None:
                print(f"import: skipped {entry['slug']}: no archived capture", file=sys.stderr, flush=True)
        if record is not None:
            records.append(record)
        else:
            skipped += 1
        output(f"import: page {number}/{total}")
    bases = disc_bases(install)
    count = sum(bases is None or record["base"] in bases for record in records)
    finished = now()
    day = finished.date().isoformat()
    folder = cache / day
    write_json(folder / CARDS_FILE, records)
    write_json(folder / "manifest.json", {
        "complete": True, "cards": count, "date": day, "finished_utc": finished.isoformat(),
        "records": len(records), "skipped": skipped, "pages": total,
        "source": "web.archive.org replay of showzone.gg card pages",
    })
    output(f"import: done {count} cards")
    return count


def load_imported(cache):
    """Records of the newest complete import under an import-cache folder: (date, records) or None."""
    cache = Path(cache) if cache is not None else None
    if cache is None or not cache.is_dir():
        return None
    for folder in sorted((path for path in cache.iterdir() if DATE.fullmatch(path.name)), reverse=True):
        try:
            manifest_path = folder / "manifest.json"
            if manifest_path.stat().st_size > 64 * 1024:
                continue
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict) or manifest.get("complete") is not True or manifest.get("date") != folder.name:
                continue
            rows = json.loads((folder / CARDS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(rows, list) or len(rows) > 5000:
            continue
        records = []
        for row in rows:
            try:
                records.append(validate_record(row))
            except BadPage:
                continue
        return folder.name, records
    return None


def _club_ids(catalog):
    clubs = {}
    for card, _ in catalog.values():
        team = card.get("team_id", "")
        if team.isdigit() and int(team) < 30 and card.get("team_name"):
            clubs.setdefault(card["team_name"], team)
    return clubs


def merge_stand_ins(catalog, records):
    """Add INFERRED stand-ins to an in-memory catalogue. Returns {item id: provenance}.

    Each clones its disc player's card and overlays the archived OVR, ratings (empty or 0 keeps
    the base value), edition, team, rarity and positions. The base catalogue files are not touched.
    """
    clubs = _club_ids(catalog)
    known = {card.get("uuid") for card, _ in catalog.values()}
    added = {}
    for record in records:
        item = stand_in_id(record["uuid"])
        entry = catalog.get(str(record["base"]))
        if item in catalog or record["uuid"] in known or entry is None:
            continue
        base = entry[0]
        try:
            _, pitch_types, pitcher_ratings = base["player_attributes"].split("|")
            pitch = bytes(int(value) for value in (pitch_types + "," + pitcher_ratings).split(","))
        except (KeyError, ValueError):
            continue
        if len(pitch) != 30 or not all(field in base for field in RATINGS + PITCHER_RATINGS):
            continue
        card = dict(base)
        for field, value in record["ratings"].items():
            if value is not None:
                card[field] = value
        label, series_id = SERIES.get(record["series"], (record["series"], 0))
        card.update(id=item, actionshot_id=item, uuid=record["uuid"], rank=record["ovr"],
                    rarity_id=RARITY.get(record["rarity"], fallback_rarity(record["ovr"])),
                    series=label, series_name=label, series_id=series_id)
        team = clubs.get(record["team"])
        if team is not None:
            card.update(team_id=team, team_name=record["team"])
            card.pop("card_team_id", None)
            card.pop("card_team_name", None)
        position = record["position"]
        base_pitcher = base.get("position") == "0"
        if record["pitcher"] == base_pitcher or position in base.get("display_secondary_positions", "").split(","):
            if record["pitcher"]:
                card.update(position=0, role=PITCH_ROLES.index(position), display_position=position)
            else:
                secondary = [pos for pos in dict.fromkeys(record["secondary"]) if pos in FIELD_POSITIONS and pos != position]
                card.update(position=POSITIONS.index(position), role=7, display_position=position,
                            display_secondary_positions=",".join(secondary))
                for name in FIELD_POSITIONS:
                    card["secondary_pos_" + name.lower()] = "true" if name in secondary else "false"
        pack_ratings(card, pitch)
        catalog[item] = ({key: str(value) for key, value in card.items()}, False)
        known.add(record["uuid"])
        added[item] = {"source_url": record["source_url"], "replay_url": record["replay_url"],
                       "capture": record["capture"], "base": str(record["base"]), "series": label}
    return added


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Exit status 2 means a network failure to the launcher.
        self.print_usage(sys.stderr)
        self.exit(1, f"import: {message}\n")


def main(argv=None):
    parser = _Parser(description="Download archived Show 20 special cards for the local server.")
    parser.add_argument("action", choices=("import-cards",))
    parser.add_argument("--install", type=Path, required=True)
    parser.add_argument("--pictures", action="store_true", help="Accepted and ignored; art comes from the game files")
    args = parser.parse_args(argv)
    try:
        import_cards(args.install, output=lambda line: print(line, flush=True))
    except NetworkError as error:
        print(f"import: network error: {error}", file=sys.stderr, flush=True)
        return 2
    except (OSError, ValueError) as error:
        print(f"import: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


# The curated list: ShowZone page slug, official item UUID, Wayback capture timestamp, and the local
# item id of the disc card to clone (1,000,000 + disc roster id). Pages are read from
# https://web.archive.org/web/<capture>id_/https://showzone.gg/players/<slug>. Base players were
# chosen by pitcher or hitter, throwing and batting hand and height, then by era: youngest body for
# Rookie, Breakout, Future Stars and Prospect, oldest for Veteran, then the card's club, the disc's
# flashback body when the Live club differs, then position.
CARD_LIST = """
20-72-rookie-carlos-gonzalez 285440c1920db8887db5645e46429ac4 20250712164247 1008644
20-72-rookie-javier-baez 8a09b9e6a6b138365de11987319c4aab 20250716085907 1015338
20-72-veteran-willie-mays 0e5b1c1f07951111a99a8b8a7a6b58b1 20260311062707 1017158
20-77-breakout-dave-kingman d121a3974f89647fae51dcb8e89535a1 20251206032439 1017194
20-77-rookie-babe-ruth 1b3c1623c5c98ad8549b8f62670d1f52 20251109230404 1016860
20-78-rookie-cy-young bb10ba1898d78d59bb76db2493ca511c 20250209085035 1003014
20-78-veteran-joe-morgan 2f0033672b5d798d3367020fa452b7e3 20251114204437 1003067
20-80-all-star-mark-trumbo 3dcff227a8eb94ee8afc7c6e448d159d 20260308053344 1014236
20-80-prospect-elehuris-montero 84f3c1e3175163b2200bdf7edf808468 20250712104409 1017497
20-80-prospect-melvin-adon a622f27f01191ab3daeaa1ad9ce4453a 20250808100717 1018337
20-81-breakout-miguel-cabrera bc6f45b2a09bd321f2ed4c02b7a5d15f 20250906174123 1016821
20-81-prospect-alex-faedo 7f06e90b62b8a276308c2756f5afd601 20250913143029 1018542
20-81-prospect-colton-welker ba1022548d8bc253f6dda3144cd11ede 20250710005140 1018083
20-81-prospect-cristian-javier 38c6bc5cf8aad6cd719ffae73bd4190a 20250214043538 1017406
20-81-prospect-david-peterson 2c2cd764c0de1f1f43e55d4e857174ca 20241212164017 1017983
20-81-prospect-mickey-moniak 12c43b11e450fd5599ed3efdd71e9e7c 20260123021629 1016275
20-81-rookie-mookie-betts 23378c6c78359857cebc81724ca90516 20251009024526 1015532
20-81-veteran-ron-guidry 32c12acc9a2efc3fa896bb3ebcd47ee7 20250621171849 1008060
20-82-breakout-adam-dunn ed37d732c48f5a4376c7cd585d82ab8f 20250622184122 1001085
20-82-breakout-mark-buehrle 5d4341b5017f17d05ca411753d923463 20251010191748 1017188
20-82-prospect-estevan-florial e5c7f54c726032281c7367aea1f0d1cf 20251016092813 1016979
20-82-rookie-steve-bedrosian 0a3c2b2b0922d062bea48a0172f8025f 20250217162812 1017147
20-82-veteran-jason-kendall 438be6a47658f47479deb34f558eba4e 20251015045902 1001260
20-83-all-star-chipper-jones 28dee3e52394cbf8e862643faac6a735 20250710134526 1000761
20-83-breakout-lee-smith fafdf1720f4df1d41c6eacbd2429a06b 20241214172339 1016374
20-83-breakout-rod-carew d1bf0a6d37213953ccb7bb20ec77142d 20250614202022 1003043
20-83-loyalty-aaron-judge 58749277592511b13a3a994569b9b92e 20250615112353 1015987
20-83-postseason-johnny-damon ad041f9b96370d724c8a8400350276ed 20250615113851 1000075
20-83-prospect-adrian-morejon e52ffcd4db3508737ab74289962af746 20250122151625 1017205
20-83-prospect-bryse-wilson db86b46760e47dba2bc98b9558aa20cb 20250207081431 1016919
20-83-rookie-andrew-mccutchen 280953f246fceb4c893ffac1981e0998 20250614195923 1016848
20-83-rookie-bruce-sutter 5f68d79da98d5ad7e2fa873c8c8c0383 20260218144721 1008029
20-83-rookie-jackie-robinson cd65710fc56d8163dfaed043e4129690 20250620040140 1003011
20-83-veteran-fergie-jenkins 5e27fa9f1e017d329261a023f2400ce1 20250623161139 1003055
20-84-prospect-jesus-sanchez bea5906ae0b4563109547ec289770553 20250620131244 1018294
20-84-prospect-miguel-amaya c306791fb7d2c4488fd53630c7e5e91d 20250620050308 1016973
20-84-prospect-xavier-edwards 8e7af20b649bd58357ffc4aa7cf5e88f 20250918092403 1018010
20-84-rookie-don-sutton fea42d70f2e3905853625e0e9762120f 20250209043515 1009085
20-84-rookie-wade-boggs 19476197eb1991bedc8ce1c956fc9829 20260218093620 1015888
20-84-veteran-aj-burnett 6b9ff2319b3a1f076a994924fb764ee3 20241205215905 1000789
20-84-veteran-gary-carter 7a1e01c1f482effc90f8e7d0e2581aff 20260113001218 1015925
20-85-all-star-curtis-granderson 16db0f01adf864f5cd063e1f02371910 20250708103929 1003370
20-85-all-star-evan-longoria a7ad710353b08b3d1e7ee6daca9679cc 20260217081823 1016842
20-85-breakout-bob-gibson e6ceb6cde9578ed6229ba2da69234a14 20241212023339 1003051
20-85-breakout-george-foster ce2d2842071611e967a135538bb0b3af 20250619132931 1017190
20-85-breakout-jorge-posada 3ca2b8b0c23b708334ab580a299f1ef6 20250713141047 1000133
20-85-face-of-the-franchise-trey-mancini feee448628586b4ff2815ad9dff7313a 20250617080528 1016260
20-85-monthly-awards-adalberto-mondesi a0d5b283cb5fc43b41097fc63ce92b17 20251116000127 1016173
20-85-monthly-awards-mike-zunino e6b61cb3f6d8c2bec3f885f43ffcc11e 20250616164113 1015199
20-85-monthly-awards-ryan-zimmerman 746fa5b27a8a3fdef80f4425117c31aa 20250715131957 1003631
20-85-prospect-drew-waters 8a6a6209090b90fbc29026916155dec2 20250709033742 1017604
20-85-prospect-mitch-keller 9e229f7a96efdede103776413d997716 20260210152305 1016580
20-85-topps-now-amir-garrett e28d0039d7a780948b4c5b8400671f94 20250617162838 1016315
20-86-all-star-chris-archer af27be11d68710883283079c149c9a0b 20250709031425 1014554
20-86-all-star-gary-sheffield 9efed2e1502ab658bc39ff6d4b4f0571 20260116182933 1017302
20-86-breakout-robin-roberts ace398f5db4425ba50cef5673fbba42f 20250216185926 1017199
20-86-face-of-the-franchise-matthew-boyd 3d22c195f5defa65a63dfff0d83eff27 20250710104657 1015835
20-86-face-of-the-franchise-yoan-moncada af8f57de2e5181debd1b2fcc14790719 20251209104827 1015989
20-86-monthly-awards-brandon-crawford 52bba0492bf9dafb0adc932f95c72407 20250917213731 1014648
20-86-players-league-joey-gallo 792f8e61a6c40c26076d191daf185a31 20250617235813 1015593
20-86-postseason-al-kaline eaac44eefff218557692720f8a56af4e 20250912104838 1003056
20-86-prospect-julio-rodriguez d8bbc05a9852cf8c785e2b05c5ba1bd9 20250623163310 1018527
20-86-prospect-logan-gilbert d1c0346fd48738633f88daca7a7f59b6 20260113024552 1018512
20-86-prospect-matt-manning 3a7c2a3144427d8921928f3ab3112bf7 20250813224039 1018551
20-86-prospect-sean-murphy 7a9118e1f63540b5093abdba27ab6e07 20250907140958 1017280
20-86-prospect-sixto-sanchez 312c605d05e4be4312b951c6ad73ba48 20250209052406 1016991
20-86-rookie-felix-hernandez 40a15ab98098e23765f5fe601366d8a9 20250618000328 1003607
20-86-rookie-ryan-braun 16da233fed78660c0a49fe947c7585a2 20251015122540 1016820
20-87-all-star-cliff-floyd 9f13a20090198429dc55bc098d4463e5 20250916205636 1000858
20-87-breakout-luis-gonzalez d2a83dc418ee9d6209d8356fca703f13 20250909183837 1001367
20-87-breakout-steve-finley aba86eb7e02eae5d58f28974ec917c73 20260123210821 1001369
20-87-face-of-the-franchise-joey-votto cf9ad2ca65265e31795644dfe32958db 20260216164349 1008742
20-87-face-of-the-franchise-lorenzo-cain 66221bae97a54a1d31b0319c30437bdd 20250623162732 1014407
20-87-face-of-the-franchise-michael-conforto 75e889ffb4c956022354ba317a6626ed 20251116220525 1015652
20-87-monthly-awards-cavan-biggio 9799b6b22f21d84883c0514f307b54b5 20250422222506 1017106
20-87-postseason-mariano-rivera 6a68d56bc29b2ba7743554740e04153c 20260215210630 1017241
20-87-prospect-brendan-mckay 75e7422d583d668ff30498f5e81d133f 20260119054121 1016798
20-87-prospect-cristian-pache 0be8394f8877c4ead942672b113f81c2 20250614073404 1017598
20-87-prospect-forrest-whitley 1ccae08c176dc746f2dae273210caac8 20250124073624 1016804
20-87-prospect-michael-kopech da0945054b3ff8a44325d3507066d10d 20251117043047 1016581
20-88-breakout-keith-hernandez 35ba92dba7d4ffcb70b1815f9c0008fd 20260116192845 1016371
20-88-breakout-tom-glavine 90d2301e323b1809708324229782def2 20241207233525 1017151
20-88-face-of-the-franchise-carlos-santana b334cac4ee40f5ccda7dc3d9f1e4f388 20250617072318 1014159
20-88-face-of-the-franchise-gleyber-torres d90b1c32b55f731e8a2072bfad782fdd 20250809054036 1016278
20-88-face-of-the-franchise-justin-turner 0d21d741c65d5b132fa8db59fcf73abc 20260217084052 1014232
20-88-face-of-the-franchise-shohei-ohtani 7cc2794f14963ceaedb29d19875c950c 20250623155453 1016578
20-88-future-stars-alex-reyes f9e2f8232d4cb9a01e9e1d96f126c30c 20251216211619 1015994
20-88-monthly-awards-derek-dietrich 2fe8c763d38d70e7d3e00b95f22a48be 20250614205926 1015160
20-88-monthly-awards-tim-anderson 9f31aa0b674ca2c515ecadd7fd077bc6 20250614141526 1016117
20-88-players-league-jeff-mcneil 127f75906618c4a0d33d9188ac6df110 20260215194326 1016809
20-88-prospect-andrew-vaughn 673a52f787cc434410519234173933fc 20250916202424 1018500
20-89-all-star-omar-vizquel 51540863fba76ac6cb10eded0ff9ef7b 20250620134025 1016071
20-89-face-of-the-franchise-carlos-correa b41f25f2d24fd25be2eb239dfc275266 20250815022247 1015347
20-89-face-of-the-franchise-joey-gallo c5ee9f155fdf0ea2ce012c7ba202f373 20250818230049 1015593
20-89-face-of-the-franchise-juan-soto 30857e5c75243463e81b85b1f577993e 20250622080419 1016735
20-89-face-of-the-franchise-matt-olson e26042b30aef850d108a5014d1f3fe6c 20250807094722 1016255
20-89-face-of-the-franchise-ozzie-albies d13abd6e45a03b13d31e7d34d6f1c767 20251214040636 1016270
20-89-monthly-awards-chase-anderson ee48b036c553073e2d4ac9828ee87625 20250708111056 1015467
20-89-prospect-bobby-witt-jr 363b27721bc30b0327f475f174615752 20260308230316 1018935
20-89-prospect-jarred-kelenic abe7868349df7ee546f08c7b17837400 20250916141605 1018515
20-89-prospect-nate-pearson e4c72549fee9063d8aa8f9b6c0b621af 20250807004313 1018205
20-90-all-star-rich-gossage 6aa1c1a875889044ebf43dfe844c7bc1 20260117070551 1016829
20-90-breakout-blake-treinen 0d4fb35df0d0cd69921750701398348b 20250623163437 1015447
20-90-breakout-carlos-gonzalez c4ace1b3502c205d946d46afc3de1766 20250716072641 1008644
20-90-future-stars-adonis-medina ae6a88d9f6105ed901b89301924c0830 20251010160854 1017946
20-90-future-stars-daz-cameron 4aff4e2601625effb12ca78354f06d18 20250614134151 1018536
20-90-future-stars-jorge-mateo 44cfe43185dcc68d637a9a0580c04a8f 20251112021200 1016274
20-90-future-stars-kevin-a-smith 006320a81d002fb211a2c4e90e663447 20250617232101 1018208
20-90-prime-mark-reynolds 7ff7ca9cc8db185788a6054737e03afb 20250813073206 1008591
20-90-prospect-luis-robert b4f6990eb781c566de8d91cb6fe6ca5d 20250623152940 1018490
20-91-all-star-dale-murphy 75b2b235a1a34fba3f4e6e64adf8532c 20250621181032 1015927
20-91-all-star-duke-snider e06df9528a78fdb238415f538212ea45 20250715075135 1016375
20-91-all-star-jeff-bagwell 3c0860df43ae40a2c6c88d27bd653be8 20251112030124 1001139
20-91-all-star-roberto-alomar ee6d340033cb7d06ecbe9aa11e6f1229 20251209135202 1000915
20-91-awards-corey-seager 5f87a3fcca7c117d0f4186749a5c6c59 20250617165732 1015594
20-91-breakout-ivan-rodriguez dcd0e718c9a56bce753f866b980544b0 20250616161153 1000711
20-91-breakout-vladimir-guerrero 155303e8c22847c73be43306faf833c3 20250614140334 1000857
20-91-future-stars-bobby-dalbec 7a4127a65ee360ef0110b01a23ab04a3 20260308045944 1017783
20-91-future-stars-zack-brown 862690c612c4c41a2ddceb9bf7a5c848 20250713134225 1017745
20-92-future-stars-clarke-schmidt a34335a3bede0f17a7af733b697ad848 20250916201416 1017461
20-92-future-stars-jose-urquidy b2ec3778d61b7fbba65a900aebc41c1a 20250623145010 1017175
20-92-future-stars-luis-v-garcia 9ead219c61072cd000fa5fcec473e314 20251108152817 1017323
20-92-home-run-derby-dave-parker 18d89bb02b4750fc9c61372ff4985ac5 20251214035017 1016373
20-92-home-run-derby-luis-gonzalez 2043e7432dfc8838fa7f9a2086cea077 20250708114841 1001367
20-92-monthly-awards-max-fried 26e87ce3ffff8cab875cc01616fad7ed 20250211105718 1016488
20-92-prime-brett-gardner 68c75d94190aaa0e319b58e923e99fe3 20250708114647 1008957
20-92-prime-dave-kingman 6c795eec1c0467ec2121a73e2132604b 20250710004221 1017194
20-92-prime-fernando-rodney 82cdf867e9579d284a93d3c0223448d3 20260215205526 1002398
20-92-prime-sergio-romo cc64a13e828ffc881e0cb10d6ed749b0 20250715134404 1008950
20-92-prime-shin-soo-choo 8627a5992a7f67f8c1e3db85cf9c23eb 20250908114118 1003665
20-92-rookie-mike-piazza 9df8f89419b75c9328447be871147cac 20250617064800 1000916
20-92-veteran-lefty-grove eebb86912cb3cc808a6439d7f48bd764 20250214041021 1003027
20-93-awards-brandon-phillips b9c6e101e384887cb30714d10ced8778 20250720024458 1002612
20-93-awards-nelson-cruz cf8f0678e67cb002c2b68f9f68629885 20250613071855 1016824
20-93-future-stars-andres-gimenez f1b69f7f4037b12f7bb928cb81f8f1bf 20250708105230 1016980
20-93-future-stars-nico-hoerner af3fd5c5ee075c3b22c7cc2175d85e5a 20251107215826 1017290
20-93-home-run-derby-garret-anderson be9c28bfc4fbc30379fca89b71026787 20250712104114 1000555
20-93-monthly-awards-didi-gregorius 9bdfecfe66fecf56fd005e745f960c81 20260216120235 1015029
20-93-prestige-duke-snider 63989c8f73f5b989efb7af037283c179 20251014010840 1016375
20-93-prime-brian-dozier 2e2992d94a06495495a1a0f62ecd9f58 20250715010115 1014907
20-93-topps-now-tyler-alexander a6ae29dde4b8fea84677452a90228c83 20250207082719 1017179
20-93-topps-now-zack-wheeler 35c13118f5be908c0dcca1464bd9106e 20241212171946 1015201
20-94-2020-postseason-brandon-woodruff 6a0e49df08b17bf0678c26b399429fe3 20241205221222 1016417
20-94-2020-postseason-emilio-pagan 039877e2030dcb53763e516363a3da6d 20250811010857 1016359
20-94-2020-postseason-peter-fairbanks 9a0ee07cccaf34531e452c4775245b1f 20251112011624 1017134
20-94-2020-postseason-ryan-pressly 5ea8a1f62e96aa638379b4cdd5090013 20260217091210 1015113
20-94-all-star-fred-mcgriff c8232bbc7ca19516fa77f94da4af98e9 20250617162727 1001026
20-94-all-star-jackie-robinson ec7198139a9c777b24d6114b54d9fd98 20260121194200 1003011
20-94-awards-daniel-murphy 7f8186fc9a572c080f67e881052c7c84 20260119153508 1009017
20-94-future-stars-alek-thomas ce3c24ae09050bf9a783d8f6b7af9abc 20250716083808 1018122
20-94-future-stars-alex-kirilloff da0c03acd1f39210011e050871fa3570 20250715075430 1017713
20-94-future-stars-evan-white 63ca87b524b54b70a2bb83a5d20909c0 20260213152937 1018530
20-94-future-stars-jazz-chisholm a10c04b2fcdecb8f67af5921c0765664 20250813222541 1018274
20-94-future-stars-nolan-jones a3c31a078dc3d0dd96c1b91d39e73d38 20251108103242 1017882
20-94-monthly-awards-teoscar-hernandez 9802e8b631921383a4b9426bbae4a531 20250617072216 1016195
20-94-prestige-hanley-ramirez 3efcf88e3453fc6d9ce464e51d3a81d4 20260209233039 1016857
20-94-prestige-todd-helton 69a4241986721658eb6237d56c1b8abc 20250805140521 1017239
20-94-prime-ben-zobrist eba279b3c1dea40075f63c5058684420 20260121211716 1016874
20-94-topps-now-kole-calhoun 16ac54f24551018cb9513c529aa36002 20250620143118 1014928
20-94-topps-now-triston-mckenzie 32df267df52b7749c84e7e6321c1378b 20251014172251 1016988
20-95-2020-postseason-chris-taylor e2cb74df8fd50616f5e9e763c5a15a01 20250622022625 1015562
20-95-2020-postseason-framber-valdez 4579fa31b1ecafc42c2b1eab2017c135 20260218182812 1016920
20-95-2020-postseason-julio-urias a79f5158d38f5d570c22deb545a8fabd 20250208063509 1015997
20-95-all-star-rickey-henderson 6af4aa79a3bcdc1de96a8431095205a9 20251114061641 1000088
20-95-all-star-willie-mccovey 800f569916f0f5c1e487a9b5e976bdc4 20251207002515 1003066
20-95-awards-bret-boone e89ef5eae83507e5f6d70e199d88c095 20250813223458 1000654
20-95-awards-bruce-sutter e6aff32c42ce50bfaba5c873092efaf7 20250218135448 1016867
20-95-awards-jason-heyward 46d9834fa62209a6504b2aabe46d7bfb 20250908100815 1016832
20-95-finest-pat-neshek 606d61b571700e7d1ca228c23048ac40 20250614105115 1008007
20-95-future-stars-kebryan-hayes 32f14bac32a5cce63388a2ec80598c08 20260212223559 1018143
20-95-future-stars-nick-lodolo e0342f1c96b82b40663e25b388d3e1d9 20250618172403 1018439
20-95-future-stars-nolan-gorman 92dc4a66a118301843f185df549d40bf 20250617170801 1016982
20-95-monthly-awards-brandon-lowe e6b7a46f44d28c3bb1c645c93f3d75be 20251114075224 1016885
20-95-monthly-awards-edwin-diaz 0db6221b4c53369646ff603fcaa8981d 20251114051417 1016116
20-95-prestige-bob-feller 0a30984ca2e5f170d14cc06c70e087aa 20260119054721 1003047
20-95-prestige-didi-gregorius a8dae5699a9da2c474c872de287f1bb9 20260123174339 1015029
20-95-prestige-joe-carter 8400f4bb39c965a224d92b60241a2aa0 20250617161542 1015644
20-95-prestige-roy-oswalt 501fa143b39648679bcd242869fa8015 20241214192125 1001115
20-95-prime-johnny-damon 039a17bf61a2625b5315864251162296 20250616165957 1000075
20-95-prime-pablo-sandoval 227e69e4b6f590bf169f5d1eb993ebf7 20251009213901 1009020
20-95-prime-rob-dibble 514d7c19ec76427e74c6688774f4e2e7 20251005230201 1016815
20-95-signature-edwin-encarnacion 0b8a492f911a8150392301d2682c0f19 20250615023058 1003493
20-95-topps-now-deivi-garcia 7f132c59a2ded03874e7e1d5800af35a 20250124024646 1017442
20-95-topps-now-donovan-solano 4c41d58a8d3340206fb70ffc06e9f718 20251215043705 1014929
20-95-topps-now-dylan-bundy 9706436739c4aa5e45f5ae626fee4d5c 20250613193554 1014901
20-95-topps-now-kike-hernandez 6a0d1066c2ae0280c18ff4bad692156f 20250617161236 1015542
20-95-topps-now-tanner-houck 199d7809a7660bd4a83838873dc22cb9 20250620045309 1017790
20-95-topps-now-travis-darnaud 6cf4ffe55891916500b89e42b1bbb34c 20250617161033 1014904
20-95-topps-now-travis-shaw ddc6dcb682f8fa80f20e986207d14e79 20251208074147 1015782
20-96-2020-postseason-bryse-wilson 61c2bdccde74c93ef80c2f0077c07d77 20250909202958 1016919
20-96-2020-postseason-chris-bassitt b560c61551388c496bdd4465e3f105c0 20250623162702 1015596
20-96-2020-postseason-gleyber-torres 96deb4fd26fa5d5a385c22a6a4c5b48f 20250908065531 1016278
20-96-awards-felix-hernandez ef8ca39387015a7eeac2a0391b08294e 20250710110714 1003607
20-96-awards-jd-martinez 0e84f8f034584f597520af86a81f9ac3 20251005114426 1014726
20-96-awards-trevor-story f9879a7e19f868752efe9914fe370118 20250620035039 1016038
20-96-future-stars-brendan-rodgers 9a10ba00bcdf929df950b6e1eae1994e 20250618175213 1015995
20-96-future-stars-matt-manning 66b708d452969d6b22e8b5eaeb029b0d 20260216075945 1018551
20-96-future-stars-mitch-keller 399fb867d690d0bb82fae38942bc29ae 20251014012147 1016580
20-96-future-stars-sean-murphy edb484b38d130b891ca248fa171b274d 20250615124351 1017280
20-96-future-stars-spencer-howard 70ad728834909498af0cd35020c14f43 20250623162533 1017934
20-96-monthly-awards-will-smith 62f4b4e8f83d911919f6b2b365d614b8 20251010160108 1017117
20-96-prestige-carlos-correa f93dad05756be0b6ecfd7e7ae641639c 20250719205225 1015347
20-96-prestige-chipper-jones 4f3c17a189758b2b6de63b93b77fa8ac 20250805133625 1000761
20-96-signature-trevor-hoffman bc75da6b715e7bf1f4ab8af3f4ef294a 20250621170156 1001526
20-96-signature-warren-spahn af2584b5bb7fffb22c8f27c5b9657ccf 20250211122100 1003082
20-96-topps-now-dansby-swanson 3f49a3095c3ce881fcf1910d6addc1aa 20260219091612 1015996
20-96-veteran-cy-young aa68e93925a4e69aa7e3950feb5fbbda 20250211122751 1003014
20-97-2020-postseason-gio-urshela e1eb0dc64e61920907c053f5c6e0e7ed 20250623153612 1015811
20-97-2020-postseason-josh-naylor f89b10e626692ac7a87c19d69f261db2 20250811014555 1017108
20-97-2020-postseason-manuel-margot cb2363691a8351ee799c9108229c75b4 20260217200406 1015988
20-97-awards-anthony-rendon e14601b19b804b49c4022a1dd205554e 20250623151300 1015021
20-97-awards-craig-kimbrel 7c01802bb3674e5af58547b0395bcb2d 20250120164839 1016839
20-97-awards-dustin-pedroia c0c0fbea4f7ee280183260540e48ea3d 20250614083958 1008270
20-97-awards-jose-altuve 83bf29a1e7fb5f7afa57187371bdd6e7 20250619194058 1014711
20-97-awards-kris-bryant b904ef416b3a224449335e0c4e8f60cc 20260217002527 1015342
20-97-awards-matt-chapman 8d65294979cf7c59fa43f91f993fb5c2 20250617075817 1016420
20-97-awards-ryan-braun ad026dff540c995d19c383521dbb1c3b 20250621163018 1008273
20-97-awards-zack-greinke a8dc789d080f46e88e01e744a7c55e01 20251114082440 1017157
20-97-face-of-the-franchise-dante-bichette e4b79783cddf15c2a0903352eb73ad7c 20250623155345 1000152
20-97-face-of-the-franchise-jason-kendall f0e6055aa7c6f509c6385327eb615820 20251116214606 1001260
20-97-face-of-the-franchise-kerry-wood f14155e842ad13c13a8025b93e6803e3 20260112225358 1000997
20-97-face-of-the-franchise-matt-williams 99a092cd21b3c581071b444c86125fce 20250614144434 1016875
20-97-finest-jake-cronenworth 467df6e5f3be06ac88b2dbcaf92afcc5 20250712152812 1017525
20-97-future-stars-dylan-carlson 70d0ca82ba0806a287042e42c0a56e0c 20250708114434 1017475
20-97-future-stars-forrest-whitley 8267e42a188d644a113e0ef3e6e32020 20251217003744 1016804
20-97-home-run-derby-cal-ripken-jr 33c54daf901630e4e088b9986156a597 20250912013316 1002512
20-97-monthly-awards-cody-bellinger c7f803c381391bfba324f22ba9203446 20250708122059 1016350
20-97-monthly-awards-jeff-mcneil ba66d1b183007676120d5fce96f1b7be 20250806210724 1016809
20-97-monthly-awards-luke-voit 9d37d082ca6a765927ac1fe71fd53e07 20250715135854 1016437
20-97-topps-now-brandon-nimmo 417ac9043b0b1805c3e5e5e9605fe400 20250616034633 1016138
20-97-topps-now-eugenio-suarez 424a86714113e18879e2ddd853473aa8 20260118070639 1015506
20-97-topps-now-jordan-luplow 7967058c47906d425e86394725b2afd6 20250617172332 1016479
20-97-topps-now-jose-abreu a0bdebcba6bfd6455d57296f88365b17 20250813075033 1015324
20-97-topps-now-mark-canha b07237be800d559b7ab9eb2398d4c7d5 20250623150645 1015707
20-97-topps-now-shane-bieber 311cfa455d979cb487db98364d2ad081 20260216110433 1016737
20-98-2020-postseason-justin-turner c888f742e4c25846c0733b03607e6078 20250617070812 1014232
20-98-2020-postseason-max-muncy 59a1893346dbabd82e3aefb7039788d6 20260119182745 1015764
20-98-awards-yadier-molina 2afdde299955b63e4df24c949b562cea 20250710020435 1003419
20-98-face-of-the-franchise-catfish-hunter 16b21938c0c7b65a2d829e9672f5f825 20250116225137 1003052
20-98-face-of-the-franchise-don-mattingly 77415b528feaea76b34180a6f6412e77 20251113051120 1016994
20-98-finest-luis-severino 7473ee855ddfe8e6ff4b309d905a4ddc 20250617071646 1015867
20-98-future-stars-jesus-luzardo e81266bfc6a62dd6462afca2514b7f31 20250217141859 1016987
20-98-future-stars-joey-bart b2da3d2828d535a7f8f55fc46aae92a2 20260218215747 1016975
20-98-home-run-derby-pete-alonso e61b6944181963814cecc684432bb512 20250617080226 1016796
20-98-prestige-aj-burnett 72e81de94dfc0373b006ca75e9c851a1 20251111230825 1000789
20-98-prestige-cody-bellinger 72cfa54adabf75a36f18185567aa8ea1 20250615025339 1016350
20-98-prestige-felix-hernandez 89d60498bc014d32f5ba7f6d17a55d5c 20251010190447 1003607
20-98-prestige-matt-williams 7b42e2bdd7970b25e929cfd12c64f23c 20260216231926 1016875
20-98-signature-bert-blyleven 9f37d87938938d473ff641d4781ea30c 20251015024103 1015924
20-98-signature-billy-williams 6e5ddfaed8eaa6673c987b40fc2019a8 20251018163111 1003086
20-98-signature-hal-newhouser 40965efa19c345bfd62e38846d71eb85 20250208065511 1003069
20-98-signature-hanley-ramirez 4e4dfebee38dd25062b6888505bcca50 20250419214107 1016857
20-98-signature-kenny-lofton 2d1da0d0a31de5628dbd5f954854dd3d 20250621143354 1000291
20-98-topps-now-brian-anderson 73e948cae9bef7907288257056ad33a0 20250615030201 1016521
20-98-topps-now-byron-buxton 61eedc0ff959f8ffd5a5f1f74b6f5a1a 20250807200104 1015344
20-98-topps-now-kenta-maeda 72462991dba2e16e1588d4af1293ae58 20250617072650 1016004
20-99-2020-postseason-corey-seager df5f39b59210605db5d0afb2ddac38a6 20250622051547 1015594
20-99-2020-postseason-randy-arozarena d120db565ef6583b6b850738df6d89be 20260120220203 1017244
20-99-2020-postseason-walker-buehler 80a373ef28ca3b24c02b24b5b9ad6731 20250711212029 1016522
20-99-awards-albert-pujols d6d7babb957cc1fe1222012574e5d62d 20250811022657 1016856
20-99-awards-barry-larkin 3b5d6aa33dd9aa950e99e851fc930d35 20250709032234 1001083
20-99-awards-buster-posey d2b60f53253f7048bee93e4986a440dc 20250616151247 1014158
20-99-awards-christian-yelich b1c5abae6391170115f7e72dc0d550be 20250907152935 1015239
20-99-awards-clayton-kershaw 2b094148a9d10109b903715267c4dd14 20260218142847 1008913
20-99-awards-max-scherzer fc7bb39f8162e580740d570464b3d85a 20260212224127 1008866
20-99-awards-mike-trout a97b25ab48ed33b8adde0e1c0e199b42 20250617232316 1014687
20-99-face-of-the-franchise-al-kaline 70217dd96da535e0b862ae12245c8906 20260121175743 1003056
20-99-face-of-the-franchise-juan-marichal 4f9416948e4b30b534daf0ec5564013b 20250803111908 1003064
20-99-finest-alex-bregman 73061a40eff11e675791547fb8d719bb 20250711211735 1015983
20-99-finest-francisco-lindor c885743821cce93ad525c5919aa9faa9 20250614104113 1015356
20-99-finest-jose-ramirez f7c461edaa6fd74b7efc0cbd60051053 20250912100040 1015294
20-99-finest-josh-hader 9484d3d801e7a0c0cbf0db0f64fbfabe 20260216083951 1016286
20-99-finest-ketel-marte 0bf76210b3602105312e1c7f64972acf 20250616025359 1015865
20-99-finest-nolan-arenado f54a08db5a4566edfcbb8958c7575556 20250717193443 1014898
20-99-future-stars-mackenzie-gore 761635701a1b57e55385d45e8e868498 20250617164145 1016981
20-99-future-stars-nate-pearson 0542a734294f822ceab9fd720147c259 20250910113259 1018205
20-99-monthly-awards-carlos-carrasco a94589cf43e8ec17e83570b720109b94 20250614073032 1008843
20-99-monthly-awards-eric-thames 032e7adc3adb4f1dad0d19cc5c14494d 20250622021146 1014634
20-99-monthly-awards-fernando-tatis-jr feb78ee29377237a3bfa93e3b61c1655 20250617235058 1016802
20-99-monthly-awards-jose-ramirez b1f68a180ba22f67bcc1608db83ac1c4 20260120214713 1015294
20-99-official-mlb-player-card-ben-bowden 8af69d2baafa5a3a9bc1bcdecec02add 20250710172242 1018044
20-99-official-mlb-player-card-blake-rutherford 46ab5450fe949e0ee25a2f9530b71e24 20260118073152 1018491
20-99-official-mlb-player-card-cedric-mullins 43e752333e376a80a0c57392da8b96b0 20250709062923 1016903
20-99-official-mlb-player-card-cody-ponce 576cfa55f705a769f6bfe050f89469ea 20250613202552 1018159
20-99-official-mlb-player-card-edmundo-sosa a995795c7192b460ec822e04cf90c03e 20250621165657 1016969
20-99-official-mlb-player-card-emilio-pagan a5676171b00e004f5956b7933de18b0d 20250909201945 1016359
20-99-official-mlb-player-card-griffin-canning 1abe906bf341f73128069e81bb1d0907 20250709033539 1017075
20-99-official-mlb-player-card-ivan-nova b62db8fadd1b177cc5ed1d239d6e2f1e 20260309000101 1014034
20-99-official-mlb-player-card-jake-bauers 127f36d53863c8ef53c6426e948bfdf6 20250710013140 1016756
20-99-official-mlb-player-card-jesus-luzardo 5ef6fac3b859bda32552555b77f147dd 20251010175431 1016987
20-99-official-mlb-player-card-joe-musgrove 1fb0a167e68e4e697611819f9f970c8e 20250807231557 1016177
20-99-official-mlb-player-card-jonathan-hernandez 384b5bdbe32117213b87f8f5e0604be4 20251018111805 1017259
20-99-official-mlb-player-card-josiah-gray ab2376b87c861284c1022c539ca9b001 20250617170644 1017621
20-99-official-mlb-player-card-kean-wong 1166db2e6b57e62146edee2f05a5c885 20250430173150 1017293
20-99-official-mlb-player-card-kevin-smith b04f5f73d6b998d82b2a855eaad77fad 20250618173522 1017991
20-99-official-mlb-player-card-kyle-lewis f9a442c5dc2c53cac406bd330c16a63b 20260216231511 1016571
20-99-official-mlb-player-card-kyle-wright fa5fa4e1e9d78c77df2bc11fe495d80d 20250619193717 1016952
20-99-official-mlb-player-card-luis-garcia 7c677ff4c58e458338c5f7e74556735d 20260116124846 1002680
20-99-official-mlb-player-card-matthew-boyd f32196295a6f0c13d5bedc880d3d66a2 20251212131838 1015835
20-99-official-mlb-player-card-pablo-lopez d1647f2613d1290aaddc5a88a73138c7 20250913101914 1016784
20-99-official-mlb-player-card-ryan-buchter 9678fa54dc9751a0633fe25843f900b4 20251209135936 1015436
20-99-official-mlb-player-card-ryne-stanek 5527123f5a35a024c0f3bf4689e76e7b 20251018072738 1016370
20-99-official-mlb-player-card-sean-newcomb 513d6bdbaed51319e9aa9f84a7f7518e 20250908131047 1015991
20-99-official-mlb-player-card-shohei-ohtani 9a6c4c567b029936bfb4fb0493e7e728 20250807230621 1016578
20-99-official-mlb-player-card-stephen-nogosek df5bb13a517ca3fb459bb1ef4300f331 20250914235329 1017159
20-99-official-mlb-player-card-taylor-trammell fbdc4c9cf46e2ec05a0918c7ac9a0c69 20251116004506 1018035
20-99-official-mlb-player-card-thomas-mcilraith 06886417c92cf23925a22755585b1899 20251216181637 1017980
20-99-official-mlb-player-card-tony-santillan f86e80e20c504f532b6664fcb25c7dbb 20250617222504 1018452
20-99-official-mlb-player-card-tyler-stephenson 62c4b9a1d1083cb06f39c0034e17309b 20250803142439 1018455
20-99-official-mlb-player-card-vladimir-guerrero-jr ec8651f0e5217e642dfa7e7585f08e95 20250615031139 1016570
20-99-official-mlb-player-card-wil-crowe e430deb739cc669ad740c421931bc8f8 20250620033853 1017319
20-99-official-mlb-player-card-will-smith bcd5c7859b51d8789cf3b5b9913bddec 20250617072045 1014933
20-99-prestige-al-leiter ceca909dc469546eb2d5cdbe569b4fda 20250215110617 1017195
20-99-prestige-andre-dawson 1083e9b50ae58b27dab4b7c92e7d16d9 20251119105121 1015646
20-99-prestige-anthony-santander 70ff8ba8a8c7c2152b0a4d3cb76583e0 20250623161158 1016501
20-99-prestige-barry-larkin 995e3bae5a0f309576b65b66bdb6f21b 20250717191754 1001083
20-99-prestige-bryce-harper 922d5cb28ca0586bbe2db57477143dbb 20250617175801 1016831
20-99-prestige-buster-posey f9cb3124b5a22b133f21273ef2cb0695 20251116215711 1014158
20-99-prestige-christian-yelich daf62c02e2ffc916461462634fcf4ae0 20260119152257 1015239
20-99-prestige-clayton-kershaw 0b09c40c6ab45f54db78f083e340fb3c 20260211062824 1008913
20-99-prestige-dante-bichette 419503081d19da6921ec70b5e5ac8dfb 20250623160242 1000152
20-99-prestige-fernando-tatis-jr f9a337694667d58b8659df20c9ef8bba 20250710102428 1016802
20-99-prestige-gary-sheffield 6815c9384724ce2c0fdef2dea3a2279f 20250715063645 1017302
20-99-prestige-honus-wagner b91cf8812365f50ff4bda4bcd6206b05 20260214193714 1003012
20-99-prestige-ivan-rodriguez b5faafe944dadb86aee82ebe006a3e0f 20260207020916 1000711
20-99-prestige-jacob-degrom 47a752e75a196b3b4edd825252ccf97f 20250217170153 1015476
20-99-prestige-jacob-stallings 304815dc11eed11a217aa73f3c432b67 20250809235852 1016129
20-99-prestige-james-paxton 83de89957f167ec84dc58d7de6e69757 20251005123754 1015291
20-99-prestige-john-smoltz 6da13f29f0b7b410101cb86f77d77838 20241213030306 1017303
20-99-prestige-jose-ramirez 0ad5d0c8747fd99d37ab4cd396ae9662 20250614075238 1015294
20-99-prestige-jt-realmuto d6aa10b891aaa3200288eec87f4570f6 20260118171613 1015499
20-99-prestige-juan-soto 8fd647489f12678592421f0c386c74f0 20250623163215 1016735
20-99-prestige-kyle-lewis c1dc0d53fa25e0031be7a5fcba5b959a 20251112195018 1016571
20-99-prestige-lance-lynn 91ae48805e8e96055d454f043054059b 20251017145607 1014656
20-99-prestige-lou-brock 36f6d5bde803873f6bffe9949f258935 20251111103243 1003041
20-99-prestige-manny-machado a8496550a837c055118d31ea22d69a4c 20250618020237 1015004
20-99-prestige-mike-trout 8f77d77a3ccd2278ae5786de7012b816 20250617005206 1014687
20-99-prestige-mike-yastrzemski 393e4529c6e160b9ddc1aab3845fc35f 20251216183355 1017120
20-99-prestige-minnie-minoso 5ff6f0023a5e1354b5e35a662b18b9e0 20251215233627 1016816
20-99-prestige-mookie-betts 16805acc50701e4904620cfe12273731 20260113035425 1015532
20-99-prestige-nate-pearson c7c6102d3e9a9c2796099bdb93d3d23f 20251010061449 1018205
20-99-prestige-nelson-cruz 490c348329a61872baf3a92c47a37f23 20250806220750 1003667
20-99-prestige-nick-anderson b4abf3d319afe2544a5dd0966141ef10 20250717222047 1017030
20-99-prestige-robin-yount 34a167480f1ee9328cf6f555ef1b7940 20250618030851 1003088
20-99-prestige-salvador-perez 91bf42fe769d7f395d8f11b747000def 20251014010615 1014736
20-99-prestige-shane-bieber a9bdc9589c2df82ca15eaa0205447770 20251114213636 1016737
20-99-prestige-stan-musial 175f9f6b6c231ae5de90058948f6228c 20250621174313 1003068
20-99-prestige-tim-anderson c61a669c80b5e93cb251c7583f668f7c 20250811005414 1016117
20-99-prestige-xander-bogaerts 890e8cebfa390cee4536728b4149d70b 20260216080109 1015266
20-99-prestige-yu-darvish 012fa44d6752ee07c167165cb8c6f11c 20251015012531 1014019
20-99-prestige-zac-gallen 986fdf3725d4283a3a09ed95eb01e451 20250614103937 1017160
20-99-prime-minnie-minoso d01016b522179c23b1a4830a85a8c1a3 20250708121200 1016816
20-99-prime-reggie-jackson 21ac90c376d8daa6ca4252a894ee1361 20251208160209 1003054
20-99-signature-chris-sale 4f5a7f55aa8a4a5f912df8eda4602239 20250622091756 1016863
20-99-signature-craig-biggio 26fe2df68a9dc9b2aadd23976d7cae48 20251216172906 1017148
20-99-signature-lou-gehrig ac46f0a0d403c8af2d08d2b6f3c54e8f 20250916172652 1003009
20-99-signature-miguel-cabrera 1db2d761017113fbfd4246f0402ac4e0 20251213190230 1003117
20-99-signature-orlando-cepeda e22c4e5078ccb5b8b8677392986ce186 20260113102658 1003044
20-99-signature-rich-gossage e72d760a8952d3ae95a15f40cf8f56d3 20260117153935 1016829
20-99-signature-ryne-sandberg da4b6c9de8b0a3adf66759c0fcbef5db 20260308051007 1008028
"""


if __name__ == "__main__":
    sys.exit(main())

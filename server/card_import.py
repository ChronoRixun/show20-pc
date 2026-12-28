"""Import archived Show 20 special cards and optional Live ratings for the local server.

Usage (run by the launcher with the server folder as the working directory):

    python -u card_import.py import-cards --install <install root> [--pictures]
    python -u card_import.py import-ratings --install <install root> [--pictures]

The curated list CARD_LIST (end of this file) names 361 special editions that are missing from the
disc catalogue. It holds only facts that identify each page: the ShowZone page slug, the official
item UUID (the ShowZone card id is the UUID plus "-20"), a Wayback Machine capture timestamp and
the disc player to clone. No ratings, names or biographies are shipped. This
script reads each page from the Wayback Machine's replay of showzone.gg
(https://web.archive.org/web/<capture>id_/https://showzone.gg/players/<slug>), one request every
3-5 seconds per worker, and keeps what it extracts in <install>/data/import-cache/. --pictures is accepted
for the launcher and ignored: card art comes from the player's own game files.

The server merges a complete import at start (merge_stand_ins). Each card is an INFERRED local
stand-in: the disc player's card (appearance, animations, art handles, pitches, quirks) with the
archived OVR, ratings, edition, team, rarity and positions laid over it.

RATINGS_LIST identifies archived pages and their disc Live item IDs. The two commands work
independently. The server overlays a complete Live import on the existing disc cards in memory.

Exit codes: 0 complete (may omit unavailable content), 2 network pending, 1 any other failure.
"""

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
import datetime
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
import os
import random
import re
import sys
import threading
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
LIVE_PAGES = "showzone-live-pages"
LIVE_FILE = "showzone-live-ratings.json"
RATINGS_ROOT = "ratings"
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
MAX_RETRY_AFTER = 120  # seconds; a longer upstream Retry-After would stall every worker
WORKERS = 2
MAX_CONSECUTIVE_NETWORK_FAILURES = 3
# Game versions in play order. A list entry may name the first version whose disc has its base card.
VERSIONS = ("1.00", "1.08")
PLAYED = "1.00"  # the version the launcher runs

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
HITTING_FIELDS = frozenset({
    "contact_left", "contact_right", "power_left", "power_right", "plate_vision", "plate_discipline",
    "batting_clutch", "bunting_ability", "drag_bunting_ability", "hitting_durability", "durability",
    "fielding_ability", "arm_strength", "arm_accuracy", "reaction_time", "blocking", "speed",
    "baserunning_ability", "baserunning_aggression",
})
LIVE_MODES = ("hitter", "two-way")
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
        if (len(fields) not in (4, 5) or not SLUG.fullmatch(fields[0]) or not UUID.fullmatch(fields[1])
                or not CAPTURE.fullmatch(fields[2]) or not fields[3].isdigit()
                or not 1_000_000 < int(fields[3]) < 2_000_000
                or (len(fields) == 5 and fields[4] not in VERSIONS)):
            raise ValueError("invalid special card list entry")
        entry = {"id": fields[1] + "-20", "slug": fields[0], "uuid": fields[1], "capture": fields[2],
                 "base": int(fields[3]),
                 "versions": VERSIONS[VERSIONS.index(fields[4]):] if len(fields) == 5 else VERSIONS}
        entries.append(entry)
        if entry["uuid"] in seen or stand_in_id(entry["uuid"]) in ids:
            raise ValueError("duplicate special card list entry")
        seen.add(entry["uuid"])
        ids.add(stand_in_id(entry["uuid"]))
    return entries


def load_ratings_list(text=None):
    """Parse each archived Live page's four identifying facts and optional overlay mode."""
    lines = [line.split() for line in (RATINGS_LIST if text is None else text).splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    if not 0 < len(lines) <= 5000:
        raise ValueError("invalid Live ratings list")
    entries = []
    for fields in lines:
        if (len(fields) not in (4, 5) or not SLUG.fullmatch(fields[0]) or fields[0].split("-")[2] != "live"
                or not UUID.fullmatch(fields[1]) or not CAPTURE.fullmatch(fields[2])
                or not re.fullmatch(r"1[0-9]{6}", fields[3]) or int(fields[3]) <= 1_000_000
                or (len(fields) == 5 and fields[4] not in LIVE_MODES)):
            raise ValueError("invalid Live ratings list entry")
        slug, item_uuid, capture, base = fields[:4]
        entry = dict(id=item_uuid + "-20", slug=slug, uuid=item_uuid, capture=capture, base=int(base))
        if len(fields) == 5:
            entry["mode"] = fields[4]
        entries.append(entry)
    if any(len({entry[key] for entry in entries}) != len(entries) for key in ("slug", "uuid", "base")):
        raise ValueError("duplicate Live ratings list entry")
    return entries


def ratings_list_sha256(entries=None):
    """Fingerprint of the ordered Live ratings list (facts and modes only), recorded in the ratings
    manifest so a launcher can tell that a newer server's list needs another ratings run."""
    entries = load_ratings_list() if entries is None else entries
    rows = (" ".join(filter(None, (entry["slug"], entry["uuid"], entry["capture"], str(entry["base"]),
                                   entry.get("mode")))) for entry in entries)
    return hashlib.sha256(("\n".join(rows) + "\n").encode("ascii")).hexdigest()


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
    if not isinstance(team, str):
        raise BadPage("page has an invalid team")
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


def validate_live_record(record, entry):
    """Validate the archived card and its binding to the curated disc item."""
    checked = validate_record(record, entry)
    mode = entry.get("mode")
    if (record["base"] != entry["base"] or checked["series"] != "Live"
            or (mode is not None and (mode not in LIVE_MODES or checked["position"] not in FIELD_POSITIONS))
            or not any(value is not None for value in checked["ratings"].values())):
        raise BadPage("invalid Live ratings record")
    # The curated list controls how a record applies, including records from older page caches.
    checked.pop("mode", None)
    if mode is not None:
        checked["mode"] = mode
    return checked


class ArchiveRedirect(HTTPRedirectHandler):
    """Accept at most one archive redirect to a nearby capture of the same page."""

    max_redirections = 1

    def __init__(self, pause=None):
        self.pause = pause

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = REDIRECT.fullmatch(req.full_url), REDIRECT.fullmatch(newurl)
        if not old or not new or old.group(2) != new.group(2):
            raise BadPage("unexpected redirect away from the archived page")
        if self.pause is not None:
            self.pause()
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


def retry_delay(header, default, *, now=None):
    """Seconds to wait before retrying; an upstream Retry-After is honoured up to MAX_RETRY_AFTER."""
    if not header:
        return default
    if header.isascii() and header.isdecimal():
        return min(MAX_RETRY_AFTER, max(default, int(header)))
    try:
        stamp = parsedate_to_datetime(header)
        current = now() if now is not None else datetime.datetime.now(datetime.timezone.utc)
        return min(MAX_RETRY_AFTER, max(default, math.ceil((stamp - current).total_seconds())))
    except (TypeError, ValueError, OverflowError):
        return default


class ArchiveBackoff:
    """Share archive cooldown across download workers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.until = 0.0

    def defer(self, until):
        with self.lock:
            self.until = max(self.until, until)

    def wait(self, sleep, clock):
        while True:
            with self.lock:
                remaining = self.until - clock()
            if remaining <= 0:
                return
            sleep(remaining)


class Fetch:
    """One archive request at a time, 3-5 s apart, with exponential back-off on refusals."""

    def __init__(self, *, sleep=time.sleep, clock=time.monotonic, pause=PAUSE, tries=TRIES, opener=None,
                 backoff=None):
        self.sleep = sleep
        self.clock = clock
        self.pause = pause
        self.tries = tries
        self.backoff = backoff
        self.opener = opener or build_opener(ArchiveRedirect(self.wait_for_redirect))
        self.last = None

    def wait(self):
        if self.last is not None:
            self.sleep(max(0.0, random.uniform(*self.pause) - (self.clock() - self.last)))
        if self.backoff is not None:
            self.backoff.wait(self.sleep, self.clock)

    def wait_for_redirect(self):
        self.last = self.clock()
        self.wait()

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
                after = error.headers.get("Retry-After") if error.headers else None
                wait = retry_delay(after, delay)
                print(f"import: archive HTTP {error.code}, backing off", file=sys.stderr, flush=True)
                if self.backoff is not None:
                    self.backoff.defer(self.clock() + wait)
            except (URLError, TimeoutError, ConnectionError, HTTPException, OSError) as error:
                if isinstance(error, URLError) and isinstance(error.reason, BadPage):
                    raise error.reason from None
                problem = type(getattr(error, "reason", error)).__name__
                wait = delay
            finally:
                # The pause runs from the end of one request to the start of the next.
                self.last = self.clock()
            if attempt == self.tries:
                raise NetworkError(f"{problem} after {self.tries} tries")
            self.sleep(wait)
            delay *= 2
        raise NetworkError("no reply")


REPLACE_TRIES, REPLACE_PAUSE = 20, 0.1


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.{uuidlib.uuid4().hex}.part")
    try:
        with part.open("xb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        # Windows refuses the swap while anybody has the old file open, even only to read it (the launcher's import
        # status, a virus scanner): try again for up to about 2 s, as progress_file does.
        for attempt in range(REPLACE_TRIES):
            try:
                os.replace(part, path)
                break
            except PermissionError:
                if attempt == REPLACE_TRIES - 1:
                    raise
                time.sleep(REPLACE_PAUSE)
    finally:
        try:
            part.unlink()
        except FileNotFoundError:
            pass


def write_json(path, value):
    atomic_write(path, json_bytes(value))


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def read_cached(path, entry, validate=validate_record):
    try:
        return validate(json.loads(path.read_text(encoding="utf-8")), entry)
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


def _fetch_page(entry, *, live, fetch, now):
    try:
        reply = fetch(replay_url(entry))
    except BadPage as error:
        # Without a readable replay, we cannot tell whether the card data is absent.
        raise NetworkError(str(error)) from error
    if reply is None:
        raise BadPage("no archived capture")
    final, body = reply
    match = REDIRECT.fullmatch(final or "")
    capture = match.group(1) if match and match.group(2) == entry["slug"] else entry["capture"]
    player = parse_html(body.decode("utf-8", "replace"))
    if player is None:
        raise BadPage("page has no card data")
    if live and any(source not in player for source, _ in RATING_MAP):
        raise BadPage("page has incomplete Live ratings")
    record = extract(player, entry, capture, now().isoformat())
    return validate_live_record(record, entry) if live else record


def _download(cache, step, entries, *, fetch, output, now):
    live = step == "ratings"
    pages = cache / (LIVE_PAGES if live else PAGES)
    progress_path = cache / f"{step}-progress.json"
    validate = validate_live_record if live else validate_record
    start = time.monotonic()
    records, pending = {}, []
    for number, entry in enumerate(entries):
        record = read_cached(pages / f"{entry['uuid']}.json", entry, validate)
        if record is None:
            pending.append((number, entry))
        else:
            records[number] = record
    total = len(entries)
    processed, failed, content_failed, attempted = 0, 0, 0, 0

    def progress(eta):
        nonlocal processed
        processed += 1
        event = {"step": step, "done": processed - failed, "total": total, "failed": failed,
                 "eta_s": eta, "elapsed_s": int(time.monotonic() - start)}
        write_json(progress_path, event)
        output(f"import: page {processed}/{total}")
        output("progress: " + json.dumps(event, separators=(",", ":")))

    if records:
        output(f"import: reused {len(records)} pages from an earlier import")
        for _ in records:
            progress(None if pending else 0)
    if not pending:
        return list(records.values()), 0

    worker = threading.local()
    backoff = ArchiveBackoff()

    def download(entry):
        if fetch is None and not hasattr(worker, "fetch"):
            worker.fetch = Fetch(backoff=backoff)
        try:
            record = _fetch_page(entry, live=live, fetch=fetch if fetch is not None else worker.fetch, now=now)
        except (BadPage, NetworkError) as error:
            return None, error
        write_json(pages / f"{entry['uuid']}.json", record)
        return record, None

    network_start = time.monotonic()
    network_errors = 0
    stop = False

    def finish(number, entry, result):
        nonlocal failed, content_failed, attempted, network_errors, stop
        record, error = result
        attempted += 1
        network_errors = network_errors + 1 if isinstance(error, NetworkError) else 0
        stop = stop or network_errors >= MAX_CONSECUTIVE_NETWORK_FAILURES
        if error is None:
            records[number] = record
        else:
            failed += 1
            if isinstance(error, BadPage):
                content_failed += 1
            print(f"import: skipped {step} page {entry['uuid']}: {error}", file=sys.stderr, flush=True)
        remaining = len(pending) - attempted
        eta = None if stop and remaining else math.ceil((time.monotonic() - network_start) * remaining / attempted)
        progress(eta)

    if fetch is not None:
        for number, entry in pending:
            finish(number, entry, download(entry))
            if stop:
                break
    else:
        queue = iter(pending)
        in_flight = {}
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            def dispatch():
                next_page = next(queue, None)
                if next_page is not None:
                    number, entry = next_page
                    in_flight[pool.submit(download, entry)] = (number, entry)

            for _ in range(WORKERS):
                dispatch()
            while in_flight:
                done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
                for task in done:
                    number, entry = in_flight.pop(task)
                    finish(number, entry, task.result())
                if not stop:
                    for _ in done:
                        dispatch()
    if stop and attempted < len(pending):
        output("import: paused after repeated archive or network failures")
    return [records[number] for number in sorted(records)], content_failed


def _publish(folder, manifest_name, records_name, manifest, records):
    """Write the immutable payload first. The manifest replacement publishes it."""
    data = json_bytes(records)
    stem = Path(records_name).stem
    filename = f"{stem}.{hashlib.sha256(data).hexdigest()}.json"
    atomic_write(folder / filename, data)
    write_json(folder / manifest_name, dict(manifest, records_file=filename))


def _run_import(install, step, entries, *, fetch, output, now):
    install = Path(install)
    if not install.is_dir():
        raise ValueError("the install folder does not exist")
    cache, _ = install_paths(install)
    rows, content_failed = _download(cache, step, entries, fetch=fetch, output=output, now=now)
    finished = now().astimezone(datetime.timezone.utc)
    date = finished.date().isoformat()
    remaining = len(entries) - len(rows)
    network_pending = remaining - content_failed
    count = len(rows)
    manifest = {"complete": True, "date": date, "finished_utc": finished.isoformat(), "records": len(rows),
                "missing": content_failed, "pages": len(entries), "partial": content_failed > 0,
                "source": "web.archive.org replay of showzone.gg card pages"}
    if step == "cards":
        bases = disc_bases(install)
        versions = {entry["uuid"]: entry.get("versions", VERSIONS) for entry in entries}
        by_version = {version: sum(version in versions[row["uuid"]] for row in rows) for version in VERSIONS}
        count = by_version[PLAYED] if bases is None else sum(row["base"] in bases for row in rows)
        manifest.update(cards=count, skipped=content_failed, cards_by_version=by_version)
        folder, records_file = cache / date, CARDS_FILE
    else:
        manifest["ratings"] = count
        manifest["list_sha256"] = ratings_list_sha256(entries)
        folder, records_file = cache / RATINGS_ROOT / date, LIVE_FILE
    if not network_pending:
        _publish(folder, "manifest.json", records_file, manifest, rows)
    if remaining:
        output(f"import: {len(rows)} of {len(entries)} {step} pages done, run again to get the rest")
    output(f"import: done {count} {step}")
    return count, network_pending


def import_cards(install, *, entries=None, fetch=None, output=print, now=utc_now):
    """Run the special-card download and return (buildable card count, network-pending pages)."""
    entries = load_list() if entries is None else entries
    return _run_import(install, "cards", entries, fetch=fetch, output=output, now=now)


def import_ratings(install, *, entries=None, fetch=None, output=print, now=utc_now):
    """Run the Live ratings download and return (validated ratings count, network-pending pages)."""
    entries = load_ratings_list() if entries is None else entries
    return _run_import(install, "ratings", entries, fetch=fetch, output=output, now=now)


def _dated_folders(cache):
    if cache is None:
        return []
    try:
        return sorted((path for path in Path(cache).iterdir() if DATE.fullmatch(path.name)), reverse=True)
    except OSError:
        return []


def _read_manifest(folder, name):
    path = folder / name
    if path.stat().st_size > 64 * 1024:
        raise ValueError("import manifest exceeds the size limit")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("date") != folder.name:
        raise ValueError("invalid import manifest")
    return manifest


def _read_payload(folder, manifest, legacy_name):
    if "records_file" not in manifest:
        path = folder / legacy_name
    else:
        filename = manifest["records_file"]
        stem = Path(legacy_name).stem
        if not isinstance(filename, str) or not re.fullmatch(re.escape(stem) + r"\.[0-9a-f]{64}\.json", filename):
            raise ValueError("invalid import payload path")
        path = folder / filename
    if path.stat().st_size > MAX_PAGE:
        raise ValueError("import payload exceeds the size limit")
    data = path.read_bytes()
    if "records_file" in manifest and path.stem.rsplit(".", 1)[1] != hashlib.sha256(data).hexdigest():
        raise ValueError("import payload digest mismatch")
    rows = json.loads(data.decode("utf-8"))
    if not isinstance(rows, list) or len(rows) > 5000:
        raise ValueError("invalid import payload")
    if "records_file" in manifest and (type(manifest.get("records")) is not int or manifest["records"] != len(rows)):
        raise ValueError("import payload count mismatch")
    return rows


def load_imported(cache):
    """Return the newest usable cards import, including a successful subset."""
    for folder in _dated_folders(cache):
        try:
            manifest = _read_manifest(folder, "manifest.json")
            if manifest.get("complete") is not True:
                continue
            rows = _read_payload(folder, manifest, CARDS_FILE)
        except (OSError, ValueError, RecursionError):
            continue
        records = []
        for row in rows:
            try:
                records.append(validate_record(row))
            except BadPage:
                if "records_file" in manifest:
                    break
        else:
            return folder.name, records
    return None


def load_imported_ratings(cache, *, entries=None):
    """Return the newest complete snapshot matching the Live list, or None."""
    if cache is None:
        return None
    folders = _dated_folders(Path(cache) / RATINGS_ROOT)
    if not folders:
        return None
    entries = load_ratings_list() if entries is None else entries
    expected = {entry["uuid"]: entry for entry in entries}
    legacy = {uid: entry for uid, entry in expected.items() if "mode" not in entry}
    for folder in folders:
        try:
            snapshot = _read_manifest(folder, "manifest.json")
            ratings, missing = snapshot.get("ratings"), snapshot.get("missing")
            if (snapshot.get("complete") is not True or type(ratings) is not int or type(missing) is not int
                    or ratings < 0 or missing < 0 or "records_file" not in snapshot):
                continue
            # The previous list contained just the ordinary overlays.
            total = ratings + missing
            if total == len(expected):
                allowed = expected
            elif total == len(legacy) and snapshot.get("pages") == total:
                allowed = legacy
            else:
                continue
            stamp = datetime.datetime.fromisoformat(snapshot.get("finished_utc", ""))
            if stamp.utcoffset() != datetime.timedelta(0) or stamp.date().isoformat() != folder.name:
                continue
            rows = _read_payload(folder, snapshot, LIVE_FILE)
            if len(rows) != ratings:
                continue
            records = {}
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("uuid"), str):
                    raise BadPage("invalid Live ratings record")
                item_uuid = row["uuid"]
                if item_uuid in records or item_uuid not in allowed:
                    raise BadPage("unexpected Live ratings record")
                records[item_uuid] = validate_live_record(row, allowed[item_uuid])
        except (OSError, TypeError, ValueError, RecursionError):
            continue
        return folder.name, list(records.values())
    return None


def _club_ids(catalog):
    clubs = {}
    for card, _ in catalog.values():
        team = card.get("team_id", "")
        if team.isdigit() and int(team) < 30 and card.get("team_name"):
            clubs.setdefault(card["team_name"], team)
    return clubs


def _card_pitches(card):
    try:
        _, pitch_types, pitcher_ratings = card["player_attributes"].split("|")
        pitch = bytes(int(value) for value in (pitch_types + "," + pitcher_ratings).split(","))
    except (KeyError, ValueError):
        return None
    if len(pitch) == 30 and all(field in card for field in RATINGS + PITCHER_RATINGS):
        return pitch
    return None


def _with_ratings(base, record, *, fields=RATING_FIELDS, keep_rank=False):
    card = dict(base)
    if not keep_rank:
        card["rank"] = record["ovr"]
    card.update({field: value for field, value in record["ratings"].items() if field in fields and value is not None})
    return card


def _set_hitter_position(card, record):
    position = record["position"]
    secondary = [pos for pos in dict.fromkeys(record["secondary"]) if pos in FIELD_POSITIONS and pos != position]
    card.update(position=POSITIONS.index(position), role=7, display_position=position,
                display_secondary_positions=",".join(secondary))
    for name in FIELD_POSITIONS:
        card["secondary_pos_" + name.lower()] = "true" if name in secondary else "false"


def merge_live_ratings(catalog, records):
    """Overlay a validated Live import in memory, preserving disc identities and rarity."""
    updated = {}
    for record in records:
        item = str(record["base"])
        if item not in catalog:
            continue  # Some disc IDs only exist in the update catalogue.
        base, starter = catalog[item]
        mode = record.get("mode")
        base_pitcher = base.get("position") == "0"
        if base.get("series") != "Live":
            return 0
        if mode is None:
            if record["pitcher"] != base_pitcher:
                return 0
        elif (mode not in LIVE_MODES or not base_pitcher or record["pitcher"]
              or record["position"] not in FIELD_POSITIONS):
            return 0
        pitch = _card_pitches(base)
        if pitch is None:
            return 0
        card = _with_ratings(base, record, fields=HITTING_FIELDS if mode else RATING_FIELDS,
                             keep_rank=mode == "two-way")
        if mode == "hitter":
            _set_hitter_position(card, record)
        pack_ratings(card, pitch)
        if mode == "two-way":
            for key in ("ovr", "original_rank"):
                if key in base:
                    card[key] = base[key]
        updated[item] = ({key: str(value) for key, value in card.items()}, starter)
    catalog.update(updated)
    return len(updated)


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
        pitch = _card_pitches(base)
        if pitch is None:
            continue
        card = _with_ratings(base, record)
        label, series_id = SERIES.get(record["series"], (record["series"], 0))
        card.update(id=item, actionshot_id=item, uuid=record["uuid"],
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
                _set_hitter_position(card, record)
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


@contextmanager
def import_lock(install):
    """Keep a single archive download active per install, with a lock the OS releases on exit."""
    if not install.is_dir():
        raise ValueError("the install folder does not exist")
    cache, _ = install_paths(install)
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / "import.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("another archive download is running for this install") from None
        yield


def main(argv=None, *, fetch=None):
    parser = _Parser(description="Download archived Show 20 special cards and Live ratings for the local server.")
    parser.add_argument("action", choices=("import-cards", "import-ratings", "ratings-list-sha256"))
    parser.add_argument("--install", type=Path)
    parser.add_argument("--pictures", action="store_true", help="Accepted and ignored; art comes from the game files")
    args = parser.parse_args(argv)
    if args.action == "ratings-list-sha256":
        print(ratings_list_sha256(), flush=True)
        return 0
    if args.install is None:
        parser.error("the following arguments are required: --install")
    try:
        action = import_cards if args.action == "import-cards" else import_ratings
        with import_lock(args.install):
            _, network_pending = action(args.install, fetch=fetch, output=lambda line: print(line, flush=True))
    except (OSError, ValueError) as error:
        print(f"import: {error}", file=sys.stderr, flush=True)
        return 1
    return 2 if network_pending else 0


# The curated list: ShowZone page slug, official item UUID, Wayback capture timestamp, and the local
# item id of the disc card to clone (1,000,000 + disc roster id). Pages are read from
# https://web.archive.org/web/<capture>id_/https://showzone.gg/players/<slug>. Base players were
# chosen by pitcher or hitter, throwing and batting hand and height, then by era: youngest body for
# Rookie, Breakout, Future Stars and Prospect, oldest for Veteran, then the card's club, the disc's
# flashback body when the Live club differs, then position. An optional fifth field names the first
# game version whose disc has the base card (1.08 for a base the 1.00 disc lacks).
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
20-84-all-star-ken-griffey-sr 5810733635b8629df4a4badaaef78f6c 20251009205339 1016281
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
20-89-prospect-bobby-witt-jr 363b27721bc30b0327f475f174615752 20260308230316 1018935 1.08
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


# Archived Live ratings: ShowZone slug, official item UUID, capture timestamp, disc Live item id, optional overlay mode.
# Two rows were removed because their archived captures hold no card data.
RATINGS_LIST = """
20-50-live-joe-mantiply 771a83c3aab78a8115be5e2e93d2b534 20250714092724 1016243
20-50-live-jose-fernandez bd71244c9e7f8c7835251fa4c63a4996 20250908103214 1016932
20-50-live-ronald-pena a12f16f776b4474dc5c342c48b254df2 20260120211100 1017337
20-51-live-aaron-slegers bac146ef43c3c4fd224c5444e60faa93 20250208170127 1016503
20-51-live-allen-webster ad0e1110d4470fa5d4b1481688337b26 20260217204534 1015147
20-51-live-james-norwood d2328daaa6a0a581028bda7a8d069510 20250617165000 1016794
20-51-live-luis-oviedo 4bf2f4056dadc488484d7ae8a8aa5b1c 20250210195906 1018838
20-51-live-sam-coonrod effd6e9cd3f0b5bce88107b4cbcd4a8b 20241213022102 1017111
20-52-live-josh-sborz f1291fd5dfbeaea377eaad66b2623961 20250617161326 1017066
20-52-live-kurt-hoekstra 7e7bd5a0f24d768d84aff7ec4ebb04f6 20250426050958 1017585
20-53-live-colten-brewer 1ff499dfd246597828e415c43589fb4f 20260308053114 1016684
20-53-live-kevin-ginkel 0c24bb115003e07539daeb5370faf136 20250208065622 1017233
20-53-live-taylor-guilbeau c7c9a9e56779cc8e8a35f5507c5bd939 20250712104017 1017249
20-54-live-ian-hamilton 33ba731f56849d09c6ba6947245b1df9 20241206181949 1016937
20-54-live-javy-a-guerra d348734a9ee240ebc4c0937a6e755621 20250617223534 1016716
20-54-live-miguel-del-pozo 37a58819258c4653097f0f9ee6b5aa3d 20260214232940 1017251
20-54-live-nick-hernandez 7a57c8365d08d6e59766f52df5d95881 20250805132742 1017404
20-54-live-parker-markel 1af811e7b980f0101940cface13124d4 20250218131525 1017098
20-54-live-randy-rosario c3fbc138598bb208f9a02bff183976c3 20251010061924 1016413
20-54-live-robert-dugger 99b824ede6546f5b83b7d2b66e4d8042 20250621180146 1017232
20-54-live-tyler-higgins be3c7fe586ab8b69887e6b0f52bfe9b9 20260216175453 1018014
20-55-live-anderson-polanco 32075cd98185a51c9d1b2733971a1713 20260308040025 1017899
20-55-live-cody-sedlock 7319ab82e4a5fee3bae412ef5a94277c 20260218182744 1018604
20-55-live-dillon-maples 807288f81a9916731097e87fcd150282 20250209050253 1016533
20-55-live-dylan-lee c9853b7f3e79b470ccdafbb73b8f5dad 20250803120454 1018283
20-55-live-jackson-mcclelland 1728d501a3f6b21fc9c23f45b43a10f7 20250712002039 1018197
20-55-live-jd-hammer a2d9c0fd6720cd8a8684dd52ef32deb8 20260213093814 1017112
20-55-live-joel-cesar 61a503752c569b478fb36a5427e14afa 20251112195652 1018134
20-55-live-jp-feyereisen 4f0c0b780223804e12d97832d172a363 20250916105032 1017751
20-55-live-lewis-thorpe 6384005339beaf4d6041491b9bb75bcc 20250708113556 1017173
20-55-live-seth-elledge e6a01bad243e951417c655ab34e09f76 20250423090617 1017481
20-55-live-terrance-gore 1ce04284ef15be769958c668292573b8 20250916160629 1015610
20-55-live-vince-arobio 79a60ddd18a394faebab43aa57bc83e8 20250806220056 1018461
20-55-live-wily-peralta 69ed689cb7316b5ca9e88c33cfc65b78 20250621180814 1014586
20-56-live-branden-kline 8ac0b1aab32e3f93c68e275171f099b9 20250811021956 1017061
20-56-live-chad-wallach 643d9e3a6e58bde642a3ee358ff7b63b 20250915010123 1016514
20-56-live-chance-adams 0ed5055450adbd836945761a6fa43ee0 20250124042042 1016881
20-56-live-david-sosebee 3a55a38f5f96deb7a6064d9dac177151 20260210084027 1017463
20-56-live-jake-newberry 1f18933ca1e531c1eac9cccc4952a03b 20251118013800 1016917
20-56-live-jason-alexander ec18f50d1daf3212ea3b33e7f884ce12 20250915010219 1018219
20-56-live-kevin-maitan 25d55323f4e0a8da13ad296f41c8c574 20251009014735 1018804
20-56-live-michel-baez c9535ee549d198a4b146a5a81e0a6450 20250710182158 1017202
20-56-live-sam-williams e7bf1017621f65d4e7858af08b345bed 20241202125830 1018039
20-56-live-sean-rodriguez eac5c2290889d8dcdb447d15336568f8 20260113102313 1008826
20-56-live-thomas-mcilraith a55703897794aad1d95721677a93c826 20260210155708 1017980
20-57-live-deolis-guerra 7209375983416cef4eb2d1007716ce7e 20250715070937 1015837
20-57-live-dylan-davis 3154b34c13ecddb5ead7d817b058ebc1 20250717123409 1018342
20-57-live-jesus-cruz 2937ad0c0fbd0054fe78eca0466fd677 20260118200821 1017477
20-57-live-mitchell-tolman f783291f4748c86527b42f5ec3ffa9b6 20251014003328 1018168
20-57-live-nolan-riggs 193c41415729c936d40a3a927872bef3 20260307184650 1018365
20-57-live-reid-love c8b5d36d0dec07c3fd195e3544df6419 20250715010417 1018590
20-57-live-stephen-tarpley 48f878c04b5815a87f9421ca27d6b49c 20250813002619 1016943
20-57-live-tommy-nance 4ad9f7e1cf5cebb527c4e32e090bf902 20251111113421 1017849
20-58-live-adderling-ruiz 4dad26de916a6570f06503163a4ab660 20250613063254 1017340
20-58-live-alex-blandino 9732e202ad7af4dd76eecd5f978cc96e 20251116155430 1016682
20-58-live-austin-adams c64e9c3927db744afc824dd2c8d81008 20250917201704 1015553
20-58-live-blake-bivens de0710a8b5695c459f593e973732f87e 20260210154721 1017520
20-58-live-carson-fulmer fd2dbdcd4dbbe9512ba1a119014f6a5c 20250623161428 1016157
20-58-live-chance-sisco a8c53374ceb93e284a7bc60825255799 20260116190626 1016542
20-58-live-chris-davis e5d0a99e3684733914f594116839e0c2 20250617171756 1008956
20-58-live-cj-carter 80768ecc022663e2804589f5607a04d9 20250709053414 1018271
20-58-live-daniel-camarena 74eccde1710c32f8ed1a5d6b3c26ab44 20250617225144 1017182
20-58-live-david-freitas 85387a78160ec385df3dc4a589d62dd7 20250428185639 1016517
20-58-live-jake-romanski 388966d8d6ed9d50cf2224bb52890be8 20250809214824 1017809
20-58-live-jhoan-urena 90253ae61c07456e5fa65da0c0f17d9b 20250617162248 1018257
20-58-live-joe-zanghi a1403d186f75b3ae39bd85be804b0116 20241202164325 1018003
20-58-live-jose-cisnero 721884708856a1b9b60f770bbb79e790 20250916204939 1015143
20-58-live-junior-fernandez e3dcbbd3700f2751672af339581d8fa3 20250217142632 1017242
20-58-live-roemon-fields 5c2d8be7b4d5836ebf6e70455ba735df 20260306110154 1018185
20-58-live-ryan-jeffers 16443e0c6f6e4a400fd0164b3c406170 20260123102820 1017711
20-59-live-cody-ponce 489d2e63af438bd79fa555e00ba73e2a 20241208003739 1018159
20-59-live-edward-cabrera 6a975ab39190974c74584462181a78d8 20251017143616 1018270
20-59-live-francisco-liriano 6bd317c7e4bd9f801389bd8878d7d6f8 20260216171440 1003645
20-59-live-hector-lujan 70511a1284530a38874efc696ec1ad26 20260213110502 1017717
20-59-live-hector-santiago f2afe528c2c2f40295e93845a848b9dd 20250717130012 1014700
20-59-live-jacob-condra-bogan dcae12740b8e5aada9483b428027d6e4 20250909184600 1017317
20-59-live-mac-james 95831099d5d2171aea50c24de5332f73 20250614145441 1017534
20-59-live-rafael-montero 6ec5953819c4a9de372a20282b4d7b98 20250708110412 1015362
20-59-live-tyler-kinley ac277d3015e944fb761335665b83f5f4 20260122125123 1016654
20-59-live-yeudy-garcia a37274fe2268a119c3fe913af5446ad9 20260121184521 1018140
20-60-live-chad-sedio a2409913883bc192c1608d76c6a47596 20250711213153 1018562
20-60-live-cooper-casad 5546524ac938e99381090b48365c0740 20241206204904 1018340
20-60-live-franklin-perez f7e38046dc880ae3144b422c84cb83e5 20260305175936 1002930
20-60-live-jose-suarez f470fdd03171fb2bfe46d29c9f3e9306 20250215104700 1017126
20-60-live-kevin-mccarthy d5e9ba54e40b437fa3f565d71818581b 20251018171747 1016247
20-60-live-lt-tolbert b45e759c405f0c30ca3b26dbae3f0424 20260216075125 1018123
20-60-live-mitchell-white 0c117e6a0b3f700bd997a11500a5c2e2 20250806235833 1017650
20-60-live-tom-hackimer 0b6412624cfd8ebee546fa2dc1db6945 20250620043301 1017708
20-60-live-trevor-megill 741827c5530ba062a192fc83b86bbec8 20250617174346 1018019
20-61-live-adam-conley 0e4b276ab6c5b327772e80cc543a0049 20251108160132 1015815
20-61-live-alex-claudio 60a7799873854c9ccd549ec39c8efddf 20250719214039 1015582
20-61-live-beau-burrows dc682fe74bcd4780c8b5592a127f7813 20250122184419 1018535
20-61-live-david-rodriguez 75c0a8c5e57cae8ec9c7fcfeadd5331e 20260216122343 1017556
20-61-live-franklin-barreto 15d1a16e5bc7257729c4927f93bb9747 20260216121002 1016428
20-61-live-greg-weissert a5a0c5ac425e42b153a40f2395a98acb 20260212214941 1017467
20-61-live-jacob-robson 82aa20a74dbe3e0e85c23ba8d645d3ce 20251111104224 1018560
20-61-live-jake-peter 4bad5bff81a6c882200496950260a6e1 20251207001413 1017632
20-61-live-jake-woodford 72ed91f272d521b8337e030fbb0d9810 20251115213824 1017517
20-61-live-jo-jo-romero dcd1f29d5cf389f753b87b30f472c6f3 20251009015700 1017952
20-61-live-nick-zammarelli 40ac95aeec79dd0944f40d8d4525fc9b 20251015030219 1018532
20-61-live-sam-haggerty 0e9d48fe4fca69a47f5353d0a62333c2 20251213033430 1017274
20-61-live-travis-demeritte 4ca1b8216b221669a9d9ef5c4900fda0 20250803122506 1017221
20-61-live-vidal-brujan 16ecd261ac5088aee91078bf5225abd9 20250618025558 1017522
20-62-live-andrew-wantz 4b2134c632519e481f1f2eb249d706ce 20250813074516 1018258
20-62-live-dylan-covey 8ad23dfe1f0141fde8b615539dcd9a66 20250623163802 1016310
20-62-live-ibandel-isabel 9926b3ed9e0bc20b2ed7f32711b8b45f 20250618181354 1018435
20-62-live-jc-millan 626c8e06612900e985ac01abf663cc6f 20250418220958 1018288
20-62-live-jonathan-loaisiga a4387208e38886fe95a8f8d4aa77157b 20250907144024 1016767
20-62-live-jose-rojas 7451a2adba8556c1dd74192afb81fb07 20250617172522 1018250
20-62-live-kyle-wright c6078c876ca28b1c764e7dce3fe86ed5 20250807154030 1016952
20-62-live-leody-taveras 4d17ee846b4ff7813f91cf20c8177213 20250621174548 1016576
20-62-live-luis-torrens 0ee72a49447c71ff89c7486f191c69df 20260210161051 1016324
20-62-live-luke-raley 2e428b7bc6471fe638cb2aee110b8032 20260124033341 1017724
20-62-live-santiago-espinal dbc47b8c1f31c559de985ed898f644de 20251016001040 1018184
20-62-live-tyler-alexander 93b4b0554e64b009cb093db33d20b5ad 20250217181427 1017652
20-62-live-tyler-ramirez fbdada1d59af082c3bc993dfb44014e7 20250807005522 1017682
20-62-live-vladimir-gutierrez d9df28994e8a318d20f4a2598f5f16c8 20250617171429 1018432
20-63-live-alec-hansen 87714b79a84563173e3d0088286f51a7 20260218203922 1018472
20-63-live-alex-call dbaf25e052cd493640d30c7ef9a7a003 20250803114054 1017869
20-63-live-andrew-knizner 82aa105255909a3fc232c2a53821ebd2 20250806210547 1017123
20-63-live-anthony-seigler 19e733acd3ee9f9362a484e5915c132b 20250621174138 1018885
20-63-live-antonio-santos 457ad4752923de991424e3d0f5a6abb6 20251207005128 1018076
20-63-live-brady-rodgers 2b736f73615495dbfc8c911ef6378747 20251018172311 1016233
20-63-live-burch-smith 8f0ea5bcdb347609d6e66e60e3edf4b1 20250711215511 1015162
20-63-live-cody-poteet d40bdee0fd721835b35fd121261946f9 20250212035438 1018292
20-63-live-connor-marabell ad3a14270fa2d83b1fec766852384865 20250622060218 1017888
20-63-live-darwinzon-hernandez 98e341006772e083d61b8491ce48dd8e 20250617133026 1017074
20-63-live-dovydas-neverauskas d9972358fcf9b4ac79ca1dd8f4f4ff4b 20250620034558 1016349
20-63-live-drew-ferguson 69daeea8d60db98c428f11dc980effdc 20251015105641 1017398
20-63-live-eric-peterson 02280017830c64391d6e0f1331d47cb2 20250617065855 1017634
20-63-live-forrest-wall 132eb557618302f19126586eec17c6cb 20250614210831 1018214
20-63-live-isan-diaz 92664de43e5721bc5c0cfd1c31f08f30 20250616161307 1017230
20-63-live-jake-noll 61681a30d47dc8b1ec5180ccdec26ba5 20250613103208 1017044
20-63-live-jordan-sheffield 7fe059987fe6e9d0cb6a7c2e98874d4c 20250617163754 1017642
20-63-live-josh-roeder b2d2cf77d3f2786ea457f6631a67dd04 20260119135204 1018293
20-63-live-kodi-whitley 5c27c063fe2197bcca96d018127e66f3 20251216184742 1017515
20-63-live-mason-williams 98ff5000b5b118e27d8a4d8ea171d6dd 20250615031833 1008558
20-63-live-michael-hermosillo 279b369266fbc65a0f271fe465b9e8e0 20250424231832 1016732
20-63-live-sean-poppen 636fa06b74cdd6a17452e1e1ece7e7d7 20260218055814 1017161
20-63-live-walker-lockett 55cf3cb24c03af3505a373c353ef9b99 20250208161541 1016750
20-63-live-wil-crowe 67609c6cf30b7024ba5edffd76c70911 20250624063544 1017319
20-63-live-william-contreras b80ee7270cb478f771821dd00951ea56 20251216145523 1017573
20-63-live-yency-almonte ca570c2ce833788f763aba6fe591f7e5 20260216235559 1016773
20-63-live-zack-brown 14921c9b9789c4f280a7151316c93775 20260113093500 1017745
20-64-live-anthony-banda 4144092976e61a9c32e1c7b205d85452 20250907141117 1016467
20-64-live-dustin-garneau 5c9c7ad2ff3f850771344d964f94bae3 20250617144113 1015882
20-64-live-dwight-smith-jr 951ce890123574083ef53058265b0c84 20250617175527 1016383
20-64-live-jacob-heyward 44e67a303e887000a5489eeece7f6d14 20260116120136 1018349
20-64-live-jacoby-ellsbury db20613d4556a700b9a55120254dfa1b 20250617163403 1008634
20-64-live-johan-oviedo 6c18d13e9a2e04855a83a6ce1a9117fe 20250806153642 1017503
20-64-live-justin-dunn fd5e90020fbd7cf001751decb2397038 20250916203517 1017294
20-64-live-justin-lawrence da2ffb5687d0e20069a8921eff310602 20250617174035 1018066
20-64-live-martin-prado c028b7dd285d13e19ff7a4cabf8bf700 20250617164743 1003845
20-64-live-mckenzie-mills 2ebf0711a9530f81674979d19b89f179 20251216174517 1018290
20-64-live-ross-adolph 39e492b84d4ffcb5bb0fd3552851953f 20260113102125 1018666
20-65-live-austin-pruitt 99f177d5be3272d4653bef31e6e235ab 20250617235940 1016320
20-65-live-brad-brach 08a99fb7ccec24ad3dc8df8dd5d64481 20250708112457 1014757
20-65-live-braden-bishop 870cdc098364cd289859df80d41ed571 20250713135428 1017033
20-65-live-bubba-starling c18171305e73faabfa61d61c41a420ae 20260214193028 1017187
20-65-live-greg-bird 614d380ca5e894605a1fc6336526135a 20250710141853 1015878
20-65-live-jack-mayfield 49b2e2112f4e7f769bdc0e6f9cc64b22 20260113185549 1017113
20-65-live-jake-bauers 0bfe03cfc86690d2808a0b1a9ea20d8e 20250617224134 1016756
20-65-live-jhoulys-chacin acc5a1951893d301076c85e2004d3acb 20260218085722 1014177
20-65-live-marco-estrada 60ac6b2b45761ed2546e7c0bd38d5e3d 20251118095125 1009021
20-65-live-sam-dyson f2e624030d1505c3aabc60d22dc1022a 20260218062636 1014972
20-65-live-shane-mcclanahan 983fed3ee5f2389b4ce0dc7486dfd8a8 20250915004111 1017542
20-65-live-tim-collins 3a7bb8fa6495ea31ccc387f275233141 20241202171508 1014576
20-65-live-tj-mcfarland 323566d872808302651bca7efa889e38 20260213094926 1015125
20-65-live-tommy-milone ab65e1a4d850fa15d38469a1ad02ce90 20260213171716 1015677
20-66-live-alec-bettinger 3a1f9e5507d13b7ef90e08ab05737391 20260217091812 1017743
20-66-live-andy-ibanez 7736debbc2c6bca58345c22dd791969b 20250709035417 1018320
20-66-live-blake-swihart c5cb484bd251d37d9cfecf49e8cf38db 20250617233826 1015775
20-66-live-brandon-brennan 335ebb59c2d4bc89cef80c692c9a10b7 20250714091457 1017034
20-66-live-chris-rusin 77564bf7319c01be8616ef37ce799098 20250622061839 1015012
20-66-live-dakota-chalmers c3d54b1a928304d7dfd75c1c8f5ace33 20250917083139 1017696
20-66-live-david-hess 04ee08ead1a259009cab6b2198fb6d93 20250615022808 1016690
20-66-live-garrett-cleavinger f119102d0355bf1f5ec71ff016c84466 20251117030605 1017920
20-66-live-jake-faria 8a3409e2854bd754bc0a23da7616a471 20250711220320 1016407
20-66-live-jarlin-garcia b1769d94389e6138512b844516977225 20251213191135 1016089
20-66-live-jesus-sanchez c718e60757f35ef35e0a9040b0a3f2a1 20260119163547 1018294
20-66-live-john-hicks 18d30de5260b28e09faee73740f523d2 20250808120434 1015899
20-66-live-michael-siani 116650d7df20a72399fbf9c588a9bb97 20250708105008 1018889
20-66-live-monte-harrison 3ca498a36de1c5eb1c2d01f80341383a 20250614112745 1016984
20-66-live-rafael-ortega 5b88f3e86f89a892d7677fffad99c65f 20250715133151 1015062
20-66-live-sam-tuivailala b715ef4defb930547a3048e68d932f50 20250614133747 1015642
20-66-live-sean-newcomb ab283395384815f89a14d508749d5c8b 20250708112202 1015991
20-66-live-tyler-wade 28bdfd5f057764b54c38770f95c69f2f 20260214225013 1016444
20-66-live-xavier-cedeno 75e604afe33f43eb0d06373b383ec430 20250423090133 1014799
20-66-live-zach-duke 893cba398418b8cfd0fe1a08e83f6224 20251108145615 1003585
20-67-live-adam-engel fa45afecc42bfd2ed529042f9e9df9b9 20251107221923 1016394
20-67-live-blake-rutherford 602a3d4a4c3542eef209745ec8d6fc5c 20250717125752 1018491
20-67-live-brandon-marsh a94334aec8564d8a172c5782288d5069 20250620142400 1018241
20-67-live-daniel-mengden 737db06851aa4224553a728773b50123 20250807010827 1016120
20-67-live-hunter-cole 861288f2a22d00fd516d7d104c7349da 20260218151714 1018310
20-67-live-hunter-strickland 3b2dde702df788b53316c6b6e8c3bd9b 20250811014630 1015629
20-67-live-jared-hughes 51e5fad822a6f63e051ad8b5db5239d2 20250807010926 1014794
20-67-live-jazz-chisholm 65f4d68a152bcdfb558e48afafe24a0a 20250806210647 1018274
20-67-live-joe-hudson e7a7ad701181facf685c60b1ba264363 20250428190402 1016958
20-67-live-joey-bart 182225ff10529aa86e60448b1eba2d0f 20250615033144 1016975
20-67-live-jorge-mateo 38cdcd4e817aad01e8408901fa10f392 20250918092655 1016274
20-67-live-miguel-castro ee4fca620799b0962f344dd8c0dbe4b2 20250617174658 1015722
20-67-live-peter-bourjos eae09666cb6c5eb0eeedf06bc0b1c7fb 20250614080042 1014423
20-67-live-ryan-goins 29e7daaa3971f473a9406009cca3bed2 20251005131254 1015272
20-67-live-sandy-leon 0c651b9889bb8badce3de429cf39f99f 20250621135728 1014919
20-67-live-sheldon-neuse 075b352cd6b628c1b964ec661127d4fa 20250617175457 1017267
20-68-live-alen-hanson 2560a0bd703e8f66bd01786eda254e56 20250617165847 1016092
20-68-live-andrew-kittredge 7b3f65a67546eca7a9249e1310a6be4f 20251119112534 1016465
20-68-live-andrew-knapp ed5dbdd2da9881c10dc1a37f4472042f 20250426054525 1016318
20-68-live-austin-brice 7fc2067b7f0e5d86dd4dfa1340b93910 20250616061133 1016190
20-68-live-brett-martin 6ec52fc9886c13b7f97e5c5dee505909 20250708113311 1017073
20-68-live-brett-phillips e1415faa4cca7f05db92f1d66ce238e6 20251008104242 1015993
20-68-live-buddy-boshers 5f74f8625f41c155c6437067d78ca25e 20250617172147 1015260
20-68-live-cal-quantrill 6a148326712c649e4b738786289e9eec 20251208161944 1016800
20-68-live-cam-gallagher 8dd6c8ced32cca354f48b298d317d706 20250430103932 1016491
20-68-live-cesar-puello 5f0defdea77928719eec823841163756 20250617162329 1015719
20-68-live-chris-iannetta 794baf210c4725bbbbc089dffeb553bb 20260218085754 1008282
20-68-live-daniel-norris f1ac05f17b46ec530353d295ff77c508 20250710020221 1015618
20-68-live-david-hale 2c9f13441c3f36d9422d5de661e57742 20241209020632 1015306
20-68-live-derek-holland 60ff2f34a3371413aea763296e66b04a 20251216145636 1014068
20-68-live-dj-stewart e6acc054b69725e69cf494b3c8a94250 20260217214929 1016964
20-68-live-domingo-santana 6da987f4db3577a16f958f27c6d0a251 20260306113831 1015541
20-68-live-jace-fry b0957672158b7913f5abd8d6f4e9d50e 20251108103047 1016549
20-68-live-jake-rogers 95fcfe6012d7851f874cde5d3cb7e980 20250616022839 1017217
20-68-live-jalen-beeks b404579a33d6c50199eefb174df7b02a 20250710012448 1016757
20-68-live-jb-bukauskas f8e64e825cf4fd949b32961ad1b4312a 20250616160801 1018093
20-68-live-jordan-romano 6e27be9c3876f321e484dd39f98151c5 20251015123606 1017139
20-68-live-jose-de-leon 6e7779e8eb6f0e0ab828f25c966aa225 20260305231653 1016240
20-68-live-jose-pirela 5a271f2b9dd5fd7223ec585c6ec1fe69 20250615115816 1015649
20-68-live-jose-trevino 80cfbf53d537457298be2f3ffc1831d0 20260120215707 1016769
20-68-live-josh-james a61d04c4458e15ba36380b95e0a76780 20250614203919 1016939
20-68-live-keon-broxton a2b4d8fee5c06984ec6a9610196140dd 20250615022416 1015941
20-68-live-kris-bubic 92420e6fbfb1ab3ecd4bc48b3bfe904b 20250216091557 1018693
20-68-live-kyle-funkhouser 11584937864e247cfc02d45725d65e87 20260210204038 1018543
20-68-live-oneil-cruz d0df036bf29fd4db6e3fadab6b314715 20250623160415 1018136
20-68-live-thad-ward ec345c4ea8758243dc3d1424ff9f86b1 20250621165354 1018928
20-68-live-wei-yin-chen 7c667fcefbc8afcb8641fd246d60c462 20250615031450 1014851
20-68-live-wilmer-font 6f16fbb28f5e4ceb9243f7e2e4f0af04 20250916202748 1015056
20-68-live-wyatt-mathisen 4c600743a60302ab380fb726cd7c49a8 20260307184632 1018111
20-69-live-adbert-alzolay 47bae4cea2f848fe1d91c9051a300a29 20260307054757 1017142
20-69-live-cj-chatham 3de3b7d9e1ec9e717cf6f5182c9546ad 20260211062714 1017779
20-69-live-danny-salazar 0067035172fc786488ff7c6317ed88c9 20250617171317 1015223
20-69-live-drew-steckenrider c05335c6fe386e872a058f0aab51f79c 20250616040228 1016386
20-69-live-eric-thames 8d0847366a208968be344b7c3e595291 20260112235509 1014634
20-69-live-guillermo-heredia a552e1db6a1c7dbac243c72a8d3140bb 20250617144839 1016175
20-69-live-hanley-ramirez 0ace14f7dd3d8e29870664c6fa021440 20250821134238 1003689
20-69-live-jacob-barnes 696fb322493073d42be4fafa2a7b6f77 20250917054203 1016114
20-69-live-jairo-diaz 91e1dd5f3d0336288082f26734c6de08 20250616164557 1015639
20-69-live-jt-riddle a1586e7f74cf657118882142543e02e0 20260216175016 1016332
20-69-live-justin-r-miller db7c26161301a4e7bf1de14fe953edad 20251208170939 1015453
20-69-live-kevin-plawecki be8f254ef25c5a40ac8b395ed4fc6033 20260123204749 1015755
20-69-live-matt-foster d538fafd2c832e8cb5d424d68dc7f8af 20260212225711 1018469
20-69-live-mauricio-dubon 6f53f6d0c952a949b75444785c3a1399 20251109230758 1017183
20-69-live-michael-chavis d37db81b770e9c7f95621cf281a50deb 20250617065553 1016976
20-69-live-richard-rodriguez e1940719f77abe2ef9a5249421ac8492 20260305171259 1016540
20-69-live-ryne-harper 8de91ccecaa259579f4184ce2f632609 20250209185338 1016395
20-70-live-anibal-sanchez bf518eabe3a80902d6ee77a87240d0e4 20260218055444 1008003
20-70-live-corbin-martin 977ff9171360694b980e08c49b3579dc 20250124065305 1017099
20-70-live-dom-t-williams 7c9357dc1384365a339ee9de0b1f5766 20250622091438 1018529
20-70-live-jake-cave 601c4fff3aeb8b4c5e7b89fde7a6ba34 20250807194739 1016731
20-70-live-james-pazos 1ef101de84f042e4d763e3235785e0df 20250622042822 1015906
20-70-live-jonathan-holder afc07ef2e4c5839b6b821f6d2974e407 20250916192344 1016231
20-70-live-luke-jackson ae2da010af91a365a412e97d26ae4e59 20251116223326 1015354
20-70-live-mallex-smith 1ebb1d1f55c09d87901fb445b917948b 20251115201957 1016049
20-70-live-michael-feliz ea71556cadbce22326aa0a482b1f0280 20250616042441 1015798
20-70-live-mike-leake 83db1518c5bd4e9bf12fdf97de0d29fc 20250806062642 1014274
20-70-live-pat-valaika b541f9935c1b4824b94f71c64ee36e6c 20260119165356 1016253
20-70-live-taylor-ward 4acf4a742fdb03b02c34208064629965 20251209141929 1016913
20-70-live-tim-hill 10ebdd866f01fcebc9d0661a8eb34a9f 20250708115947 1016671
20-70-live-tyler-chatwood 13e7bee3b430044417f76cc1a04dcb33 20251017144853 1014602
20-71-live-adeiny-hechavarria b923dbd86db34a1294e93af71efb59ad 20250715070812 1014676
20-71-live-brad-boxberger 46fed9ea4097abfe7799de65486ee1dd 20250710002917 1014947
20-71-live-chase-anderson 6d7364731230122df155fddea6878dd3 20250715071140 1015467
20-71-live-dan-altavilla 21e7b6bc0412d4aaaf4158fdacb1d1ad 20251116000221 1016217
20-71-live-erick-salcedo ab6fe89d793b5a3c4153692779cb0680 20250710140119 1018252
20-71-live-gary-sanchez 2e71e53e5d5315b15a4c18f100a15227 20250618174511 1015368
20-71-live-jaime-barria f5043e335ce8e2caf79cf0e80220b161 20250712085718 1016679
20-71-live-ji-man-choi 1dc43216fffa0191d44329797ac898c0 20250815031515 1016028
20-71-live-jorge-alfaro f1a425f699458e09372b5da49c06fd33 20250617230646 1016213
20-71-live-kyle-gibson 80f3f5f7b631b0e974a4a4627672e73a 20260214204025 1014672
20-71-live-mark-trumbo 96a8b6d3cae8b7a850188eebc0d1ecd7 20250619125907 1014236
20-71-live-mike-tauchman ffc87aa6d02f68087d1978176980b783 20250916102906 1016450
20-71-live-peter-fairbanks 4a2ad15a73d498efa82cc2893a52d08e 20250419221645 1017134
20-71-live-tanner-scott 21b12b67cb6ff82b0d5e9e1d96d4b56c 20251109231444 1016563
20-71-live-tony-wolters d281706a315b6f8c5854acc72059b2d0 20250614104009 1016050
20-72-live-adrian-houser 89ac3847f89c59936579cfc2ce0454ca 20260305231713 1015942
20-72-live-billy-hamilton ba0909e302db12f30293fed31693f19b 20251209134351 1015286
20-72-live-brad-peacock ed7c2df00da3928f799751b048ed5ab0 20250614080000 1014797
20-72-live-collin-mchugh 357a689f054e8c8b3ea30d0492c52932 20250623163652 1015018
# Dee Strange-Gordon was listed as Dee Gordon on the 2020 disc. Same Live player.
20-72-live-dee-strange-gordon 5be6828ba1f517ca9e6e249c5db867c5 20260123172223 1014660
20-72-live-dustin-pedroia 9e4d9bfa1ae32b4633b54bee4c765fb7 20250710010027 1008270
20-72-live-dylan-floro 4216a63a4a40cd16ad257098ec9d361a 20250717214754 1016152
20-72-live-eduardo-nunez 67455a0673f5cf26deae5b270c003e83 20251010161146 1014448
20-72-live-erik-gonzalez a6ba303643aebd67909eb3be9dc1a549 20260114093725 1016158
20-72-live-harold-ramirez 845803d7964d4fe814b629e902e01f40 20250623162355 1017100
20-72-live-hunter-pence 5ee85f64aafcce6b24e3e1171a475ea6 20250617143615 1008577
20-72-live-jharel-cotton 63b2bcd96a3981153de8111edeeca175 20260123021329 1016239
20-72-live-julio-teheran 38931085302fed7608c6c0a28566b7b3 20251118015913 1014625
20-72-live-justus-sheffield 6f8a8fddc4946caac0f3c34f016839f1 20250715185843 1016965
20-72-live-luis-arraez d77990419e2fbb54cb4aad96f09dcf76 20250715192952 1017102
20-72-live-matt-beaty ce518001633ca4e1f2ae4b02f4dcb11f 20260306111415 1017085
20-72-live-matt-carpenter 50901a6542ade98ecedba98b403134bf 20250617170240 1014658
20-72-live-matthew-boyd 94ae76abfd4a0a692a11c54041f5c0b1 20250616165210 1015835
20-72-live-melky-cabrera dc5cd6ec5b2df75ead63c98d5963e732 20250822093348 1003610
20-72-live-nick-pivetta 08bdd4ccdfefb4a7ad7757fba080aa28 20250621171115 1016347
20-72-live-robert-stephenson 9f11e692a2a53a8382be86ee9713763c 20251115232959 1015374
20-72-live-scooter-gennett 05c0ea71086013588050cb7762de5385 20260218174826 1015187
20-72-live-spencer-turnbull 80a777588c741a17fd957b8b989dd4c7 20251212125348 1016962
20-72-live-stephen-piscotty 4e731a273a4f480aadc865db1cd9c448 20250623151336 1015855
20-72-live-steve-cishek 010cf6733ba79252a80674668054f335 20250712095316 1014489
20-72-live-tanner-roark 7c77f048a2d02e784926184a82686fa0 20250808020133 1015256
20-72-live-tim-locastro 383b440962aa48e9b4bb8b51701bb76e 20250617230720 1016565
20-72-live-tucker-barnhart dbf3005b46d0a2f32b8fd89ba4043946 20251112233058 1015438
20-72-live-yohan-ramirez 64d7ab5eee2954ec5ce20cbbd06b1125 20250617232735 1017418
20-73-live-austin-barnes 32cef736ada0ce942d53dd2c8639ed6d 20250617234509 1015791
20-73-live-austin-riley d007a4b803c8d4ebe66f9a52e097a418 20250623161502 1016801
20-73-live-brad-miller b8b687939c2ff82c6cc395c7de783262 20250713133924 1015216
20-73-live-carlos-rodon b3579acde25b2dab713999fa7f42c914 20250616163524 1015658
20-73-live-greg-allen 1dafefd96cadff8d26613a66af7d43a4 20250813111042 1016515
20-73-live-jimmy-cordero 7cd26db58f0de31308f6954245630c03 20250623163053 1016879
20-73-live-jonathan-villar 985aa2a6eaab6a639938cd53e71b16ec 20250719203205 1015237
20-73-live-jordan-balazovic 92740316e784a1ffbc6263cda396b05a 20250218135226 1017690
20-73-live-keegan-akin 50809a3cabc234a84659bb41cfce0f9e 20260308043454 1018571
20-73-live-nick-madrigal 3c0e7686e6e39489f6a45f6c7ec0dddb 20250815024149 1018478
20-73-live-nick-senzel 2ab8edb933345c598252fbc36c8b9ced 20251208171418 1016575
20-73-live-paul-sewald 8b0a6e823972477463ff90b9e804a70c 20260214194815 1016333
20-73-live-todd-frazier 1cba40e3efa7040ac28c0f065f7cacd1 20250623162326 1014643
20-73-live-will-harris a8440eb8255de1b6ca1a13b7a6c351ea 20250623145351 1015008
20-73-live-zack-godley 4c5aebdcd06d236d4046d2cc0b8a774e 20250623163505 1015857
20-74-live-albert-pujols dbf490c1f56975518c48bb8756538684 20251016102108 1001312
20-74-live-asdrubal-cabrera d2fd2442ea1065e9f10ef41766dbd0ec 20250618181536 1008685
20-74-live-ben-zobrist d8fe904972d8f83f8c9de25f7226711a 20250614104511 1008035
20-74-live-bryan-reynolds 274aa30dfa6ebfc053832b395598c1aa 20251112233636 1017065
20-74-live-greg-holland dfb5185fcebd36be73800d8c7549b49f 20250909110054 1014421
20-74-live-jimmy-nelson fa5739b0a82f56a52dbdf64e32a969c4 20251216120806 1015290
20-74-live-johnny-cueto bb3e90115fe0edc297846a47dc731ae4 20250426040018 1008816
20-74-live-jordan-luplow bd1bb6b87180689231804f4ceb383485 20250614132607 1016479
20-74-live-josh-reddick c61ab3254a8a0d55aa901aa8649460c9 20250807002938 1014188
20-74-live-marwin-gonzalez 498a0fe7d23bd74df53800a9719abf7e 20250715223120 1014858
20-74-live-oliver-perez fc4166d1b1e192f650ee2d807b54c943 20251118011101 1002611
20-74-live-tyler-clippard 920530cb8744c679e3a2ece84f1d5ce4 20260119055351 1008594
20-75-live-antonio-senzatela a7c1543e35a5fbc383363e39ccb7701d 20250709035847 1016329
20-75-live-blake-treinen 010d18a1aeff169f741b6fe97fdd6a1d 20260212211806 1015447
20-75-live-brady-singer 1035ebbcd852fb94aeff17e3c7f76c07 20260308041620 1016992
20-75-live-caleb-ferguson f8f2394347595ff31db6d61e584dc346 20250617172110 1016752
20-75-live-cole-hamels 775895803f468b282a3abb73fe838503 20250917213838 1003872
20-75-live-deivi-garcia 3bc4d452b20e38b525cb377b38b0561f 20250211030925 1017442
20-75-live-elvis-andrus 001f35b87b35111bcaf1087426d2884e 20250708121649 1008828
20-75-live-jay-bruce 4e707d76187a59849aa3ec1f2219a9aa 20260213102557 1008762
20-75-live-jeff-samardzija 8e658a7376fbef31c3bb99e4dc2c7d6d 20260118171654 1008827
20-75-live-joe-musgrove f9eb559a923f2ec46c474acd132f5063 20250613100029 1016177
20-75-live-joey-lucchesi 67107e5f6f1efb4409c37abd1645b0f5 20250617070309 1016672
20-75-live-john-brebbia 829986ab9445b46f3bd8461eff19e412 20251005132647 1016391
20-75-live-jorge-soler 4f828f34eab2d78b161b5c097b645a38 20251211100243 1015372
20-75-live-jose-quintana 5bfe535c8d57f2ecb1d83dd3d83f6a61 20250807160309 1014910
20-75-live-josh-taylor 8c22d6f99007d77ad122b1de7e5ce6c3 20250710110444 1017122
20-75-live-marcus-stroman a8edf505b8c0d810010b3573c9316929 20250618000129 1015376
20-75-live-yoenis-cespedes 8292c2c5afbab7549123a2640e22044a 20250614111018 1014850
20-76-live-aaron-bummer b17dd06dc3e1db6768768c56cfcadd40 20250803104958 1016476
20-76-live-adam-wainwright 155c238e516a4518c40b498dd4aaaba5 20241209093920 1003706
20-76-live-austin-meadows ae0752582ef51ba1b182f3d7f7cd9751 20260210142644 1015360
20-76-live-avisail-garcia abe9685dfe5c5885a866b7d1c3527d66 20260307183521 1015026
20-76-live-brandon-workman 413e4eb37de01f40522e28ecdc268639 20250620131138 1015224
20-76-live-brian-dozier b59362a85e1078197f5b82c0e96de5d8 20250618181816 1014907
20-76-live-chris-archer 6d40ec3be79e2666c5449e768c0bc509 20251115214916 1014554
20-76-live-chris-bassitt 50944271f670c03e921a91a8bb616d29 20250710075924 1015596
20-76-live-corey-dickerson e85d902e5519fe6df5f4e1a723cbc7d9 20250717124146 1015208
20-76-live-donovan-solano 65546ed1aea0d4a89d6aa035968c2a3d 20251205111718 1014929
20-76-live-harrison-bader 83736f851256ebfd392d677baefc775d 20250614210238 1016473
20-76-live-lucas-sims 796a13649f7504836cc88fd7b385a278 20250715234001 1016483
20-76-live-manny-pina 882d23545f95e15c6e05355cd457d0bb 20250712102706 1014239
20-76-live-matt-barnes 948293861c909e3437577b0388302346 20250809213614 1015339
20-76-live-max-stassi d1aeda1fa313469bfc588fac96d6644a 20250714094547 1015270
20-76-live-patrick-corbin 5246c96db29909e5fc9432e1db33c2b5 20250716081644 1014892
20-76-live-robbie-ray 7b27ab2fbcbe3b67935da0694742ed0e 20260211060729 1015470
20-76-live-seranthony-dominguez dd61b41d5b91a9a09e504f025a87553b 20260114104843 1016719
20-76-live-victor-gonzalez 512182619d12ae0863827b7e5ab97f19 20251120003712 1017620
20-76-live-wilson-ramos 3958f53d13f000006c688ac027e34d2a 20251112113127 1014363
20-77-live-amir-garrett edc11ad645bab544e01f77d9d4e7cff3 20251010161452 1016315
20-77-live-carlos-santana beb405c52d26c065acc78d558251e512 20251117063444 1014159
20-77-live-craig-kimbrel e79877ffd47fdef9d994832b365071c1 20250617082634 1014367
20-77-live-dakota-hudson d752136587ea829e1f5c07ceb23dc72c 20260213100152 1016817
20-77-live-danny-jansen b179d3a9bbbced0f0166f41f232ee2e8 20260116191437 1016910
20-77-live-diego-castillo f339e1789582cc3bbe44b27ef01b3617 20250616040900 1016755
20-77-live-jake-diekman 7757c9e5178fdb7d4d39207ff91840c3 20250623160642 1014920
20-77-live-kike-hernandez 42e1c072773f59e53d4cfa02d398c552 20250615120454 1015542
20-77-live-masahiro-tanaka 386db06624c16f236b9815a220896e90 20250807005704 1015377
20-77-live-miles-mikolas a48884d23209d41ff619426412acae4f 20250418233059 1014908
20-77-live-rowdy-tellez ba3f349ccf03db34ffe32da4a234cad2 20250617164711 1016945
# Ohtani keeps his disc pitching role and gets his season-end hitting attributes.
20-77-live-shohei-ohtani 53da08266aad6be6bdb9da7f238c6c38 20250716083706 1016578 two-way
20-77-live-starlin-castro 4d9d05d77cf26dc3bf32f66728a43787 20250710142622 1014258
20-77-live-victor-robles 4551fd9a0e034446ba3df68bd6655523 20260305232043 1016276
20-78-live-jose-leclerc 6c1aec706ffc46d4bb34dadd5b853be9 20250807065327 1016153
20-78-live-kolten-wong 9246bffe09c17934ccc7ad81a31111ec 20260309001730 1015054
20-78-live-nick-ahmed c92c2cc982b4aff542f0cfa4cab0895b 20260207023414 1015530
20-78-live-willy-adames 2a8b437cac4fd7012194170f76b385fe 20250912100318 1016269
20-79-live-dansby-swanson 89188e01d32520f2c127da5a731796da 20250617063810 1015996
20-79-live-emilio-pagan 12b25b878c7297605a57d9a104de9976 20250621141634 1016359
20-79-live-jose-berrios d654f409659a00d1deb409b7dbd6b62c 20250617172037 1016072
20-79-live-rich-hill daceb01279633a581b12e34aa3653c6e 20250711214044 1003596
20-79-live-willson-contreras bdd928436b685295f320c3c5f46cb30f 20260116185716 1016123
20-79-live-yuli-gurriel 1060d2312d7844e40b99153c4d1a45ad 20250715104505 1016209
20-80-live-aaron-civale c9d491c3a679fa8d04af485b7e82532c 20250617065143 1017163
20-80-live-andrew-heaney c95ab906679d4d28d81a420aa76d02df 20250617081823 1015516
20-80-live-andrew-miller b4a24c9a34cbb53b49c920b905f38d29 20250619194729 1008288
20-80-live-didi-gregorius 6003822a5989689befd308ce1be4ac75 20260213171632 1015029
20-80-live-joey-gallo dcf5cd105900373d89923a5bc7b34452 20250620045211 1015593
20-80-live-kevin-gausman 043485b042179e1b0547288346a47044 20250916041819 1015173
20-80-live-kevin-kiermaier 497290bed604efe673ff973099876689 20250616064007 1015316
20-80-live-kris-bryant e4a6bedbfb9b7230f8a46e0ab7e15ded 20251010180131 1015342
20-80-live-lorenzo-cain 5f0238da3ebf4fbc26baeaa644331de5 20260118172644 1014407
20-80-live-rafael-devers dc7721d3d2ac1ff14aa7442d0666d5f3 20250715195954 1015985
20-80-live-zach-davies 969d53a568dfbaf6bb929d69917b34fa 20250821011044 1015901
20-81-live-brandon-lowe b0c2187f8453302e766a91b72f65a6cf 20250708115337 1016885
20-81-live-charlie-blackmon a57b6cfb606cac574dc5be0dc524f1cf 20250916203906 1014659
20-81-live-dominic-smith c8af2c4e697bad9f8923682b361402fc 20250622092649 1015660
20-81-live-eddie-rosario 4672a4597e331b354e95d558b9a63287 20251113000411 1015365
20-81-live-eloy-jimenez 8999714b474171439f0c56236609a287 20260207014644 1016273
20-81-live-justin-turner 9cb6ec6c0dfe6ca2675192257f617b26 20251015124347 1014232
20-81-live-lourdes-gurriel-jr 996a06e8c7029874b4092109ca2fe99e 20260209231754 1016302
20-81-live-luis-severino 9f40f8ee48909bc7141107aeeb8200fd 20260311073917 1015867
20-81-live-miguel-rojas 854b67fd351bcb21641cf961fc331588 20260117061402 1015509
20-81-live-mike-yastrzemski 75d8d147d09b832bb0367ba1844fdb58 20250712104212 1017120
20-81-live-nicholas-castellanos d9004bc5310a8ce84f02ff8049792f92 20250808111544 1015282
20-81-live-trevor-may 9874e7748b87210dab60a15f1757d02f 20251119053108 1015576
20-81-live-zack-wheeler 367212e1884fa0267c1499116ca75407 20250218214045 1015201
20-82-live-alex-verdugo 28eac2b741744f6a013131ae3e77d7e7 20251018175028 1016519
# Cronenworth moves from disc relief pitcher to his season-end infield position.
20-82-live-jake-cronenworth 4c3419c75074a0734e4d1851aa66eb8b 20250620045044 1017525 hitter
20-82-live-jason-heyward 632fb5fbe4d5514c423d7622626e7ee7 20250620050338 1014154
20-82-live-josh-donaldson fcc1ab387e9247cd26c69dec1ef956f1 20250619182722 1014361
20-82-live-kyle-hendricks 1e8e96e5a2857a7645534e99f20928b7 20260123015832 1015546
20-82-live-mike-clevinger a843139328a73ad8669c791f883e9043 20250621173749 1016097
20-82-live-taylor-rogers ee1a896071cdbed43e2f31e1d8337bd2 20251211093822 1016053
20-82-live-will-smith-2 115679d0a013d1e98730c72c91dd0123 20250617080630 1014933
20-83-live-adam-duvall 8d661ad44b835f29a6494c184c21a463 20250906164140 1015534
20-83-live-chad-green 7cbb793c46d7cad3981035cf922bd3f1 20250906172444 1016090
20-83-live-gio-urshela f3f64102d3726f3a58c564c77b11117a 20250621165324 1015811
20-83-live-michael-conforto 4295ef9278970f7b412f413a1de942fc 20250621172831 1015652
20-84-live-carlos-correa c029d9d4b124cef75291bea08bd390c5 20250623145756 1015347
20-84-live-chris-martin 560003ffda27cda2328b3e17a0ed7f0f 20241205062541 1015460
20-84-live-corey-kluber 1ac82f4c978d3fd0c45fbaf5af117278 20250710110413 1014763
20-84-live-wil-myers 20693004ec845da4c1ed7f7c05c7685a 20260214221516 1015053
20-85-live-christian-yelich 3c13b54db21952663b5775d142be0ed2 20250621174616 1015239
20-85-live-javier-baez a71f97cfb540d289ad80557514d93750 20250624074319 1015338
20-85-live-lucas-giolito 12795bc7a24533b7946cf3584f0e8e1e 20250618183547 1015986
20-85-live-matt-chapman a82596c6fd3ed643b18a2a942eb6ddc9 20260210160028 1016420
20-85-live-walker-buehler 01409f7f7f2bd5ec0c1755b362e9db6e 20250621173821 1016522
20-86-live-blake-snell b3f7bb40292f61fa966cb2a8a4cd339d 20250916050451 1016061
20-86-live-devin-williams b893c8c2eaa339c705d03677f0a184a0 20250210222702 1017236
20-86-live-jt-realmuto 78afc2595242c90f511a52ced9dec893 20250916193412 1015499
20-87-live-anthony-rendon e8733aec05577f4bf1c57c03d3bba997 20250803110013 1015021
20-87-live-fernando-tatis-jr 831979cdc82239bb411794d618b7cfbb 20250708121230 1016802
20-87-live-kenta-maeda 94366a9e2643350063648f31c9e559d9 20250209045536 1016004
20-87-live-kirby-yates 5ac93bfefcaa86acb77acbefd55d659a 20250617175632 1015510
20-88-live-bryce-harper 206672b04052ae9463b2a1d3be5f5df5 20250916131226 1014580
20-88-live-chris-sale 755b062d4e111cc0e3a7d9b0a70802db 20260308050149 1014429
20-88-live-clayton-kershaw eee6248eb5d8e957d79ab187cf13168f 20251010150355 1008913
20-88-live-yu-darvish aad30043fc2c322d246f3279345448b9 20251215050224 1014019
20-89-live-josh-hader 60803ea798a0c0dfb7f36397d8d4d772 20250708120051 1016286
20-89-live-ronald-acuna-jr 162189379bf561d89b6e49eec7722032 20250709070309 1016644
20-89-live-trevor-story c6e986623dc64e92d943aa147603ad49 20250428190824 1016038
20-90-live-aaron-judge f410c50342ffdcfe68cc45b1c41a3d9a 20250621180937 1015987
20-90-live-jose-abreu 2096a1e3206c02898f4cb287fbeac1cd 20251113225451 1015324
20-90-live-justin-verlander 0dc37dbfb671e83342895a9ffc8fed89 20250909080144 1003598
20-90-live-trea-turner fe1d29cf02c128bc7f714c4fab1fe7dd 20250617170405 1015887
20-92-live-manny-machado 021ff8a9becc2eff3b3ec40a10b397e6 20250618185051 1015004
20-93-live-mookie-betts a83304491a44720e81aac47511de0d02 20260119142214 1015532
"""

if __name__ == "__main__":
    sys.exit(main())

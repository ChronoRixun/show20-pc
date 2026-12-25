"""Loopback session service for MLB The Show 20 base."""

import argparse
import asyncio
import datetime
import hashlib
import hmac
import itertools
import json
import re
from pathlib import Path
from xml.sax.saxutils import escape

from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA

from card_import import (
    cache_from_profile_dir, load_imported, load_imported_ratings, merge_live_ratings, merge_stand_ins,
)
from cards import CATALOGUE, CATALOGUE_108
from conquest import CONQUEST_ROUTES, MAP_WRITES, Conquest
from cpu import CPU_ROUTES, DIFFICULTIES, CpuGames
from dd import DD_ROUTES, PROFILE_NAME, SQUAD_WRITES, TEAM_WRITES, DDRequestError, LocalProfile, entry_reply, load_catalog
from exchanges import EXCHANGE_ROUTES, Exchanges
from moments import MOMENT_ROUTES, MOMENT_SCORE, MOMENT_WRITE_ROUTES, Moments
from progression import PROGRESSION_ROUTES, Progression, profile_xp_fields
from protocol import (
    ACCOUNT_ID, AUTH_CODE, CHUNK_HEADER, CIPHER_ID, FRAME_HEADER, HASH_ID, IDS, KEY_BITS,
    KEY_SIZE, MAX_CHUNK, NAMES, NODE, PROFILE, ChunkCodec, FrameBuffer, Reader, WireError,
    frame, parse_request, parse_session_key, public_offer, service_answer, string, ticket,
)
from rosters import prepare_rosters
from shop import SHOP_ROUTES, PackShop
from showdown_entry import SHOWDOWN_ROUTES, SHOWDOWN_WRITES, Showdown
import progress_file


DEFAULT_KEYS = Path(__file__).resolve().parent / "keys"
DEFAULT_PORT = 10200
DEFAULT_STUBS = 1000
DEFAULT_TICKETS = 0
ROSTER_CACHE = DEFAULT_KEYS.parent / "content"
PROFILE_DIR = DEFAULT_KEYS.parent / "profiles"
REQUEST_NAME = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,3}\Z")
CONTENT_TYPE = re.compile(r"[A-Z][A-Z0-9_]{0,39}\Z")
PROFILE_ROUTES = DD_ROUTES | CPU_ROUTES | SHOP_ROUTES | PROGRESSION_ROUTES | MOMENT_ROUTES
OPTIONAL_MODES = {"conquest", "exchanges", "showdown"}
CONTENT_MODES = {"april-content", "may-content", "topps-content"}
DEFAULT_MODES = frozenset(OPTIONAL_MODES | CONTENT_MODES)
VERSIONS = ("1.00", "1.08")


def version_paths(version, name):
    if version == "1.08":
        return PROFILE_DIR / version / f"{name}.json", CATALOGUE_108, ROSTER_CACHE / version
    return PROFILE_DIR / f"{name}.json", CATALOGUE, ROSTER_CACHE


def pem(key):
    return key.public_key().export_key() + b"\n"


def generate_keys(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name in ("trust", "session"):
        private_path = directory / f"{name}-private.pem"
        public_path = directory / f"{name}-public.pem"
        if not private_path.exists():
            private = RSA.generate(2048).export_key(pkcs=8) + b"\n"
            with private_path.open("xb") as out:
                out.write(private)
        key = RSA.import_key(private_path.read_bytes())
        public = pem(key)
        if not key.has_private() or key.size_in_bits() != 2048 or len(public) != 451:
            raise ValueError(f"invalid local {name} key")
        if not public_path.exists():
            with public_path.open("xb") as out:
                out.write(public)
        if public_path.read_bytes() != public:
            raise ValueError(f"local {name} public key does not match")


class KeyExchange:
    def __init__(self, directory, openssl=None):
        # The openssl argument is retained for older callers.
        trust = RSA.import_key((directory / "trust-private.pem").read_bytes())
        trust_public = RSA.import_key((directory / "trust-public.pem").read_bytes())
        self.session = RSA.import_key((directory / "session-private.pem").read_bytes())
        proposed_key = (directory / "session-public.pem").read_bytes()
        if (not self.session.has_private() or pem(self.session) != proposed_key
                or self.session.size_in_bits() != 2048):
            raise ValueError("invalid local session key files")
        digest = hashlib.sha3_512(b"MLBSECURITY" + proposed_key).digest()
        size = trust_public.size_in_bytes()
        if not trust.has_private() or trust.public_key() != trust_public or size < len(digest) + 11:
            raise ValueError("invalid local trust key files")
        # The wire protocol signs the raw digest with PKCS#1 v1.5 block type 1.
        # Raw RSA on the padded block (deterministic, so identical to openssl pkeyutl -sign).
        expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
        signature = pow(int.from_bytes(expected, "big"), trust.d, trust.n).to_bytes(size, "big")
        recovered = pow(int.from_bytes(signature, "big"), trust_public.e, trust_public.n)
        if recovered.to_bytes(size, "big") != expected:
            raise ValueError("local key signature failed verification")
        self.offer = public_offer(signature, proposed_key)

    def decode_client(self, ciphertext):
        if len(ciphertext) != self.session.size_in_bytes():
            raise WireError("unexpected RSA ciphertext size")
        inner_size = 4 + 1 + KEY_SIZE + 4
        sentinel = bytes(inner_size)
        plain = PKCS1_v1_5.new(self.session).decrypt(
            ciphertext, sentinel, expected_pt_len=inner_size
        )
        if hmac.compare_digest(plain, sentinel):
            raise WireError("session key unwrap failed")
        return parse_session_key(plain)


def envelope(inner='<response/>', status=0, message="OK"):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<result>'
            f'<status><id>{status}</id><message>{escape(message)}</message></status>'
            + inner + '</result>\n')


STARTUP_RESPONSES = {
    # 0x13b8420 parses the XML directly, then reads response/player@settingsJson.
    "player.get_player_settings": '<response><player settingsJson="{}"/></response>',
    # 0x13dc050 looks for Friends and iterates FriendEntry children.
    "player.get_friend_list": "<response><Friends/></response>",
    # 0x837110 uses its local cache when players has no player rows.
    "player.batch_lookup": "<response><players/></response>",
    # 0x807220 builds the challenge list from matching players/player rows.
    "player.hotbar_lookup_for_challenge": "<response><players/></response>",
    # dd_Events reads the over and rewards children before testing has_event.
    "arena_events.view": '<response><events has_event="0"><over over="0"/><rewards/></events></response>',
    # 0x838f70 stores the response as DYNAMIC_PANELS. An empty tree gives no panels.
    # The main menu's Home panels (main-menu-panels-re.md, main-menu-destinations-re.md): a featured picture and
    # a list of right-hand rows; pressing one goes to its destination_index. All images are on the 1.00 disc.
    # - Featured, Road to the Show: 19 switches to Play with Road to the Show focused.
    # - Right row 1, no picture: 0 is the ordinary Diamond Dynasty entry. It must stay first, so the player's
    #   usual Down, Right, Cross still opens Diamond Dynasty (0 is also what an empty reply leaves in place).
    # - Right row 2, Conquest: 3 opens Diamond Dynasty and then the Conquest chooser. The list's first row sits
    #   above the visible area, so only the second row's strip shows.
    "dynamic_tiles.view": ('<response><gmm><Featured_Tile full_screen_texture="ANN_RTTS" destination_index="19"/>'
                           '<Tiles destination_index="0"/>'
                           '<Tiles half_screen_texture="ANN_CONQUEST_INTRO" quarter_screen_texture="ANN_CONQUEST_INTRO_SM"'
                           ' destination_index="3"/></gmm></response>'),
    # 0x7db480 and 0x7db580 iterate the games and images containers.
    "live_games.tickers": "<response><games/></response>",
    # 0x806e30 completes its refresh even when games has no game rows.
    "live_games.hotbar": "<response><games/></response>",
    "announcement.list_main_menu_images": "<response><images/></response>",
    # 0x8366c0 keeps the response as HIGH_PRIORITY_NEWS and accepts no telemetry.
    "high_priority_news_updates.view": "<response/>",
    # Community Rank reads COMSTATS.stat_names.stat and COMSTATS.players.player.stat.
    "leaderboard.get_mlb_player_stats": "<response><stat_names/><players/></response>",
    # 0x8387c0 leaves the existing definitions in place when info is absent.
    "inventory.client": "<response/>",
    # 0xb8b170 applies the quantities from the items child.
    "inventory.view": "<response><items/></response>",
    # 0xa29120 clears pending rewards and reads the items child.
    "inventory.check_for_rewards": "<response><items/></response>",
    # 0x9a8fb0 only queues a card when winning_index addresses an item.
    "inventory.check_pending_items": ('<response><items/>'
                                      '<final_result winning_index="0" last_index="0" has_more="false"/></response>'),
    # 0x14894c0 skips the download path when the content_update child is absent.
    "content_update.latest": "<response/>",
    "content_update.latest_retirement": "<response/>",
    "policy.view": '<response><policy id="1" is_accepted="true"/></response>',
    # ol_UniversalProfile (main menu profile card) asks for career stats; with no answer the
    # screen waits. INFERRED: an empty reply leaves its stat rows blank, as for other local empties.
    "arena_team.universal_profile_stats": "<response/>",
    # Leaving User Settings (UserSettingsMain) sends this; handler 0x8382e0 reads no reply fields
    # (20-base-fields.tsv lists none) and Show 23 answers the same route with the empty reply.
    # Unanswered, the client shows a server error. The settings stay in the client's own save.
    "player_profile.update": "<response/>",
}


def reply_xml(name, *, starting_stubs=DEFAULT_STUBS, starting_tickets=DEFAULT_TICKETS, roster=None, xp=None):
    if name == "mlb_login.post_update":
        now = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
        return envelope(
            f'<response login_time_epoch="{now}" is_eula_accepted="true">'
            f'<player_profile player_id="{ACCOUNT_ID}" player_name="{PROFILE}"'
            ' elo="0" bonus_xp_modes=""/></response>'
        )
    if name in ("universal_profile.update", "universal_profile.view"):
        progress = ""
        if xp is not None:
            progress = "".join(f' {key}="{value}"' for key, value in profile_xp_fields(xp).items())
        return envelope(
            f'<response><universal_profile profile_version="12" player_id="{ACCOUNT_ID}" username="{PROFILE}"'
            f'{progress}/></response>'
        )
    if name in ("universal_profile.update_currency", "universal_profile.view_currency"):
        return envelope(
            f'<response><wallet currency="{starting_stubs}" faction_tickets="{starting_tickets}"'
            f' client_currency_wallet_purchased="0" client_currency_wallet_earned="{starting_stubs}"'
            f' client_faction_tickets="{starting_tickets}" stub_cap_reached="0"/></response>'
        )
    inner = roster if name == "content_update.latest" and roster is not None else STARTUP_RESPONSES.get(name)
    return envelope(inner) if inner is not None else None


def content_type(params):
    try:
        obj = json.loads(params or "{}")
    except ValueError:
        return "<invalid>"
    kind = obj.get("content_update_type") if isinstance(obj, dict) else None
    return kind if isinstance(kind, str) and CONTENT_TYPE.fullmatch(kind) else "<unspecified>"


def parse_enabled(text):
    """Parse a comma-separated list of local modes."""
    modes = frozenset(part.strip() for part in text.split(",") if part.strip())
    if modes == {"all"}:
        return DEFAULT_MODES
    if modes == {"none"}:
        return frozenset()
    unknown = modes - DEFAULT_MODES
    if unknown:
        raise argparse.ArgumentTypeError(f"Unknown optional mode: {', '.join(sorted(unknown))}")
    return modes


class LocalSession:
    def __init__(self, exchange, port, ping=10, log=print, *,
                 starting_stubs=DEFAULT_STUBS, starting_tickets=DEFAULT_TICKETS, rosters=None, profile=None,
                 uniform="boston", innings=None, cpu_difficulty=None, enabled=(), disabled=(), art_108=False,
                 version="1.00", ticket_file=None):
        self.exchange = exchange
        self.port = port
        self.ping = ping
        self.log = log
        self.starting_stubs = starting_stubs
        self.starting_tickets = starting_tickets
        self.rosters = {} if rosters is None else rosters
        self.profile = profile
        enabled = frozenset(enabled)
        # May selects April implicitly. Explicit disables take precedence.
        if "may-content" in enabled:
            enabled |= {"april-content"}
        enabled -= frozenset(disabled)
        self.enabled = enabled
        self.art_108 = art_108 or version == "1.08"
        self.shop = PackShop(profile, log, art_108=self.art_108) if profile is not None else None
        self.progression = (Progression(profile, self.shop, log, art_108=self.art_108, version=version,
                                        april="april-content" in enabled, may="may-content" in enabled)
                            if profile is not None else None)
        self.cpu = (CpuGames(profile, log, self.progression, uniform=uniform, innings=innings,
                             difficulty=cpu_difficulty, version=version) if profile is not None else None)
        self.moments = (Moments(profile, self.cpu, self.progression, log, art_108=self.art_108,
                                topps="topps-content" in enabled) if profile is not None else None)
        self.conquest = (Conquest(profile, self.cpu, self.shop, log, art_108=self.art_108)
                         if profile is not None and "conquest" in enabled else None)
        self.exchanges = Exchanges(profile, self.shop, log) if profile is not None and "exchanges" in enabled else None
        self.showdown = (Showdown(profile, self.cpu, self.progression, log, art_108=self.art_108)
                         if profile is not None and "showdown" in enabled else None)
        self.counter = itertools.count(1)
        self.valid_ticket = None
        self.expiry = None
        # The sign-in ticket is made from its expiry time. Keeping that time in a file lets a restarted server
        # accept the ticket the game already holds, so the game reconnects instead of showing a network error.
        self.ticket_file = ticket_file
        self.load_ticket()

    def load_ticket(self):
        if self.ticket_file is None:
            return
        try:
            expiry = datetime.datetime.fromisoformat(json.loads(self.ticket_file.read_text(encoding="ascii"))["expiry"])
        except (OSError, ValueError, KeyError, TypeError):
            return  # none yet, or unreadable: the next sign-in makes a new one
        left = expiry - datetime.datetime.now(datetime.timezone.utc) if expiry.tzinfo is not None else None
        if left is None or left <= datetime.timedelta(0) or left > datetime.timedelta(hours=25):
            return  # no zone, expired, or further ahead than any ticket this server makes
        self.expiry = expiry
        self.valid_ticket = ticket(expiry.strftime("%Y-%m-%dT%H:%M:%S.00Z"))

    def save_ticket(self):
        if self.ticket_file is None:
            return
        part = self.ticket_file.with_name(self.ticket_file.name + ".part")
        try:
            part.write_text(json.dumps({"expiry": self.expiry.isoformat()}), encoding="ascii")
            part.replace(self.ticket_file)
        except OSError as error:
            # Only reconnecting after a restart is lost; this sign-in works as before.
            self.log(f"[show20] sign-in ticket not kept: {type(error).__name__}")
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass

    def issue_ticket(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        if self.expiry is None or now + datetime.timedelta(minutes=1) > self.expiry:
            self.expiry = (now + datetime.timedelta(hours=24)).replace(microsecond=0)
            self.valid_ticket = ticket(self.expiry.strftime("%Y-%m-%dT%H:%M:%S.00Z"))
            self.save_ticket()
        return self.valid_ticket

    def matches_ticket(self, body):
        return (self.valid_ticket is not None
                and datetime.datetime.now(datetime.timezone.utc) < self.expiry
                and hmac.compare_digest(body, self.valid_ticket))

    def service_reply(self, name, params, blobs, roster, *, new_score_request=False):
        if self.profile is not None:
            if (name in PROFILE_ROUTES or (self.conquest is not None and name in CONQUEST_ROUTES)
                    or (self.showdown is not None and name in SHOWDOWN_ROUTES)):
                try:
                    query = json.loads(params) if params else {}
                except (ValueError, RecursionError):
                    query = None
                if not isinstance(query, dict):
                    if name in TEAM_WRITES or name in SQUAD_WRITES:
                        raise DDRequestError("Invalid team or squad settings.")
                    query = {}
                if self.showdown is not None and name in SHOWDOWN_ROUTES:
                    inner = self.showdown.reply(name, query)
                    if inner is not None:
                        return envelope(inner)
                if self.conquest is not None and name in CONQUEST_ROUTES:
                    inner = self.conquest.reply(name, query, blobs)
                    if inner is not None:
                        return envelope(inner)
                if self.exchanges is not None and name in EXCHANGE_ROUTES:
                    inner = self.exchanges.reply(name, query)
                    if inner is not None:
                        return envelope(inner)
                if name in SHOP_ROUTES:
                    inner = self.shop.reply(name, query)
                elif name in CPU_ROUTES:
                    inner = self.cpu.reply(name, query, blobs)
                elif name in MOMENT_ROUTES:
                    inner = self.moments.reply(name, query, new_score_request=new_score_request)
                elif name in PROGRESSION_ROUTES:
                    inner = self.progression.reply(name, query, self.moments)
                elif name in PROFILE_ROUTES:
                    inner = entry_reply(self.profile, name, query, blobs, self.art_108)
                if name in PROFILE_ROUTES:
                    return envelope(inner) if inner is not None else None
            stubs = self.profile.wallet["stubs"]
            tickets = self.profile.wallet["tickets"]
            xp = self.profile.data.get("cpu", {}).get("xp", 0)
        else:
            stubs, tickets = self.starting_stubs, self.starting_tickets
            xp = None
        return reply_xml(name, starting_stubs=stubs, starting_tickets=tickets, roster=roster, xp=xp)

    async def handle(self, reader, writer):
        cid = next(self.counter)
        mode_replays = {}

        def log(message):
            self.log(f"[show20 c{cid}] {message}")

        async def send(data, name):
            for part in codec.encode_frames(data):
                writer.write(part)
            await writer.drain()
            log(f"tx {name} frame_len={len(data)}")

        async def keepalive():
            while True:
                await asyncio.sleep(self.ping)
                await send(frame("olServerPing", b"\0"), "olServerPing")

        ping_task = None
        registered = False
        try:
            log("connected TCP")
            writer.write(self.exchange.offer)
            await writer.drain()
            log(f"tx raw olServerPublicKey hash={HASH_ID} cipher={CIPHER_ID} key_bits={KEY_BITS}")
            header = await asyncio.wait_for(reader.readexactly(FRAME_HEADER.size), 10)
            size, kind = FRAME_HEADER.unpack(header)
            if kind != IDS["olClientSessionKey"] or size != 8 + self.exchange.session.size_in_bytes():
                raise WireError(f"unexpected raw reply type={kind:#010x} frame_len={size}")
            body = await asyncio.wait_for(reader.readexactly(size - FRAME_HEADER.size), 10)
            codec = ChunkCodec(self.exchange.decode_client(body))
            log(f"rx raw olClientSessionKey type={kind:#010x} frame_len={size} unwrap=ok")
            frames = FrameBuffer()
            chunk_count = 0
            while True:
                header = await reader.readexactly(CHUNK_HEADER.size)
                magic, flags, size = CHUNK_HEADER.unpack(header)
                if magic != 0xA5 or not 0 < size <= MAX_CHUNK:
                    raise WireError(f"invalid chunk header magic={magic:#04x} length={size}")
                payload = codec.decode(flags, await reader.readexactly(size))
                chunk_count += 1
                if chunk_count <= 8:
                    log(f"rx chunk flags={flags:#04x} wire_len={size} integrity=ok")
                for kind, body in frames.feed(payload):
                    name = NAMES.get(kind, f"unknown_{kind:08x}")
                    if name == "olAuthLoginPS4":
                        r = Reader(body)
                        code = r.string()
                        r.finish()
                        known = hmac.compare_digest(code.encode(), AUTH_CODE.encode())
                        log(f"rx {name} type={kind:#010x} code_len={len(code.encode())} fixture_match={int(known)}")
                        if known:
                            active_ticket = self.issue_ticket()
                        else:
                            active_ticket = ticket("1970-01-01T00:00:00.00Z")
                        await send(frame("olAuthLoginResult", bytes([known]) + active_ticket),
                                   f"olAuthLoginResult success={int(known)}")
                    elif name == "olQueryService":
                        matches = self.matches_ticket(body)
                        log(f"rx {name} type={kind:#010x} body_len={len(body)} ticket_match={int(matches)}")
                        if matches:
                            await send(service_answer(self.port), f"olServiceAnswer endpoint=127.0.0.1:{self.port}")
                        else:
                            log("UNANSWERED olQueryService ticket_match=0")
                    elif name == "olServiceRegisterClient":
                        node_match = body[-len(NODE):] == NODE
                        ticket_match = self.matches_ticket(body[:-len(NODE)])
                        registered = node_match and ticket_match
                        log(f"rx {name} type={kind:#010x} node_match={int(node_match)} ticket_match={int(ticket_match)}")
                        if registered and self.ping and ping_task is None:
                            ping_task = asyncio.create_task(keepalive())
                    elif name == "olServiceRequest":
                        try:
                            request_id, path, params, blobs = parse_request(body)
                        except WireError as error:
                            try:
                                r = Reader(body)
                                request_id, path = r.u32(), r.string()
                            except WireError:
                                log(f"UNANSWERED <invalid> body_error={error}")
                            else:
                                shown = path if REQUEST_NAME.fullmatch(path) else "<invalid>"
                                log(f"UNANSWERED {shown} id={request_id} body_error={error}")
                            continue
                        shown = path if REQUEST_NAME.fullmatch(path) else "<invalid>"
                        log(f"rx {name} id={request_id} name={shown} registered={int(registered)}")
                        roster = None
                        if path == "content_update.latest":
                            kind_name = content_type(params)
                            roster = self.rosters.get(kind_name)
                            source = "disc" if roster is not None else "empty"
                            log(f"content_update id={request_id} kind={kind_name} source={source}")
                        try:
                            if self.showdown is not None and path in SHOWDOWN_WRITES and (path != "raids.start_node"
                                    or params and params != "{}"):
                                mode = "showdown"
                            elif path in MOMENT_WRITE_ROUTES:
                                mode = "moment"
                            elif self.conquest is not None and path in MAP_WRITES:
                                mode = "conquest"
                            else:
                                mode = None
                            cached = mode_replays.get(request_id) if registered and mode else None
                            if cached is not None:
                                previous, reply = cached
                                if previous != body:
                                    label = {"moment": "Moments", "conquest": "Conquest", "showdown": "Showdown"}[mode]
                                    raise DDRequestError(f"That {label} request ID was already used.")
                                log(f"{mode}_transport_replay id={request_id} name={path}")
                            elif registered:
                                # Distinct score IDs may carry identical totals for different attempts.
                                reply = self.service_reply(path, params, blobs, roster,
                                                           new_score_request=path == MOMENT_SCORE)
                                if mode and reply is not None:
                                    mode_replays[request_id] = (body, reply)
                            else:
                                reply = None
                        except DDRequestError as error:
                            log(f"DECLINED {shown} id={request_id} {error}")
                            reply = envelope(status=1, message=str(error))
                        except ValueError as error:
                            log(f"DECLINED {shown} id={request_id} ValueError: {str(error)[:512]!r} "
                                f"params={params[:1024]!r}")
                            reply = envelope(status=1, message="Local profile update failed.")
                        except OSError as error:
                            log(f"DECLINED {shown} id={request_id} {type(error).__name__}")
                            reply = envelope(status=1, message="Local profile update failed.")
                        if reply is None:
                            log(f"UNANSWERED {shown} id={request_id}")
                            continue
                        response = request_id.to_bytes(4, "little") + string(path) + string(reply)
                        await send(frame("olServiceResponse", response), f"olServiceResponse id={request_id} name={path}")
                    else:
                        log(f"rx {name} type={kind:#010x} body_len={len(body)}")
        except asyncio.IncompleteReadError:
            log("closed")
        except (ValueError, OSError, TimeoutError) as error:
            log(f"closed error={error}")
        finally:
            if ping_task is not None:
                ping_task.cancel()
                await asyncio.gather(ping_task, return_exceptions=True)
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass


async def serve(exchange, port, ping, *, rosters, profile, uniform="boston", innings=None, cpu_difficulty=None,
                enabled=(), disabled=(), art_108=False, version="1.00", ticket_file=None):
    session = LocalSession(exchange, port, ping, lambda line: print(line, flush=True),
                           rosters=rosters, profile=profile, uniform=uniform, innings=innings,
                           cpu_difficulty=cpu_difficulty, enabled=enabled, disabled=disabled,
                           art_108=art_108, version=version, ticket_file=ticket_file)
    server = await asyncio.start_server(session.handle, "127.0.0.1", port)
    async with server:
        if version == "1.08":
            print("[show20] version=1.08", flush=True)
        if session.art_108:
            print("[show20] art=01.08", flush=True)
        print(f"[show20] modes={','.join(sorted(session.enabled)) or 'none'}", flush=True)
        print(f"[show20] listening on 127.0.0.1:{port}", flush=True)
        retry = asyncio.create_task(retry_waiting_saves(profile))
        try:
            await server.serve_forever()
        finally:
            retry.cancel()


async def retry_waiting_saves(profile, every=5):
    """A change that could not go into the progress file yet is tried again every few seconds. If the retry gave
    way to a file put back from outside, the profile follows that file before the next request saves."""
    while True:
        await asyncio.sleep(every)
        progress_file.flush_all()
        if profile is not None:
            profile.sync()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keys", type=Path, default=DEFAULT_KEYS)
    parser.add_argument("--generate-keys", action="store_true")
    parser.add_argument("--openssl", help="Accepted for compatibility")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--ping", type=float, default=10)
    parser.add_argument("--starting-stubs", type=int, default=DEFAULT_STUBS)
    parser.add_argument("--starting-tickets", type=int, default=DEFAULT_TICKETS)
    parser.add_argument("--profile", default="player", help="Local state filename without its extension")
    parser.add_argument("--collection", choices=("all", "fresh"), default="all")
    parser.add_argument("--version", choices=VERSIONS, default="1.00", help="Match the executable version")
    parser.add_argument("--enable", type=parse_enabled, default=DEFAULT_MODES, metavar="MODE[,MODE...]",
                        help="Local modes to serve. 'all' and the default enable "
                             f"{', '.join(sorted(DEFAULT_MODES))}. 'none' turns them all off. "
                             "'may-content' also selects 'april-content'.")
    parser.add_argument("--disable", type=parse_enabled, default=frozenset(), metavar="MODE[,MODE...]",
                        help="Switch the named local modes off after --enable, or use 'all' to switch all six off.")
    parser.add_argument("--art-108", action="store_true", help="Use art supplied by the Show 20 01.08 texture overlay")
    parser.add_argument("--uniform", choices=("boston", "custom"), default="boston",
                        help="Field uniform for the local Diamond Dynasty team")
    parser.add_argument("--innings", metavar="N", type=int, choices=range(1, 10),
                        help="Use an N-inning Play vs CPU test preset (1 to 9, omitted uses native defaults)")
    parser.add_argument("--cpu-difficulty", choices=DIFFICULTIES,
                        help="Set a Play vs CPU difficulty preset for program goals")
    parser.add_argument("--card-catalog", type=Path, help="Override the selected version's card catalogue")
    parser.add_argument("--roster-source", type=Path, help="FRONTEND/STATS directory for the selected version")
    parser.add_argument("--import-cache", type=Path,
                        help="Imported cards and Live ratings; the launcher layout finds data/import-cache itself")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 0 <= args.ping <= 60:
        parser.error("port must be 1–65535 and ping must be 0–60 seconds")
    if not all(0 <= amount <= 2**24 for amount in (args.starting_stubs, args.starting_tickets)):
        parser.error("starting balances must be from 0 to 16777216")
    if not PROFILE_NAME.fullmatch(args.profile):
        parser.error("profile names must be 1–40 letters, digits, underscores, or hyphens")
    try:
        if args.generate_keys:
            generate_keys(args.keys)
            print(f"[show20] local keys ready at {args.keys.resolve()}")
        else:
            profile_path, default_catalog, cache = version_paths(args.version, args.profile.lower())
            catalog_path = args.card_catalog or default_catalog
            if not catalog_path.is_file() and not args.card_catalog:
                if args.version == "1.08":
                    raise ValueError("build catalogue-108.json with cards.py --update, or supply --card-catalog")
                catalog_path = None
            catalog = load_catalog(catalog_path)
            imported = {}
            import_cache = args.import_cache or cache_from_profile_dir(PROFILE_DIR)
            found = load_imported(import_cache)
            if found is not None:
                day, records = found
                imported = merge_stand_ins(catalog, records)
                print(f"[show20] imported special cards={len(imported)} records={len(records)} date={day} "
                      "(INFERRED stand-ins)", flush=True)
            ratings = load_imported_ratings(import_cache)
            if ratings is not None:
                day, records = ratings
                updated = merge_live_ratings(catalog, records)
                print(f"[show20] updated Live cards={updated} records={len(records)} date={day}", flush=True)
            # One server per progress file; messages about the file (recoveries, waiting changes) go to the log.
            progress_file.log_to(lambda line: print(f"[show20] {line}", flush=True))
            progress_file.hold(profile_path)
            profile = LocalProfile(profile_path,
                                   starting_stubs=args.starting_stubs, starting_tickets=args.starting_tickets,
                                   collection=args.collection, catalog=catalog, imported=imported)
            squad_size = sum(map(len, profile.data.get("squad", {}).values()))
            print(f"[show20] profile={args.profile.lower()} collection={args.collection} "
                  f"catalog={len(profile.catalog)} owned={len(profile.data['inventory'])} squad={squad_size}", flush=True)
            rosters = {}
            if args.roster_source:
                rosters = prepare_rosters(args.roster_source, cache, version=args.version)
                print(f"[show20] {len(rosters)} roster bundles ready in {cache}", flush=True)
            try:
                asyncio.run(serve(KeyExchange(args.keys), args.port, args.ping,
                                  rosters=rosters, profile=profile, uniform=args.uniform, innings=args.innings,
                                  cpu_difficulty=args.cpu_difficulty, enabled=args.enable, disabled=args.disable,
                                  art_108=args.art_108, version=args.version,
                                  ticket_file=args.keys / "session-ticket.json"))
            finally:
                # A change still waiting gets a last try; it is on the disk either way.
                progress_file.flush_all(wait=3, last=True)
                progress_file.let_go()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, progress_file.StateUnreadable) as error:
        parser.exit(1, f"[show20] startup failed: {error}\n")


if __name__ == "__main__":
    main()

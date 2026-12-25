import asyncio
import hashlib
import io
import json
import struct
import unittest
import uuid
import xml.etree.ElementTree as ET
import zipfile

from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA

from dd import LocalProfile
from protocol import (
    ACCOUNT_ID, AUTH_CODE, CHUNK_HEADER, FRAME_HEADER, IDS, NAMES, NODE, PROFILE, ChunkCodec,
    FrameBuffer, Reader, WireError, frame, lz4_decode, parse_request, parse_session_key,
    public_offer, service_answer, string, ticket,
)
from rosters import SOURCES, roster_bundle
import tempfile
from pathlib import Path
from unittest.mock import patch

from server import DEFAULT_KEYS, KeyExchange, LocalSession, content_type, generate_keys, reply_xml
from test_cpu import catalogue
from test_moments import score_payload
from test_profile_save import remove_profile_copies


def test_keys():
    # A checkout has no keys (they are generated per install): use temporary ones then.
    if (DEFAULT_KEYS / "trust-public.pem").exists():
        return DEFAULT_KEYS
    directory = Path(tempfile.mkdtemp(prefix="show20-keys-"))
    generate_keys(directory)
    return directory


class CodecTests(unittest.TestCase):
    def test_string_prefix_and_empty(self):
        self.assertEqual(string(""), bytes(4))
        self.assertEqual(string("a" * 128)[:6], bytes.fromhex("800000008001"))
        self.assertEqual(Reader(string("Player")).string(), "Player")
        with self.assertRaises(WireError):
            Reader(bytes.fromhex("0200000001") + b"ab").string()

    def test_raw_offer_and_session_key_layouts(self):
        signature, offered_key = b"sig", b"key data"
        packet = public_offer(signature, offered_key)
        expected = struct.pack("<IIIII", 3, 8, 1, 1, 128) + b"\x03sig\x08key data"
        self.assertEqual(packet, frame("olServerPublicKey", expected))
        key = bytes(range(16))
        self.assertEqual(parse_session_key(b"\x10\x00\x00\x00\x10" + key + bytes(4)), key)
        with self.assertRaises(WireError):
            parse_session_key(b"\x10\x00\x00\x00\x0f" + key + bytes(4))

    def test_inclusive_frame_lengths_and_reassembly(self):
        first = frame("olAuthLoginPS4", string("test"))
        self.assertEqual(first[:8], struct.pack("<II", 17, 0x139827CE))
        buffer = FrameBuffer()
        self.assertEqual(buffer.feed(first[:7]), [])
        second = frame("olClientPong", b"\0")
        self.assertEqual(buffer.feed(first[7:] + second),
                         [(IDS["olAuthLoginPS4"], string("test")), (IDS["olClientPong"], b"\0")])
        with self.assertRaises(WireError):
            buffer.feed(struct.pack("<II", 7, 0))

    def test_aes_chunks_keep_directional_state(self):
        tx, rx = ChunkCodec(bytes(range(16))), ChunkCodec(bytes(range(16)))
        original = b"hello world"
        first = tx.encode(original)
        self.assertEqual(first[:6], bytes.fromhex("a52810000000"))
        self.assertEqual(first[6:].hex(), "159d6b23fe82bbbfa34648e94272fc70")
        second = tx.encode(original)
        self.assertNotEqual(second, first)
        self.assertEqual(rx.decode(first[1], first[6:]), original)
        self.assertEqual(rx.decode(second[1], second[6:]), original)
        self.assertEqual(rx.encode(original), first)

    def test_bad_chunk_and_compression(self):
        data = b"\x50hello"
        tx, rx = ChunkCodec(bytes(16)), ChunkCodec(bytes(16))
        wire = tx.encode(data, compressed=True)
        self.assertEqual(wire[1], 0x38)
        self.assertEqual(rx.decode(wire[1], wire[6:]), b"hello")
        with self.assertRaises(WireError):
            ChunkCodec(bytes(16)).decode(0x28, b"\x01" * 16)
        with self.assertRaises(WireError):
            rx.decode(0x08, wire[6:])
        with self.assertRaises(WireError):
            lz4_decode(bytes.fromhex("000000"))

    def test_chunk_bound_and_fragmentation(self):
        data = frame("olServiceResponse", b"a" * 65536)
        tx, rx = ChunkCodec(bytes(range(16))), ChunkCodec(bytes(range(16)))
        buffer = FrameBuffer()
        decoded = []
        chunks = list(tx.encode_frames(data))
        self.assertEqual(len(chunks), 3)
        for chunk in chunks:
            self.assertLessEqual(len(chunk) - 6, 0x8000)
            self.assertEqual(len(chunk) - 6, struct.unpack_from("<I", chunk, 2)[0])
            decoded.extend(buffer.feed(rx.decode(chunk[1], chunk[6:])))
        self.assertEqual(decoded, [(IDS["olServiceResponse"], b"a" * 65536)])

    def test_legacy_ticket_and_service_answer(self):
        r = Reader(ticket("2026-11-26T14:00:00.00Z"))
        self.assertNotEqual(r.u64(), 0)
        strings = [r.string() for _ in range(6)]
        self.assertEqual(strings[2], "2026-11-26T14:00:00.00Z")
        self.assertEqual(len(r.take(1 + 16)), 17)
        self.assertEqual([r.string() for _ in range(2)], ["Player", "Player"])
        self.assertEqual(len(r.take(3 * 4 + 64)), 76)
        r.finish()
        answer = service_answer(10000)
        self.assertEqual(answer, struct.pack("<IIBHI", 35, 0x58BF8579, 1, 10000, 0x7f000001)
                         + NODE + struct.pack("<I", 1))

    def test_parse_request_attachments(self):
        body = (struct.pack("<I", 42) + string("mlb_login.post_update") + string("{}")
                + struct.pack("<I", 1) + string("sample") + struct.pack("<II", 1, 3) + b"abc")
        self.assertEqual(parse_request(body), (42, "mlb_login.post_update", "{}", {"sample": b"abc"}))
        with self.assertRaises(WireError):
            parse_request(body[:-1])

    def test_read_only_policy_reply(self):
        self.assertIn('<policy id="1" is_accepted="true"/>', reply_xml("policy.view"))
        self.assertIsNone(reply_xml("policy.accept"))


class StartupReplyTests(unittest.TestCase):
    def response(self, name):
        xml = reply_xml(name)
        self.assertIsNotNone(xml, name)
        root = ET.fromstring(xml)
        self.assertEqual(root.findtext("status/id"), "0")
        self.assertEqual(root.findtext("status/message"), "OK")
        response = root.find("response")
        self.assertIsNotNone(response, name)
        return response

    def test_player_settings_supplies_empty_json_attribute(self):
        player = self.response("player.get_player_settings").find("player")
        self.assertIsNotNone(player)
        self.assertEqual(json.loads(player.attrib["settingsJson"]), {})

    def test_friend_list_uses_case_sensitive_empty_container(self):
        friends = self.response("player.get_friend_list").find("Friends")
        self.assertIsNotNone(friends)
        self.assertEqual(list(friends), [])

    def test_content_update_uses_an_empty_response(self):
        self.assertEqual(list(self.response("content_update.latest")), [])

    def test_main_menu_panels_keep_the_diamond_dynasty_route(self):
        # The Home panels read gmm/Featured_Tile[0] and gmm/Tiles (main-menu-panels-re.md). The first right-hand
        # row must be destination 0, the ordinary Diamond Dynasty entry, so Down, Right, Cross is unchanged
        # (main-menu-destinations-re.md). Every picture is a 1.00 disc image.
        gmm = self.response("dynamic_tiles.view").find("gmm")
        self.assertIsNotNone(gmm)
        featured, tiles = gmm.findall("Featured_Tile"), gmm.findall("Tiles")
        self.assertEqual(len(featured), 1)
        self.assertGreaterEqual(len(tiles), 1)
        self.assertEqual(tiles[0].get("destination_index"), "0")
        self.assertEqual([t.get("destination_index") for t in tiles[1:]], ["3"])
        self.assertEqual(featured[0].get("destination_index"), "19")
        for row in (*featured, *tiles):
            for key in ("full_screen_texture", "half_screen_texture", "quarter_screen_texture"):
                if key in row.attrib:
                    self.assertTrue(row.get(key).startswith("ANN_"))

    def test_universal_profile_has_local_identity_and_version(self):
        profile = self.response("universal_profile.update").find("universal_profile")
        self.assertIsNotNone(profile)
        self.assertEqual(profile.attrib, {
            "profile_version": "12", "player_id": str(ACCOUNT_ID), "username": PROFILE,
        })

    def test_post_update_sends_show20_profile_and_login_time(self):
        response = self.response("mlb_login.post_update")
        self.assertEqual(response.attrib["is_eula_accepted"], "true")
        self.assertGreater(int(response.attrib["login_time_epoch"]), 0)
        self.assertEqual(response.attrib.keys(), {"is_eula_accepted", "login_time_epoch"})
        profile = response.find("player_profile")
        self.assertIsNotNone(profile)
        self.assertEqual(profile.attrib["player_id"], str(ACCOUNT_ID))
        self.assertEqual(profile.attrib["player_name"], PROFILE)

    def test_subscription_and_presence_names(self):
        self.assertEqual(NAMES.get(0xA63977A4), "olChatRegisterClient")
        self.assertEqual(NAMES.get(0xCB941D67), "olPushNotificationRegisterClient")
        self.assertEqual(NAMES.get(0x01F608D9), "olServiceUpdatePresence")

    def test_default_wallet_contains_show20_attributes(self):
        wallet = self.response("universal_profile.update_currency").find("wallet")
        self.assertIsNotNone(wallet)
        self.assertEqual(wallet.attrib, {
            "currency": "1000", "faction_tickets": "0",
            "client_currency_wallet_purchased": "0", "client_currency_wallet_earned": "1000",
            "client_faction_tickets": "0", "stub_cap_reached": "0",
        })

    def test_wallet_setting_changes_stubs_and_tickets(self):
        xml = reply_xml("universal_profile.update_currency", starting_stubs=2500, starting_tickets=50)
        wallet = ET.fromstring(xml).find("response/wallet")
        self.assertEqual(wallet.attrib["currency"], "2500")
        self.assertEqual(wallet.attrib["client_currency_wallet_earned"], "2500")
        self.assertEqual(wallet.attrib["faction_tickets"], "50")
        self.assertEqual(wallet.attrib["client_faction_tickets"], "50")

    def test_empty_inventory_and_retirements(self):
        self.assertEqual(list(self.response("inventory.client")), [])
        items = self.response("inventory.view").find("items")
        self.assertIsNotNone(items)
        self.assertEqual(list(items), [])
        self.assertEqual(list(self.response("content_update.latest_retirement")), [])

    def test_roster_metadata_matches_deterministic_zip(self):
        sample = struct.pack("<III", 4, 4, 4) + b"LE26" * 3
        filename, payload, metadata = roster_bundle("LIVE_ROSTERS", sample)
        self.assertEqual(roster_bundle("LIVE_ROSTERS", sample), (filename, payload, metadata))
        self.assertEqual(content_type('{"content_update_type":"LIVE_ROSTERS"}'), "LIVE_ROSTERS")
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            self.assertEqual(archive.namelist(), ["roster.dat"])
            self.assertEqual(archive.read("roster.dat"), sample)
        xml = reply_xml("content_update.latest", roster=metadata)
        row = ET.fromstring(xml).find("response/content_update")
        self.assertEqual(set(row.attrib), {
            "uuid", "created_at", "content_url", "md5", "description", "id", "name", "size",
        })
        digest = hashlib.md5(payload, usedforsecurity=False).hexdigest()
        self.assertEqual(row.attrib["md5"], digest)
        self.assertEqual(row.attrib["size"], str(len(payload)))
        self.assertEqual(row.attrib["name"], "LIVE_ROSTERS")
        self.assertEqual(row.attrib["content_url"], f"http://127.0.0.1/show20-content/LIVE_ROSTERS-{digest}.zip")

    def test_live_roster_source_matches_online_loader(self):
        self.assertEqual(SOURCES["LIVE_ROSTERS"][:2], ("ROSTER.DAT", b"LE26"))

    def test_no_pending_inventory_rewards(self):
        items = self.response("inventory.check_for_rewards").find("items")
        self.assertIsNotNone(items)
        self.assertEqual(list(items), [])

    def test_no_pending_items_marks_reward_list_exhausted(self):
        response = self.response("inventory.check_pending_items")
        self.assertEqual([node.tag for node in response], ["items", "final_result"])
        self.assertEqual(list(response.find("items")), [])
        self.assertEqual(response.find("final_result").attrib, {
            "winning_index": "0", "last_index": "0", "has_more": "false",
        })

    def test_hotbar_and_batch_lookup_return_empty_lists(self):
        for name, tag in (("live_games.hotbar", "games"), ("player.batch_lookup", "players"),
                          ("player.hotbar_lookup_for_challenge", "players")):
            with self.subTest(name=name):
                response = self.response(name)
                self.assertEqual([child.tag for child in response], [tag])
                self.assertEqual(list(response.find(tag)), [])

    def test_universal_profile_stats_is_answered(self):
        self.assertIsNotNone(self.response("arena_team.universal_profile_stats"))

    def test_events_reply_supports_empty_screen(self):
        events = self.response("arena_events.view").find("events")
        self.assertEqual(events.get("has_event"), "0")
        self.assertEqual(events.find("over").get("over"), "0")
        self.assertEqual(list(events.find("rewards")), [])
        self.assertIsNone(events.find("event"))

    def test_roster_rejects_incompatible_sections(self):
        with self.assertRaisesRegex(ValueError, "section lengths"):
            roster_bundle("LIVE_ROSTERS", struct.pack("<III", 4, 4, 6) + b"LE26" * 3)
        with self.assertRaisesRegex(ValueError, "section versions"):
            roster_bundle("LIVE_ROSTERS", struct.pack("<III", 4, 4, 4) + b"LE25" * 3)


class LocalSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_query_reconnect_and_service_reply(self):
        transcript = []
        exchange = await asyncio.to_thread(KeyExchange, test_keys())
        folder = Path(__file__).resolve().parent / f".protocol-test-{uuid.uuid4().hex}"
        folder.mkdir()
        self.addCleanup(folder.rmdir)
        self.addCleanup(remove_profile_copies, folder)
        path = folder / "fixture.json"
        self.addCleanup(path.unlink, missing_ok=True)
        profile = LocalProfile(path, starting_stubs=1000, starting_tickets=0, collection="fresh", catalog=catalogue())
        session = LocalSession(exchange, 0, ping=0.1, log=transcript.append, profile=profile)
        listener = await asyncio.start_server(session.handle, "127.0.0.1", 0)
        session.port = listener.sockets[0].getsockname()[1]
        self.addAsyncCleanup(listener.wait_closed)
        self.addCleanup(listener.close)

        async def connect(key_byte):
            reader, writer = await asyncio.open_connection("127.0.0.1", session.port)
            self.addAsyncCleanup(writer.wait_closed)
            self.addCleanup(writer.close)
            size, kind = FRAME_HEADER.unpack(await reader.readexactly(8))
            self.assertEqual(kind, IDS["olServerPublicKey"])
            offer = Reader(await reader.readexactly(size - 8))
            sig_len, pem_len, hash_id, cipher_id, key_bits = [offer.u32() for _ in range(5)]
            self.assertEqual((sig_len, pem_len, hash_id, cipher_id, key_bits), (256, 451, 1, 1, 128))
            self.assertEqual(offer.varint(), sig_len)
            offer.take(sig_len)
            self.assertEqual(offer.varint(), pem_len)
            exchange_key = RSA.import_key(offer.take(pem_len))
            offer.finish()
            key = bytes([key_byte]) * 16
            inner = struct.pack("<IB", 16, 16) + key + bytes(4)
            encrypted = PKCS1_v1_5.new(exchange_key).encrypt(inner)
            raw = frame("olClientSessionKey", encrypted)
            writer.write(raw[:7])
            await writer.drain()
            writer.write(raw[7:])
            await writer.drain()
            return reader, writer, ChunkCodec(key)

        async def send(conn, name, body):
            _, w, codec = conn
            w.write(codec.encode(frame(name, body)))
            await w.drain()

        async def recv(conn, name):
            reader, _, codec = conn
            frames = FrameBuffer()
            while True:
                header = await asyncio.wait_for(reader.readexactly(6), 2)
                magic, flags, size = CHUNK_HEADER.unpack(header)
                self.assertEqual(magic, 0xA5)
                data = codec.decode(flags, await asyncio.wait_for(reader.readexactly(size), 2))
                for kind, body in frames.feed(data):
                    if kind == IDS["olServerPing"] and name != "olServerPing":
                        continue
                    self.assertEqual(kind, IDS[name])
                    return body

        auth = await connect(1)
        await send(auth, "olAuthLoginPS4", string(AUTH_CODE))
        raw = await recv(auth, "olAuthLoginResult")
        self.assertEqual(raw[0], 1)
        auth_ticket = raw[1:]
        auth[1].close()

        lookup = await connect(2)
        await send(lookup, "olQueryService", auth_ticket)
        self.assertEqual(await recv(lookup, "olServiceAnswer"), service_answer(session.port)[8:])
        lookup[1].close()

        client = await connect(3)
        await send(client, "olServiceRegisterClient", auth_ticket + NODE)
        await recv(client, "olServerPing")
        await send(client, "olClientPong", b"\0")
        no_args = string("{}") + bytes(8)
        await send(client, "olServiceRequest", struct.pack("<I", 40) + string("unknown.route") + no_args)
        await send(client, "olServiceRequest", struct.pack("<I", 41) + string("mlb_login.post_update") + no_args)
        r = Reader(await recv(client, "olServiceResponse"))
        self.assertEqual(r.u32(), 41)
        self.assertEqual(r.string(), "mlb_login.post_update")
        self.assertIn("<status><id>0</id>", r.string())
        r.finish()
        self.assertTrue(any("name=unknown.route registered=1" in line for line in transcript))
        self.assertTrue(any("UNANSWERED unknown.route id=40" in line for line in transcript))
        self.assertTrue(any("rx olClientPong" in line for line in transcript))

        params = '{"type":"bench","slot":5}'
        request = struct.pack("<I", 42) + string("arena_squad.assign_player") + string(params) + bytes(8)
        with patch.object(session, "service_reply", side_effect=ValueError("integer out of range")):
            await send(client, "olServiceRequest", request)
            r = Reader(await recv(client, "olServiceResponse"))
            self.assertEqual(r.u32(), 42)
            self.assertEqual(r.string(), "arena_squad.assign_player")
            self.assertIn("<status><id>1</id>", r.string())
        self.assertTrue(any(
            f"DECLINED arena_squad.assign_player id=42 ValueError: 'integer out of range' params={params!r}" in line
            for line in transcript
        ))

        for request_id, (name, tag, params) in enumerate((
            ("inventory.check_pending_items", "items", "{}"),
            ("live_games.hotbar", "games", '{"date":"2026-11-25","game_type":"ARENA"}'),
            ("player.batch_lookup", "players", '{"usernames":"Fixture"}'),
            ("player.hotbar_lookup_for_challenge", "players", '{"usernames":"Fixture"}'),
            ("arena_events.view", "events/rewards", "{}"),
        ), 43):
            request = struct.pack("<I", request_id) + string(name) + string(params) + bytes(8)
            await send(client, "olServiceRequest", request)
            r = Reader(await recv(client, "olServiceResponse"))
            self.assertEqual(r.u32(), request_id)
            self.assertEqual(r.string(), name)
            result = ET.fromstring(r.string())
            self.assertEqual(result.findtext("status/id"), "0")
            items = result.find(f"response/{tag}")
            self.assertIsNotNone(items)
            self.assertEqual(list(items), [])
            r.finish()

        async def service(request_id, route, params):
            request = struct.pack("<I", request_id) + string(route) + string(json.dumps(params)) + bytes(8)
            await send(client, "olServiceRequest", request)
            r = Reader(await recv(client, "olServiceResponse"))
            self.assertEqual((r.u32(), r.string()), (request_id, route))
            result = r.string()
            r.finish()
            return result

        roster = await service(48, "singles_mission.view_teams", {"team_ids": "61111"})
        self.assertEqual(ET.fromstring(roster).findtext("status/id"), "0")
        route = "singles_mission.score_post"
        failure = score_payload(won=False, value=0, lost=3)
        win = score_payload()
        lost = ET.fromstring(await service(49, route, failure)).find("response/SinglesMissionProgress")
        self.assertEqual((lost.get("state"), lost.get("stubs_earned")), ("0", "0"))

        # Native Retry has no intervening launch or roster request.
        first = await service(50, route, win)
        self.assertEqual(ET.fromstring(first).findtext("status/id"), "0", first)
        won = ET.fromstring(first).find("response/SinglesMissionProgress")
        self.assertEqual((won.get("state"), won.get("repeats_completed")), ("4", "1"))
        self.assertEqual((profile.wallet["stubs"], profile.data["cpu"]["xp"]), (1100, 150))
        before = path.read_bytes()
        self.assertEqual(await service(50, route, win), first)
        conflict = ET.fromstring(await service(50, route, failure))
        self.assertEqual(conflict.findtext("status/id"), "1")
        self.assertIn("request ID was already used", conflict.findtext("status/message"))
        self.assertEqual(path.read_bytes(), before)

        swing = score_payload(moment=61012)
        second_wire = await service(51, route, swing)
        self.assertEqual(ET.fromstring(second_wire).findtext("status/id"), "0", second_wire)
        swing_progress = ET.fromstring(second_wire).find("response/SinglesMissionProgress")
        self.assertEqual((swing_progress.get("stubs_earned"), swing_progress.get("xp_earned")), ("150", "200"))
        self.assertEqual(profile.data["progression"]["stars"], 10)
        second = ET.fromstring(await service(52, route, win)).find("response/SinglesMissionProgress")
        self.assertEqual((second.get("state"), second.get("repeats_completed")), ("4", "2"))
        self.assertEqual((profile.wallet["stubs"], profile.data["cpu"]["xp"]), (1350, 500))
        before = path.read_bytes()
        self.assertEqual(await service(50, route, win), first)
        self.assertEqual(await service(51, route, swing), second_wire)
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(any("moment_transport_replay id=50" in line for line in transcript))


if __name__ == "__main__":
    unittest.main()

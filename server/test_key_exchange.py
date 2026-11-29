import hashlib
import shutil
import subprocess
import unittest
from pathlib import Path
from uuid import uuid4

from protocol import public_offer
from server import KeyExchange, generate_keys


OPENSSL = shutil.which("openssl") or Path("C:/Program Files/Git/mingw64/bin/openssl.exe")


class KeyExchangeTests(unittest.TestCase):
    @unittest.skipUnless(Path(OPENSSL).is_file(), "OpenSSL is unavailable")
    def test_offer_matches_openssl_without_using_it(self):
        keys = Path(__file__).resolve().parent / f".key-exchange-test-{uuid4().hex}"
        keys.mkdir()
        try:
            generate_keys(keys)
            proposed_key = (keys / "session-public.pem").read_bytes()
            digest = hashlib.sha3_512(b"MLBSECURITY" + proposed_key).digest()
            signed = subprocess.run(
                [str(OPENSSL), "pkeyutl", "-sign", "-inkey", str(keys / "trust-private.pem"),
                 "-pkeyopt", "rsa_padding_mode:pkcs1"],
                input=digest, capture_output=True, check=True,
            ).stdout
            exchange = KeyExchange(keys, openssl=str(keys / "missing-openssl.exe"))
            self.assertEqual(exchange.offer, public_offer(signed, proposed_key))
        finally:
            shutil.rmtree(keys)

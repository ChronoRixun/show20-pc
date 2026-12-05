# Agent guidance for MLB The Show 20 PC

These instructions apply to work in this repository and to pull-request review.

## Sources of truth

Start with [README.md](README.md), [port notes](docs/NOTES.md), [card setup](docs/dd-cards.md) and [server entry notes](server/dd-entry.md). `engine/BASE` pins the upstream engine and `engine/patches/` carries the ordered changes. Read `server/protocol.py` and the affected mode's implementation/tests together.

Use `main`. Keep the pinned engine base and patch series together when changing the build. Preserve source credits, third-party notices and licence boundaries.

## Content and privacy

Use the [contribution rules](CONTRIBUTING.md#what-belongs-in-git) for every file, test, log and attachment. Keep all game and firmware content, keys, disassembly/decompiler output, shader dumps, captures, game text beyond a few words, and personal data outside the tree. Use synthetic fixtures and document observable formats and behaviour in your own words. Keep original and modified game files, including mod packs built from them, out of this repository's pull requests, issues and attachments. See the [mod contribution rules](CONTRIBUTING.md#mods) and the launcher's [mod format documentation](https://github.com/ChronoRixun/show-pc-launcher/blob/main/docs/mods.md).

Run `python tools/check_no_game_content.py --staged` before every commit and review the staged content and its provenance yourself. Review exact-path allowlist entries against the Git blob and its provenance.

## Implementation and review

- Check shader translation, coherency, texture streaming and readback. Record GPU and driver coverage, including Pascal/Turing paths, memory limits and any differences between base and update formats.
- Preserve local saves, progression, catalogue import and protocol message encoding. Compare first use, reloading an existing profile and retries using synthetic fixtures.
- Keep the engine patches applicable in order on `engine/BASE` and leave locally generated cards, textures and saves outside Git.

Review the code along its normal call paths. For a finding, give the file and line, trigger and consequence. Keep test data synthetic and report the tests, skips and remaining uncertainty. Get the maintainer's approval for publishing, releases, deployment, desktop testing or game launches.

## Validation

From the root in MSYS2 CLANG64, with the packages named in the [README build instructions](README.md#build-the-engine):

~~~bash
bash engine/build.sh
~~~

Run the server tests from the root with Python 3. Follow the [README server setup](README.md) for the pinned dependency. To install it into the server's local dependency directory and run discovery:

~~~bash
python -m pip install --target server/.deps -r server/requirements.txt
PYTHONPATH=server/.deps python -m unittest discover -s server
~~~

Tests that explicitly require your local card catalogue or OpenSSL can skip on a fresh clone. Keep any generated output out of Git.

~~~bash
python tools/check_no_game_content.py --self-test
python tools/check_no_game_content.py --staged
python tools/check_no_game_content.py --all
~~~

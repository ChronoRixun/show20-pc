"""Local roster bundles from the selected Show 20 version."""

import hashlib
import io
import os
import struct
import uuid
import zipfile


SOURCES = {
    # The download loader checks version 26 on all three sections at 0xa50981,
    # 0xa509d2 and 0xa50a1f. Use the stock bundle for the live slot.
    "LIVE_ROSTERS": ("ROSTER.DAT", b"LE26", 1),
    "MTO_ROSTERS": ("ROSTER_MTO.DAT", b"LE26", 2),
    "DEFAULT_ROSTERS": ("ROSTER.DAT", b"LE26", 3),
}
UPDATE_MEMBERS = {
    "LIVE_ROSTERS": "roster_LIVE.dat",
    "MTO_ROSTERS": "roster_MTO.dat",
    "DEFAULT_ROSTERS": "roster.dat",
}


def roster_source(kind, game_version):
    source, section_version, content_id = SOURCES[kind]
    if game_version == "1.08" and kind == "LIVE_ROSTERS":
        source = "ROSTER_LIVE.DAT"
    return source, section_version, content_id


def roster_bundle(kind, data, *, game_version="1.00"):
    source, version, content_id = roster_source(kind, game_version)
    if len(data) < 12:
        raise ValueError(f"{source} has invalid roster section lengths")
    first, second, third = struct.unpack_from("<III", data)
    if first + second + third + 12 != len(data) or min(first, second, third) < 4:
        raise ValueError(f"{source} has invalid roster section lengths")
    if any(data[start:start + 4] != version for start in (12, 12 + first, 12 + first + second)):
        raise ValueError(f"{source} has unexpected roster section versions")

    output = io.BytesIO()
    # The 01.08 loader looks up the member name for the requested roster kind.
    member_name = UPDATE_MEMBERS[kind] if game_version == "1.08" else "roster.dat"
    member = zipfile.ZipInfo(member_name, (2020, 8, 25, 0, 0, 0))
    member.create_system = 0
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(member, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    payload = output.getvalue()
    checksum = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    filename = f"{kind}-{checksum}.zip"
    content_uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"show20-local:{kind}:{checksum}")
    response = (
        f'<response><content_update uuid="{content_uuid}" created_at="2020-08-25T00:00:00Z"'
        f' content_url="http://127.0.0.1/show20-content/{filename}" md5="{checksum}"'
        f' description="Local disc roster" id="{content_id}" name="{kind}" size="{len(payload)}"/>'
        '</response>'
    )
    return filename, payload, response


def prepare_rosters(source_dir, cache_dir, *, version="1.00"):
    cache_dir.mkdir(parents=True, exist_ok=True)
    replies = {}
    for kind in SOURCES:
        source, _, _ = roster_source(kind, version)
        filename, payload, response = roster_bundle(kind, (source_dir / source).read_bytes(), game_version=version)
        target = cache_dir / filename
        if not target.is_file() or target.read_bytes() != payload:
            part = cache_dir / f"{filename}.{os.getpid()}.part"
            try:
                part.write_bytes(payload)
                part.replace(target)
            finally:
                part.unlink(missing_ok=True)
        replies[kind] = response
    return replies

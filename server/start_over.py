"""The launcher's "Start over in Diamond Dynasty" for Show 20: set the profile's progress aside.

The launcher's launcher_server.py runs `start-over --json <state folder> --profile player` and calls
start_over_command(); it prints the answer as one JSON line and exits with the code. Nothing is deleted:
progress_file.start_over() renames the profile and all its copies to "...before-reset-<time>".
A damaged profile is no obstacle, because this is the way out of one.
Agreed interface: release/launcher-dists/start-over/interface.md. Pattern: show23-pc 5d60691.
"""
import os
from pathlib import Path
import re
import sys
import time

import progress_file

PROFILE_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


def profile_path(state, profile, version="1.00"):
    """Where the server keeps the profile (server.version_paths with PROFILE_DIR = <state>/profiles)."""
    folder = Path(state) / "profiles"
    if version == "1.08":
        folder = folder / version
    return folder / f"{profile}.json"


def start_over_command(state, profile, version="1.00", wait=10):
    """Returns (exit code, answer). Prints nothing to stdout; notes go to stderr without folders or names."""
    answer = {"schema": 1, "command": "start-over", "ok": False, "error": None, "kept": [],
              "nothing_to_reset": False}
    if not PROFILE_NAME.fullmatch(str(profile)) or version not in ("1.00", "1.08"):
        answer["error"] = "The launcher asked for a profile this server doesn't know. Nothing was changed."
        return 1, answer
    path = str(profile_path(state, profile, version))
    folder, stem = os.path.dirname(path), str(profile)

    def files():
        # The profile and its copies: player.json, player.backup.json, player.before-reset-....json, ...
        return {name for name in os.listdir(folder) if name.startswith(stem + ".") and not name.endswith(".lock")}

    progress_file.log_to(lambda text: print(text, file=sys.stderr))
    try:
        progress_file.hold(path, wait)
    except progress_file.StateUnreadable as error:
        answer["error"] = str(error)
        return 1, answer
    try:
        before = files()
        for attempt in range(10):  # A virus scanner can have a file open for a moment.
            try:
                progress_file.start_over(path)
                break
            except OSError as error:
                if files() != before:
                    answer["error"] = ("Starting over stopped halfway. Nothing was deleted: the files with "
                                       '"before-reset" in their name hold the progress.')
                    return 1, answer
                if attempt == 9:
                    answer["error"] = ("The progress could not be set aside "
                                       f"({error.strerror or 'unknown reason'}). Nothing was changed. "
                                       "Close other programs that may be using it, then try again.")
                    return 1, answer
                time.sleep(.2)
        answer["kept"] = sorted(files() - before)
        answer["ok"], answer["nothing_to_reset"] = True, not answer["kept"]
        return 0, answer
    finally:
        progress_file.let_go()

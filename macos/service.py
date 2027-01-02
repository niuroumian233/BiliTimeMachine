"""Entry point for the service embedded in the macOS app."""
import os
import sys
import tempfile
import threading
from pathlib import Path

import httpx
import segno

import app
import monitor
import removal
from archive import merge


def parent_watch():
    # The app holds the only writer. Avoid an orphan service if the GUI crashes.
    if not os.read(0, 1):
        os._exit(0)


def main():
    os.umask(0o077)
    helpers = Path(sys.executable).resolve().parents[2] / "MacOS"
    os.environ["IMAGEIO_FFMPEG_EXE"] = str(helpers / "ffmpeg")
    app.MAC_PICKER = helpers / "ChooseFolder"
    removal.MAC_TRASH = helpers / "MoveToTrash"
    threading.Thread(target=parent_watch, daemon=True).start()
    if "--self-test" in sys.argv:
        # No access to existing preferences, scheduled jobs or Keychain entries.
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root).resolve()
            app.directories = lambda: (folder / "Movies", folder / "State")
            app.PORT = 0
            monitor.SERVICE += ".isolated"
            # Check the bundled TLS roots, QR encoder and macOS bindings without logging in.
            with httpx.Client(trust_env=False):
                if not monitor.Keyring.priority or not segno.make_qr("local test").png_data_uri():
                    raise RuntimeError("Login dependencies unavailable")
            merge(app.STATIC.parent / "demo/P001-1.mp4", None, folder / "clip.mp4", "AVC")
            app.main()
    else:
        app.main()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""The setup wizard: from a board plugged in over USB to a meter that reports to FLEX+.

    python3 wizard/wizard.py [--workspace FOLDER] [--port PORT] [--no-browser] [--demo]

It serves a page on this computer only and opens it in the browser. Stop it with Ctrl-C, which
also stops everything it started. wizard/README.md says what each step does.
"""

import argparse
import shutil
import signal
import sys
import tempfile
import threading
import webbrowser

if sys.version_info < (3, 9):
    sys.exit("The wizard needs Python 3.9 or later.")

from demo import DemoRunner
from jobs import Runner
from server import App, make_server


def main():
    parser = argparse.ArgumentParser(description="Set up a device for FLEX+ in the browser.")
    parser.add_argument("--workspace", help="the folder with one folder per device (default: ~/flexplus-devices)")
    parser.add_argument("--port", type=int, default=0, help="the port of the page (default: any free one)")
    parser.add_argument("--no-browser", action="store_true", help="only print the page's address")
    parser.add_argument("--demo", action="store_true", help="play every step with a made-up board, broker and FLEX+")
    parser.add_argument("--demo-missing", action="append", default=[], metavar="TOOL",
                        help="with --demo: as if this tool is not installed")
    options = parser.parse_args()

    # A demo leaves nothing behind, unless it is given a folder.
    temporary = tempfile.mkdtemp(prefix="flexplus-demo-") if options.demo and not options.workspace else None
    runner = DemoRunner(options.demo_missing) if options.demo else Runner()
    app = App(runner, temporary or options.workspace or "~/flexplus-devices")
    server = make_server(app, options.port)

    def stop(*_):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGHUP"):
        signal.signal(getattr(signal, name), stop)
    print(f"The wizard is at {server.url}")
    print(f"Devices are kept in {app.workspace.root}" + (" (a demo, removed at the end)" if temporary else ""))
    print("Stop it with Ctrl-C.", flush=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        if not options.no_browser:
            webbrowser.open(server.url)
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\nStopping...", flush=True)
    finally:
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            signal.signal(getattr(signal, name), signal.SIG_IGN)  # finish stopping
        server.shutdown()
        app.close()
        if temporary:
            shutil.rmtree(temporary, ignore_errors=True)


if __name__ == "__main__":
    main()

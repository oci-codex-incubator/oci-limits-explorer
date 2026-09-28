"""Portable local launcher."""

import argparse
import os
import threading
import webbrowser

import uvicorn


def main():
    parser = argparse.ArgumentParser(description="Run OCI Limits Explorer locally")
    parser.add_argument("--port", type=int, default=int(os.getenv("OCI_LIMITS_PORT", "8765")))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    if not args.no_browser:
        threading.Timer(1, webbrowser.open, args=[f"http://127.0.0.1:{args.port}"]).start()
    uvicorn.run("oci_limits.app:app", host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

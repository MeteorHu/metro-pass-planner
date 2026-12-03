#!/usr/bin/env python3
"""Upload web/ to the one-shot receiver running on the Lighthouse server.

Usage:
    python3 deploy/upload.py [http://<server-ip>/]

The receiver must be started once on the server before running this script.
"""
import io
import os
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
FILES = ["index.html", "style.css", "holidays.js", "core.js", "app.js", "pdf.js"]
DEFAULT_URL = "http://1.15.155.206/"


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(os.path.join(WEB, name), name)
    data = buffer.getvalue()
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/zip")
    # Bypass any local HTTP proxy: this is a direct POST to a public IP.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=30) as response:
        print(response.read().decode("utf-8"))
    print("uploaded %d bytes (%d files) to %s" % (len(data), len(FILES), url))


if __name__ == "__main__":
    main()

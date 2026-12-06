"""Exercise the native messaging relay without loading a browser or a real profile."""

import json
import os
import plistlib
import runpy
import socket
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


HOST = Path(__file__).resolve().parents[2] / "integrations/edge-reader/native_host.py"


@pytest.mark.skipif(os.name == "nt", reason="POSIX native messaging host")
@pytest.mark.parametrize("matching_id", [True, False])
def test_native_reply_belongs_to_request(matching_id):
    host = runpy.run_path(str(HOST))
    args = ["inspect", "42"]
    reply = {"url": "https://chatgpt.com/", "tab": "42"}
    incoming, send_to_host = os.pipe()
    from_host, outgoing = os.pipe()
    client, server = socket.socketpair()
    with (
        client, server,
        os.fdopen(incoming, "rb", buffering=0) as stdin,
        os.fdopen(outgoing, "wb") as stdout,
        os.fdopen(from_host, "rb", buffering=0) as read,
        os.fdopen(send_to_host, "wb") as write,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        client.settimeout(3)
        future = pool.submit(host["relay"], server, stdin.fileno(), stdout)
        client.sendall(json.dumps(args).encode() + b"\n")
        size, = struct.unpack("=I", host["read_exact"](read.fileno(), 4))
        request = json.loads(host["read_exact"](read.fileno(), size))
        assert request["args"] == args
        data = json.dumps({"id": request["id"] if matching_id else "different", "reply": reply}).encode()
        write.write(struct.pack("=I", len(data)) + data)
        write.flush()
        if matching_id:
            future.result(timeout=3)
            assert json.loads(client.recv(8192)) == reply
        else:
            with pytest.raises(EOFError):
                future.result(timeout=3)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS compatibility bundle")
def test_installed_helper_uses_extension_client(tmp_path):
    project = HOST.parents[2]
    build = runpy.run_path(str(project / "integrations/macos-reader/build.py"))["build"]
    app = tmp_path / "Reader.app"
    build(app, Path(sys.executable))
    contents = app / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    assert info["LSUIElement"] and "NSAppleEventsUsageDescription" not in info
    client = project / "integrations/zotero-paperflow/src/mac_reader_client.py"
    assert (contents / "Resources/mac_reader_client.py").read_bytes() == client.read_bytes()
    entitlements = subprocess.check_output(
        ["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", str(app)]
    )
    assert b"com.apple.security.automation.apple-events" not in entitlements

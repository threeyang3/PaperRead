"""Relay one bounded navigation request at a time between Zotero and Edge."""
import fcntl
import json
import os
import select
import socket
import struct
import sys
import uuid
from pathlib import Path

MAX = 8192
ROOT = Path.home() / "Library/Application Support/PaperFlow/EdgeReader"


def read_exact(fd, size):
    chunks = bytearray()
    while len(chunks) < size:
        if not select.select([fd], [], [], 15)[0]:
            raise TimeoutError("Edge 响应超时")
        block = os.read(fd, size - len(chunks))
        if not block:
            raise EOFError
        chunks.extend(block)
    return chunks


def relay(client, stdin, stdout):
    client.settimeout(5)
    with client.makefile("rb") as stream:
        line = stream.readline(MAX + 1)
    if len(line) > MAX or not line.endswith(b"\n"):
        raise ValueError("请求长度无效")
    args = json.loads(line)
    if not isinstance(args, list) or not 1 <= len(args) <= 3 or not all(isinstance(x, str) for x in args):
        raise ValueError("请求无效")
    request_id = uuid.uuid4().hex
    data = json.dumps({"id": request_id, "args": args}).encode()
    stdout.write(struct.pack("=I", len(data)) + data)
    stdout.flush()
    size, = struct.unpack("=I", read_exact(stdin, 4))
    if size > MAX:
        raise EOFError
    response = json.loads(read_exact(stdin, size))
    if response.get("id") != request_id or not isinstance(response.get("reply"), dict):
        raise EOFError
    client.sendall(json.dumps(response["reply"]).encode() + b"\n")


def serve():
    os.umask(0o077)
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = ROOT / "reader.sock"
    with (ROOT / "host.lock").open("a") as lock, socket.socket(socket.AF_UNIX) as listener:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path.unlink(missing_ok=True)
        listener.bind(str(path))
        try:
            listener.listen(4)
            while True:
                ready, _, _ = select.select([listener, sys.stdin.fileno()], [], [])
                if sys.stdin.fileno() in ready:
                    break
                client, _ = listener.accept()
                with client:
                    try:
                        relay(client, sys.stdin.fileno(), sys.stdout.buffer)
                    except (ValueError, BrokenPipeError, ConnectionResetError):
                        pass
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        serve()
    except (BlockingIOError, EOFError, TimeoutError, BrokenPipeError):
        pass

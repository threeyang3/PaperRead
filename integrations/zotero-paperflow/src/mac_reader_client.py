"""Ask the PaperFlow extension in the daily Edge profile to locate a paper tab."""
import json
import socket
import sys
from pathlib import Path


def call_agent(args: list[str]) -> dict:
    path = Path.home() / "Library/Application Support/PaperFlow/EdgeReader/reader.sock"
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(25)
        try:
            client.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError) as error:
            raise RuntimeError("请在日常 Edge 启用 PaperFlow 阅读助手扩展。") from error
        client.sendall(json.dumps(args).encode() + b"\n")
        with client.makefile("rb") as stream:
            data = stream.readline(8193)
        if len(data) > 8192 or not data.endswith(b"\n"):
            raise RuntimeError("Edge 未返回完整的页面位置。")
        return json.loads(data)


if __name__ == "__main__":
    try:
        reply = call_agent(sys.argv[1:])
        print(json.dumps(reply, ensure_ascii=False))
        sys.exit(1 if "error" in reply else 0)
    except (ValueError, OSError, RuntimeError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        sys.exit(1)

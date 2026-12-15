"""Client for the local JSON tool interface."""

from __future__ import annotations

import http.client
import json
import socket
from pathlib import Path

from .common import PlatformError, encode


class LocalConnection(http.client.HTTPConnection):
    def __init__(self, path: Path) -> None:
        super().__init__("localhost", timeout=180)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def call(path: Path, token: str, operation: str, payload: dict) -> dict:
    conn = LocalConnection(path)
    try:
        conn.request("POST", f"/v1/tools/{operation}", body=encode(payload),
                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        response = conn.getresponse()
        body = json.loads(response.read())
        if response.status != 200:
            raise PlatformError(body["code"], body["message"], response.status)
        return body
    finally:
        conn.close()

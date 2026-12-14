"""极简 WebSocket 客户端（纯标准库）。

只支持 CDP 需要的子集：文本帧、ping/pong、close、分片重组。
不引入 websocket-client / websockets —— 这台机器 pip 装包会卡死。
"""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import struct
import threading
from typing import Callable

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT, OP_TEXT, OP_BIN, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def encode_frame(payload: bytes, opcode: int = OP_TEXT, mask: bool = True) -> bytes:
    head = bytearray([0x80 | opcode])
    n = len(payload)
    mbit = 0x80 if mask else 0
    if n < 126:
        head.append(mbit | n)
    elif n < 65536:
        head.append(mbit | 126)
        head += struct.pack(">H", n)
    else:
        head.append(mbit | 127)
        head += struct.pack(">Q", n)
    if mask:
        key = os.urandom(4)
        head += key
        payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return bytes(head) + payload


def read_frame(sock: socket.socket, buf: bytearray) -> tuple[int, bytes, bool]:
    """返回 (opcode, payload, fin)。分片由调用方拼接。"""

    def need(n: int) -> None:
        # 注意：这里不能写 buf += chunk，否则 Python 会把 buf 当成局部变量
        while len(buf) < n:
            chunk = sock.recv(65536)
            if not chunk:
                raise ConnectionError("socket closed")
            buf.extend(chunk)

    need(2)
    b0, b1 = buf[0], buf[1]
    fin = bool(b0 & 0x80)
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    off = 2
    if length == 126:
        need(off + 2)
        length = struct.unpack(">H", bytes(buf[off:off + 2]))[0]
        off += 2
    elif length == 127:
        need(off + 8)
        length = struct.unpack(">Q", bytes(buf[off:off + 8]))[0]
        off += 8
    key = b""
    if masked:
        need(off + 4)
        key = bytes(buf[off:off + 4])
        off += 4
    need(off + length)
    payload = bytes(buf[off:off + length])
    del buf[:off + length]
    if masked:
        payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return opcode, payload, fin


class WSClient:
    """阻塞式客户端，读在后台线程，事件通过回调派发。"""

    def __init__(self, url: str, on_message: Callable[[str], None],
                 on_close: Callable[[str], None] | None = None, timeout: float = 10.0):
        assert url.startswith("ws://"), "CDP 本地调试默认 ws://，暂不支持 wss"
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        self.sock.settimeout(None)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\n"
               f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        self._buf = bytearray()
        while b"\r\n\r\n" not in self._buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("handshake failed")
            self._buf += chunk
        head, _, rest = bytes(self._buf).partition(b"\r\n\r\n")
        if b"101" not in head.split(b"\r\n")[0]:
            raise ConnectionError(f"upgrade refused: {head[:120]!r}")
        self._buf = bytearray(rest)
        self.on_message = on_message
        self.on_close = on_close
        self._closed = False
        self._send_lock = threading.Lock()
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self) -> None:
        acc = bytearray()
        try:
            while not self._closed:
                op, payload, fin = read_frame(self.sock, self._buf)
                if op == OP_PING:
                    self._raw(encode_frame(payload, OP_PONG))
                    continue
                if op == OP_CLOSE:
                    break
                if op == OP_PONG:
                    continue
                acc += payload
                if fin:
                    self.on_message(acc.decode("utf-8", "replace"))
                    acc = bytearray()
        except Exception as e:
            if self.on_close:
                self.on_close(str(e))
        finally:
            self._closed = True

    def _raw(self, data: bytes) -> None:
        with self._send_lock:
            self.sock.sendall(data)

    def send(self, text: str) -> None:
        self._raw(encode_frame(text.encode(), OP_TEXT))

    def close(self) -> None:
        if self._closed:
            return
        try:
            self._raw(encode_frame(b"", OP_CLOSE))
        except Exception:
            pass
        self._closed = True
        try:
            self.sock.close()
        except Exception:
            pass

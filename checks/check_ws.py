"""自检 WebSocket 帧编解码：用本地 echo 服务验证，不依赖浏览器。"""
import socket
import struct
import threading

from csagent.cdp.ws import (OP_CONT, OP_TEXT, WSClient, accept_key, encode_frame,
                            read_frame)


def serve_once(srv: socket.socket) -> None:
    try:
        _serve(srv)
    except Exception:
        pass   # 客户端提前关闭属正常，不污染测试输出


def _serve(srv: socket.socket) -> None:
    conn, _ = srv.accept()
    buf = bytearray()
    # 读握手
    while b"\r\n\r\n" not in buf:
        buf += conn.recv(4096)
    head, _, rest = bytes(buf).partition(b"\r\n\r\n")
    key = ""
    for line in head.decode().split("\r\n"):
        if line.lower().startswith("sec-websocket-key:"):
            key = line.split(":", 1)[1].strip()
    resp = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Accept: {accept_key(key)}\r\n\r\n")
    conn.sendall(resp.encode())
    buf = bytearray(rest)
    # 回显一条中文消息（含分片场景：先发一段，再发一段）
    op, payload, _ = read_frame(conn, buf)
    assert op == OP_TEXT, op
    msg = payload.decode()
    out = f"echo:{msg}".encode("utf-8")
    # 故意分两片发，验证分片重组
    half = len(out) // 2
    conn.sendall(_frag(out[:half], fin=False, opcode=OP_TEXT))
    conn.sendall(_frag(out[half:], fin=True, opcode=OP_CONT))
    # ping
    conn.sendall(encode_frame(b"hi", 0x9, mask=False))
    import time
    time.sleep(0.2)
    try:
        conn.close()
    except Exception:
        pass


def _frag(payload: bytes, fin: bool, opcode: int) -> bytes:
    """构造一个未加掩码的分片帧（服务端 -> 客户端不需要掩码）。"""
    b = bytearray([(0x80 if fin else 0x00) | opcode])
    n = len(payload)
    if n < 126:
        b.append(n)
    else:
        b.append(126)
        b += struct.pack(">H", n)
    return bytes(b) + payload


def main():
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    threading.Thread(target=serve_once, args=(srv,), daemon=True).start()

    got = []
    done = threading.Event()

    def on_msg(t):
        got.append(t); done.set()

    c = WSClient(f"ws://127.0.0.1:{port}/devtools/page/x", on_msg)
    c.send("你好")
    ok = done.wait(5)
    c.close()
    srv.close()

    results = [
        ("分片应被重组为完整消息", ok and got and got[0] == "echo:你好"),
        ("中文应正确解码", got and "你好" in got[0] if got else False),
    ]
    fails = 0
    for name, passed in results:
        fails += 0 if passed else 1
        print(f"[{'PASS' if passed else 'FAIL'}] {name}")
    print(f"\n{len(results)-fails}/{len(results)} passed")
    raise SystemExit(1 if fails else 0)


if __name__ == "__main__":
    main()

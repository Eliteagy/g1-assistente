"""Expose the Windows Apple usbmuxd (127.0.0.1:27015) to WSL.

WSL2 in NAT mode cannot reach Windows localhost, so this forwards
<WSL host IP>:27015 -> 127.0.0.1:27015. It listens only on the WSL
virtual adapter address given on the command line, never on 0.0.0.0.

Usage: python usbmux_bridge.py 172.19.64.1
"""
import socket
import sys
import threading

TARGET = ("127.0.0.1", 27015)


def pipe(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()


def handle(client: socket.socket) -> None:
    try:
        upstream = socket.create_connection(TARGET, timeout=5)
        upstream.settimeout(None)
    except OSError:
        client.close()
        return
    threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
    threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()


def main() -> None:
    host = sys.argv[1]
    if host in ("0.0.0.0", ""):
        sys.exit("refusing to listen on all interfaces")
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, 27015))
    srv.listen(16)
    print(f"usbmux bridge {host}:27015 -> {TARGET[0]}:{TARGET[1]}", flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()

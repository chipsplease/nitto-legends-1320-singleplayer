import socket, sys, threading, datetime, os
LOG = sys.argv[1]; PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8899
def log(s):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"[{datetime.datetime.now().isoformat(timespec='seconds')}] {s}\n")
def handle(c, a):
    try:
        c.settimeout(5)
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 65536:
            chunk = c.recv(4096)
            if not chunk: break
            data += chunk
        if not data:
            c.close(); return
        head, _, rest = data.partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")
        first = lines[0].decode("latin-1", "replace")
        log("REQ " + first)
        for l in lines[1:]:
            log("    " + l.decode("latin-1", "replace"))
        # remember body length if any
        clen = 0
        for l in lines[1:]:
            if l.lower().startswith(b"content-length:"):
                clen = int(l.split(b":",1)[1].strip())
        while len(rest) < clen:
            chunk = c.recv(4096)
            if not chunk: break
            rest += chunk
        if clen:
            log("    BODY: " + rest[:clen].decode("latin-1","replace"))
        body = b"OK"
        resp = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body
        c.sendall(resp)
    except Exception as e:
        log("ERR " + repr(e))
    finally:
        try: c.close()
        except Exception: pass
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", PORT)); s.listen(20)
log(f"LISTENING {PORT}")
while True:
    c, a = s.accept()
    threading.Thread(target=handle, args=(c, a), daemon=True).start()

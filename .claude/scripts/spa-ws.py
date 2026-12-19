#!/usr/bin/python3
"""Arctic Spa LOCAL control for firmware 3.x (YOC 3.2.00+), stdlib only.

Firmware 3.x dropped the protobuf protocol on 12121 (spa-control.py) for a
JSON WebSocket on 8765. Send {"query": 0} and the tub pushes
{"topic": live|sett|const|error|status, "data": {...}} frames.
Commands are bare JSON objects, e.g. {"setTSP": 75}.

Run with /usr/bin/python3: Homebrew python lacks macOS Local Network
permission from server-spawned sessions (EHOSTUNREACH).

Usage:
  spa-ws.py status
  spa-ws.py temp <fahrenheit>
  spa-ws.py lights on|off

Reference: github.com/riversen/arctic_spa custom_components/arctic_spa/spa_client.py
"""
import base64, json, os, socket, struct, sys, time

HOST = os.environ.get("SPA_HOST", "")  # the spa controller's LAN address; required
PORT = 8765


class SpaWS:
    def __init__(self, host=HOST, port=PORT):
        if not host:
            raise SystemExit("spa-ws: set SPA_HOST to the spa controller's LAN address")
        self.sock = socket.create_connection((host, port), 10)
        self.sock.settimeout(1.0)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
               f"Sec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        deadline = time.time() + 10
        while b"\r\n\r\n" not in self.buf:
            if time.time() > deadline:
                raise RuntimeError("websocket handshake timed out")
            try:
                self.buf += self.sock.recv(4096)
            except socket.timeout:
                pass
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError(f"handshake rejected: {head[:200]!r}")

    def send(self, obj):
        payload = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(payload)
        hdr = bytes([0x81])
        if n < 126:
            hdr += bytes([0x80 | n])
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(hdr + mask + masked)

    def _need(self, n, deadline):
        while len(self.buf) < n:
            if time.time() > deadline:
                return False
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                raise RuntimeError("connection closed")
            self.buf += chunk
        return True

    def recv(self, deadline):
        """Return one text frame (str), or None if the deadline passes."""
        while True:
            if not self._need(2, deadline):
                return None
            b0, b1 = self.buf[0], self.buf[1]
            n, off = b1 & 0x7F, 2
            if n == 126:
                if not self._need(4, deadline):
                    return None
                n, off = struct.unpack(">H", self.buf[2:4])[0], 4
            elif n == 127:
                if not self._need(10, deadline):
                    return None
                n, off = struct.unpack(">Q", self.buf[2:10])[0], 10
            if b1 & 0x80:
                off += 4  # server frames shouldn't be masked; skip key if they are
            if not self._need(off + n, deadline):
                return None
            payload, self.buf = self.buf[off:off + n], self.buf[off + n:]
            op = b0 & 0x0F
            if op == 0x1:
                return payload.decode(errors="replace")
            if op == 0x8:
                raise RuntimeError("server closed websocket")
            # ping/pong/binary: ignore

    def collect(self, seconds):
        """Drain frames for `seconds`; return latest data per topic."""
        state, deadline = {}, time.time() + seconds
        while time.time() < deadline:
            msg = self.recv(deadline)
            if msg is None:
                break
            try:
                frame = json.loads(msg)
            except ValueError:
                continue
            if isinstance(frame, dict) and "topic" in frame:
                state.setdefault(frame["topic"], {}).update(frame.get("data") or {})
        return state

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def snapshot(spa, seconds=4):
    spa.send({"query": 0})
    return spa.collect(seconds)


def summary(state):
    live, sett, const = state.get("live", {}), state.get("sett", {}), state.get("const", {})
    errs = [k for k, v in state.get("error", {}).items() if v is True]
    tsp = sett.get("TSP", live.get("TSP"))
    pumps = " ".join(f"P{i}={live[f'P{i}']}" for i in range(1, 6) if f"P{i}" in live)
    return (f"water {live.get('STemp')}F  setpoint {tsp}F  "
            f"(allowed {const.get('setTSPmin')}-{const.get('setTSPmax')})  "
            f"H1={live.get('H1')} H2={live.get('H2')}  {pumps}  lights={live.get('Li')}  "
            f"errors={','.join(errs) or 'none'}")


def set_lights(spa, state, on):
    # Lights only take a "next" toggle ({"Linext": 1}), so send it only when the state differs.
    if int(state.get("live", {}).get("Li", 0)) == on:
        print(f"OK lights already {'on' if on else 'off'}")
        return 0
    spa.send({"Linext": 1})
    for _ in range(5):
        time.sleep(1)
        li = snapshot(spa, 3).get("live", {}).get("Li")
        if li is not None and int(li) == on:
            print(f"OK lights {'on' if on else 'off'}")
            return 0
    print(f"FAILED lights did not turn {'on' if on else 'off'}")
    return 1


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("status", "temp", "lights"):
        print(__doc__)
        return 2
    spa = SpaWS()
    try:
        state = snapshot(spa)
        if sys.argv[1] == "status":
            print(summary(state))
            return 0
        if sys.argv[1] == "lights":
            return set_lights(spa, state, sys.argv[2] == "on")
        want = int(sys.argv[2])
        const = state.get("const", {})
        lo, hi = int(const.get("setTSPmin", 59)), int(const.get("setTSPmax", 104))
        if not lo <= want <= hi:
            print(f"refusing: {want}F outside spa's allowed range {lo}-{hi}F")
            return 1
        print("before:", summary(state))
        spa.send({"setTSP": want})
        # The tub streams state, so only trust a FRESH read taken after the command settles.
        for _ in range(5):
            time.sleep(1)
            state = snapshot(spa, 3)
            tsp = state.get("sett", {}).get("TSP", state.get("live", {}).get("TSP"))
            if tsp is not None and int(tsp) == want:
                print("after: ", summary(state))
                print(f"OK setpoint {want}F")
                return 0
        print("after: ", summary(state))
        print(f"FAILED setpoint did not reach {want}F")
        return 1
    finally:
        spa.close()


if __name__ == "__main__":
    sys.exit(main())

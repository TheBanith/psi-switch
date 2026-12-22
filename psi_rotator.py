#!/usr/bin/env python3
"""Timed SOCKS5 rotator: forwards to one PsiRoute upstream at a time,
switching every INTERVAL seconds. Existing connections are unaffected.
Fail-closed: if no upstream is healthy, connections are refused."""
import asyncio, json, os, signal, socket, struct, sys, time

LISTEN_HOST = os.environ.get("LISTEN_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "10809"))
INTERVAL = int(os.environ.get("INTERVAL", "180"))
STATUS_FILE = os.environ.get("STATUS_FILE", "/run/psi-rotator/current.json")
UPSTREAMS = [("DE", 42101), ("GB", 42104), ("NL", 42102), ("FR", 42105), ("CH", 42107), ("SE", 42108)]

healthy = {name: True for name, _ in UPSTREAMS}
CONTROL_PORT = int(os.environ.get("CONTROL_PORT", "10812"))
state = {"base_idx": 0, "window_start": time.monotonic(), "interval": INTERVAL, "paused": False}
last_logged = None

def primary_idx():
    return state["base_idx"] % len(UPSTREAMS)

async def test_upstream(name, port):
    """Pre-switch test: real connect through the exit, timed."""
    t0 = time.monotonic()
    try:
        r, w = await asyncio.wait_for(
            socks_connect(port, 1, socket.inet_aton("1.1.1.1"), 443), 6)
        w.close()
        ms = int((time.monotonic() - t0) * 1000)
        return ms
    except Exception as e:
        log("pre-test", name, "FAILED:", e)
        return None

last_switch = {"pretest_ms": None, "skipped": []}

async def goto(cc, reason="goto"):
    for idx, (name, port) in enumerate(UPSTREAMS):
        if name == cc:
            ms = await test_upstream(name, port)
            if ms is not None and ms < 3000:
                healthy[name] = True
                state["base_idx"] = idx
                state["window_start"] = time.monotonic()
                last_switch.update(pretest_ms=ms, skipped=[])
                log("trigger:", reason, "-> current exit:", name, f"(pre-test {ms}ms)")
                return current()
            healthy[name] = False
            log("goto", cc, "pre-test failed, staying")
            return None
    return None

async def advance(reason="manual"):
    """Switch to next exit only after it passes a live pre-test;
    skip candidates that fail or are too slow (>3s)."""
    start_idx = primary_idx()
    skipped = []
    for k in range(1, len(UPSTREAMS) + 1):
        idx = (start_idx + k) % len(UPSTREAMS)
        name, port = UPSTREAMS[idx]
        ms = await test_upstream(name, port)
        if ms is not None and ms < 3000:
            healthy[name] = True
            state["base_idx"] = idx
            state["window_start"] = time.monotonic()
            cur = write_status()
            last_switch.update(pretest_ms=ms, skipped=skipped)
            log("trigger:", reason, "-> current exit:", cur[0] if cur else "NONE",
                f"(pre-test {ms}ms)")
            return cur
        healthy[name] = False
        skipped.append(name)
        log("pre-test", name, "skipped", f"({ms}ms)" if ms else "")
    log("trigger:", reason, "-> no exit passed pre-test, staying")
    state["window_start"] = time.monotonic() - state["interval"] + 30  # retry in 30s
    return current()

def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)

def current():
    idx = primary_idx()
    for k in range(len(UPSTREAMS)):
        name, port = UPSTREAMS[(idx + k) % len(UPSTREAMS)]
        if healthy[name]:
            return name, port
    return None

def write_status():
    cur = current()
    elapsed = (time.monotonic() - state["window_start"]) % state["interval"]
    data = {
        "current": cur[0] if cur else None,
        "interval_seconds": state["interval"],
        "paused": state["paused"],
        "seconds_until_switch": round(state["interval"] - elapsed),
        "healthy": healthy,
        "next": UPSTREAMS[(primary_idx() + 1) % len(UPSTREAMS)][0],
        "order": [n for n, _ in UPSTREAMS],
    }
    try:
        os.makedirs(os.path.dirname(STATUS_FILE), exist_ok=True)
        with open(STATUS_FILE, "w") as f:
            json.dump(data, f)
    except OSError:
        pass
    return cur

async def socks_connect(upstream_port, atyp, addr_bytes, port):
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection("127.0.0.1", upstream_port), 10)
    writer.write(b"\x05\x01\x00")
    await writer.drain()
    resp = await asyncio.wait_for(reader.readexactly(2), 10)
    if resp != b"\x05\x00":
        writer.close(); raise ConnectionError("upstream auth refused")
    writer.write(b"\x05\x01\x00" + bytes([atyp]) + addr_bytes + struct.pack("!H", port))
    await writer.drain()
    head = await asyncio.wait_for(reader.readexactly(4), 15)
    if head[1] != 0:
        writer.close(); raise ConnectionError(f"upstream connect failed rep={head[1]}")
    if head[3] == 1:
        await reader.readexactly(6)
    elif head[3] == 3:
        ln = (await reader.readexactly(1))[0]
        await reader.readexactly(ln + 2)
    elif head[3] == 4:
        await reader.readexactly(18)
    return reader, writer

async def pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        try: writer.close()
        except Exception: pass

async def handle(reader, writer):
    try:
        head = await asyncio.wait_for(reader.readexactly(2), 10)
        if head[0] != 5:
            writer.close(); return
        await reader.readexactly(head[1])
        writer.write(b"\x05\x00"); await writer.drain()
        req = await asyncio.wait_for(reader.readexactly(4), 10)
        if req[1] != 1:  # CONNECT only
            writer.write(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
            await writer.drain(); writer.close(); return
        atyp = req[3]
        if atyp == 1:
            addr = await reader.readexactly(4)
        elif atyp == 3:
            ln = (await reader.readexactly(1))[0]
            addr = bytes([ln]) + await reader.readexactly(ln)
        elif atyp == 4:
            addr = await reader.readexactly(16)
        else:
            writer.close(); return
        port = struct.unpack("!H", await reader.readexactly(2))[0]
        # Primary exit for this time window; on connect failure (Psiphon
        # servers refuse some destinations) retry other exits first.
        # A single refusal does not mark the tunnel unhealthy.
        idx = primary_idx()
        order = [UPSTREAMS[(idx + k) % len(UPSTREAMS)] for k in range(len(UPSTREAMS))]
        order = [(n, pp) for n, pp in order if healthy[n]] or order
        ureader = uwriter = None
        for attempt in range(2):
            for name, uport in order:
                try:
                    ureader, uwriter = await socks_connect(uport, atyp, addr, port)
                    break
                except Exception as e:
                    log("upstream", name, "connect failed, trying next:", e)
            if ureader is not None:
                break
            await asyncio.sleep(1)
        if ureader is None:
            writer.write(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
            await writer.drain(); writer.close(); return
        writer.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01" + struct.pack("!H", LISTEN_PORT))
        await writer.drain()
        await asyncio.gather(pipe(reader, uwriter), pipe(ureader, writer))
    except Exception:
        try: writer.close()
        except Exception: pass

async def health_loop():
    global last_logged
    while True:
        for name, port in UPSTREAMS:
            try:
                r, w = await socks_connect(port, 1, socket.inet_aton("1.1.1.1"), 443)
                w.close()
                if not healthy[name]:
                    log("upstream", name, "healthy again")
                healthy[name] = True
            except Exception:
                if healthy[name]:
                    log("upstream", name, "unhealthy")
                healthy[name] = False
        if not state["paused"] and time.monotonic() - state["window_start"] >= state["interval"]:
            await advance("timer")
        cur = write_status()
        label = cur[0] if cur else "NONE"
        if label != last_logged:
            log("current exit:", label, f"(switches every {state['interval']}s)")
            last_logged = label
        await asyncio.sleep(5)

async def control_handle(reader, writer):
    try:
        line = await asyncio.wait_for(reader.readline(), 10)
        parts = line.decode(errors="ignore").split()
        method, path = (parts[0], parts[1]) if len(parts) >= 2 else ("", "")
        while True:
            h = await asyncio.wait_for(reader.readline(), 10)
            if h in (b"\r\n", b"\n", b""):
                break
        if path.startswith("/switch"):
            cur = await advance("http")
            body = json.dumps({"switched_to": cur[0] if cur else None,
                               "pretest_ms": last_switch["pretest_ms"],
                               "skipped": last_switch["skipped"]}).encode()
            code = b"200 OK"
        elif path.startswith("/goto"):
            cc = path.split("cc=")[-1][:2].upper() if "cc=" in path else ""
            cur = await goto(cc)
            body = json.dumps({"switched_to": cur[0] if cur else None,
                               "pretest_ms": last_switch["pretest_ms"]}).encode()
            code = b"200 OK" if cur else b"503 Service Unavailable"
        elif path.startswith("/interval"):
            secs = int(path.split("seconds=")[-1].split("&")[0]) if "seconds=" in path else 180
            state["interval"] = max(30, min(3600, secs))
            state["window_start"] = time.monotonic()
            write_status()
            body = json.dumps({"interval_seconds": state["interval"]}).encode()
            code = b"200 OK"
        elif path.startswith("/pause"):
            state["paused"] = True; write_status()
            body, code = b'{"paused": true}', b"200 OK"
        elif path.startswith("/resume"):
            state["paused"] = False
            state["window_start"] = time.monotonic(); write_status()
            body, code = b'{"paused": false}', b"200 OK"
        elif path.startswith("/testall"):
            results = {}
            for name, port in UPSTREAMS:
                results[name] = await test_upstream(name, port)
                healthy[name] = results[name] is not None
            body = json.dumps({"results_ms": results}).encode()
            code = b"200 OK"
        elif path.startswith("/status"):
            write_status()
            body = open(STATUS_FILE, "rb").read()
            code = b"200 OK"
        else:
            body, code = b"not found", b"404 Not Found"
        writer.write(b"HTTP/1.1 " + code + b"\r\nContent-Type: application/json\r\nContent-Length: "
                     + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
        await writer.drain()
    except Exception:
        pass
    finally:
        try: writer.close()
        except Exception: pass

async def main():
    server = await asyncio.start_server(handle, LISTEN_HOST, LISTEN_PORT)
    log(f"psi-rotator listening {LISTEN_HOST}:{LISTEN_PORT}, interval {INTERVAL}s, "
        f"order {[n for n,_ in UPSTREAMS]}")
    asyncio.create_task(health_loop())
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGUSR1, lambda: asyncio.create_task(advance("signal")))
    control = await asyncio.start_server(control_handle, "127.0.0.1", CONTROL_PORT)
    log(f"control API on 127.0.0.1:{CONTROL_PORT} (/switch, /status), SIGUSR1 = switch")
    async with server:
        await server.serve_forever()

if __name__ == "__main__":
    asyncio.run(main())

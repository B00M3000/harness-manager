#!/usr/bin/python3 -I
"""Lets a port of the project be opened while it runs. boot.sh starts it; relay.js connects to it.

Listens on port 19999. The first line of a connection is a port number; after that every byte goes
to that port on localhost and back. So a dev server that listens only on localhost works too.
Only this project's own Docker network can reach it."""
import asyncio
import os
import re
import sys

PORT = 19999


async def pump(reader, writer):
    """Copies until the end, and passes the end on: the other direction may still have data."""
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def connect(port):
    for address in ("127.0.0.1", "::1"):   # for Node, localhost can be ::1 only
        try:
            return await asyncio.open_connection(address, port)
        except OSError:
            pass
    return None


async def serve(reader, writer):
    other = None
    try:
        line = await asyncio.wait_for(reader.readline(), 10)
        port = int(line) if re.fullmatch(rb"[0-9]{1,5}\n", line) else 0
        if 0 < port < 65536 and port != PORT and (found := await connect(port)):
            inside, other = found
            await asyncio.gather(pump(reader, other), pump(inside, writer))
    except (OSError, ValueError, asyncio.TimeoutError):   # one side hung up, or sent nonsense
        pass
    finally:
        for w in (writer, other):
            if w:
                w.close()


async def main(host="0.0.0.0", port=PORT):
    server = await asyncio.start_server(serve, host, port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    if os.getuid() == 0:   # it needs no rights at all
        os.setgroups([])
        os.setgid(65534)
        os.setuid(65534)
    try:
        asyncio.run(main())
    except OSError as e:
        sys.exit(f"hm: cannot open ports: {e.strerror}")

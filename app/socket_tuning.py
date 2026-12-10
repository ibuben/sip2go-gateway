"""Low-latency tuning of the device WebSocket's TCP connection.

Voice frames are tiny (~50 bytes every 20 ms). On TCP the danger is not
throughput but backlog: when the path stalls, every buffer on the way
(asyncio's transport buffer, the kernel send buffer) quietly fills with
seconds of audio that will be played late. We keep those buffers small so
backpressure reaches DeviceSession's bounded audio queue, which drops stale
frames instead.

* TCP_NODELAY       - no Nagle coalescing of small audio frames.
* TCP_NOTSENT_LOWAT - cap unsent bytes in the kernel without limiting the
                      in-flight window (unlike a small SO_SNDBUF, this does
                      not hurt high-RTT links).
* write buffer high-water mark - asyncio/websockets default to 64 KiB
                      (~25 s of audio) before send() starts waiting.
"""

from __future__ import annotations

import asyncio
import logging
import socket

logger = logging.getLogger(__name__)

TCP_NOTSENT_LOWAT = getattr(socket, "TCP_NOTSENT_LOWAT", 25)  # Linux value
NOTSENT_LOWAT_BYTES = 4096
WRITE_BUFFER_HIGH = 2048  # ~20-40 frames incl. framing; send() waits above this

_warned = False


def _find_transport(obj, depth: int = 0) -> asyncio.Transport | None:
    """Find the asyncio transport behind an ASGI ``send`` callable.

    uvicorn passes a bound method of its protocol (which has ``.transport``);
    Starlette may wrap it in closures, so look through those too.
    """
    if obj is None or depth > 5:
        return None
    transport = getattr(obj, "transport", None)
    if transport is not None and hasattr(transport, "get_write_buffer_size"):
        return transport
    owner = getattr(obj, "__self__", None)
    if owner is not None:
        found = _find_transport(owner, depth + 1)
        if found:
            return found
    for cell in getattr(obj, "__closure__", None) or ():
        try:
            content = cell.cell_contents
        except ValueError:
            continue
        if callable(content) or hasattr(content, "transport"):
            found = _find_transport(content, depth + 1)
            if found:
                return found
    return None


def tune_websocket(websocket) -> asyncio.Transport | None:
    """Apply low-latency socket options; returns the transport if found."""
    global _warned
    transport = _find_transport(getattr(websocket, "_send", None))
    if transport is None:
        if not _warned:
            _warned = True
            logger.warning("Could not reach WebSocket transport; TCP latency tuning skipped")
        return None

    sock = transport.get_extra_info("socket")
    if sock is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            logger.debug("TCP_NODELAY not applied", exc_info=True)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, TCP_NOTSENT_LOWAT, NOTSENT_LOWAT_BYTES)
        except OSError:
            logger.debug("TCP_NOTSENT_LOWAT not applied", exc_info=True)
    try:
        transport.set_write_buffer_limits(high=WRITE_BUFFER_HIGH)
    except Exception:
        logger.debug("write buffer limits not applied", exc_info=True)
    return transport

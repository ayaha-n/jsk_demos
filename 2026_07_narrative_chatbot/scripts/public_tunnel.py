"""A public HTTPS address for the Web UI: a Cloudflare quick tunnel, or Tailscale Funnel.

``cloudflared tunnel --url http://127.0.0.1:<port>`` needs no account: it
prints a random ``https://<words>.trycloudflare.com`` address that forwards
to that local port for as long as the process runs.  The Web UI gives the
tunnel a port of its own, so it can tell tunnelled requests apart from ones
made on this PC (both come from 127.0.0.1); see ``web_server``.

``cloudflared`` is looked up on PATH, then in the project's ``.tools/``
(gitignored), e.g.::

    curl -fsSL -o .tools/cloudflared \\
      https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
    chmod +x .tools/cloudflared

Quick tunnels are created per source IP address, and a shared address (a
university's NAT) can be refused for a long time (``429 Tunnelstore request
failed``). Tailscale Funnel (``--public-via tailscale``) has no such limit
and a fixed address, ``https://<machine>.<tailnet>.ts.net[:port]``; Funnel
allows the HTTPS ports 443, 8443 and 10000, one per server. It needs the
tailnet's HTTPS certificates and Funnel turned on, and ``tailscale`` usable
without sudo (``sudo tailscale set --operator=$USER`` once); see
docs/web_ui.md.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from collections import deque
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCAL_CLOUDFLARED = PROJECT_ROOT / ".tools" / "cloudflared"
URL_PATTERN = re.compile(rb"https://[a-z0-9-]+\.trycloudflare\.com")
START_TIMEOUT_SEC = 60.0
STOP_TIMEOUT_SEC = 10.0
FUNNEL_PORTS = (443, 8443, 10000)
# Tailscale's admin page for turning something on (Funnel, HTTPS certificates).
TAILSCALE_ADMIN_PATTERN = re.compile(r"https://login\.tailscale\.com/\S+")


def find_cloudflared() -> str | None:
    found = shutil.which("cloudflared")
    if found:
        return found
    return str(LOCAL_CLOUDFLARED) if LOCAL_CLOUDFLARED.is_file() else None


class _Tunnel:
    """A process that publishes a local port while it runs; its output says
    when the public address is up."""

    name = ""

    def __init__(self, executable: str) -> None:
        self.executable = executable
        self.process: asyncio.subprocess.Process | None = None
        self.url: str | None = None
        self._drain: asyncio.Task | None = None

    def command(self, port: int) -> list[str]:
        raise NotImplementedError

    async def prepare(self) -> None:
        """Anything to find out before starting."""

    def address_in(self, line: str) -> str | None:
        """The public address, if this output line says it is up."""
        raise NotImplementedError

    async def start(self, port: int, timeout: float = START_TIMEOUT_SEC) -> str:
        """Start the tunnel and return its public address."""
        await self.prepare()
        self.process = await asyncio.create_subprocess_exec(
            *self.command(port),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            self.url = await asyncio.wait_for(self._read_url(), timeout)
        except asyncio.TimeoutError:
            await self.stop()
            raise RuntimeError(f"{self.name} の公開アドレスが {timeout:.0f} 秒たっても出ませんでした") from None
        except BaseException:
            await self.stop()
            raise
        # It keeps logging; keep its pipe from filling up.
        self._drain = asyncio.create_task(self._discard_output())
        return self.url

    async def _read_url(self) -> str:
        assert self.process is not None and self.process.stdout is not None
        last = deque(maxlen=5)
        while True:
            raw = await self.process.stdout.readline()
            if not raw:
                said = " / ".join(last)
                raise RuntimeError(f"{self.name} が公開アドレスを出す前に終了しました"
                                   + (f"（{said}）" if said else ""))
            line = raw.decode(errors="replace").strip()
            url = self.address_in(line)
            if url:
                return url
            self.check(line)
            if line:
                last.append(line)

    def check(self, line: str) -> None:
        """Give up early on an output line that means it will not come up."""

    async def _discard_output(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        while await self.process.stdout.readline():
            pass

    async def wait(self) -> int | None:
        """Until cloudflared exits (the public address is then gone); its
        exit code."""
        process = self.process
        return None if process is None else await process.wait()

    async def stop(self) -> None:
        """End the tunnel: the public address stops working."""
        process, self.process = self.process, None
        if self._drain is not None:
            self._drain.cancel()
            self._drain = None
        if process is None or process.returncode is not None:
            return
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), STOP_TIMEOUT_SEC)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()


class QuickTunnel(_Tunnel):
    """One ``cloudflared`` quick tunnel to a local port."""

    name = "cloudflared"

    def command(self, port: int) -> list[str]:
        # Some networks (seen on this lab's own Wi-Fi) block the
        # outbound QUIC/UDP cloudflared defaults to; its own
        # connectivity precheck then recommends HTTP/2 but does not
        # actually switch to it, so cloudflared just retries QUIC
        # forever and the tunnel never comes up. Force HTTP/2 instead.
        return [self.executable, "tunnel", "--no-autoupdate", "--protocol", "http2",
                "--url", f"http://127.0.0.1:{port}"]

    def address_in(self, line: str) -> str | None:
        match = URL_PATTERN.search(line.encode())
        return match.group(0).decode() if match else None


def find_tailscale() -> str | None:
    return shutil.which("tailscale")


class TailscaleFunnel(_Tunnel):
    """Tailscale Funnel on one HTTPS port, in the foreground: the address
    is published while the process runs and withdrawn when it ends."""

    name = "Tailscale Funnel"

    def __init__(self, executable: str, https_port: int = 443) -> None:
        super().__init__(executable)
        if https_port not in FUNNEL_PORTS:
            raise ValueError(f"Funnel のポートは {', '.join(map(str, FUNNEL_PORTS))} のどれかです")
        self.https_port = https_port
        self.address: str | None = None

    async def prepare(self) -> None:
        process = await asyncio.create_subprocess_exec(
            self.executable, "status", "--json",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(process.communicate(), STOP_TIMEOUT_SEC)
        try:
            status = json.loads(out)
            host = str(status["Self"]["DNSName"]).rstrip(".")
            running = status.get("BackendState") == "Running"
        except (ValueError, KeyError, TypeError):
            host, running = "", False
        if not host or not running:
            raise RuntimeError("Tailscale につながっていません（tailscale up）"
                               + (f": {err.decode(errors='replace').strip()}" if err.strip() else ""))
        self.address = f"https://{host}" + ("" if self.https_port == 443 else f":{self.https_port}")

    def command(self, port: int) -> list[str]:
        return [self.executable, "funnel", f"--https={self.https_port}", f"http://127.0.0.1:{port}"]

    def address_in(self, line: str) -> str | None:
        # "https://<host>[:port]/" once it is serving.
        if self.address and re.search(rf"{re.escape(self.address)}/?(\s|$)", line):
            return self.address
        return None

    def check(self, line: str) -> None:
        # Funnel or HTTPS not turned on for this machine: tailscale prints
        # the admin page and waits; say so rather than wait for nothing.
        found = TAILSCALE_ADMIN_PATTERN.search(line)
        if found:
            raise RuntimeError(f"Tailscale の管理画面で有効にしてください: {found.group(0)}")
        if "access denied" in line.lower() or "operator" in line.lower():
            raise RuntimeError(f"tailscale を sudo なしで使えません（sudo tailscale set --operator=$USER）: {line}")

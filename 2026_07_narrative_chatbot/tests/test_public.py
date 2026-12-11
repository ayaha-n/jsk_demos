"""--public: the tunnel, and what tunnelled requests may reach.

A stand-in script plays cloudflared, so nothing is ever published.
"""

import asyncio
import json
import os
import socket
import stat
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

import aiohttp

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

import public_tunnel
import web_server
from test_web_server import FakeSession

FAKE_URL = "https://quiet-forest-path.trycloudflare.com"


def fake_cloudflared(directory: Path, *, print_url: bool = True, lifetime: str = "300") -> str:
    """A cloudflared that logs a quick-tunnel address and waits, recording
    the port it was pointed at."""
    script = directory / "cloudflared"
    lines = [
        "#!/bin/sh",
        f'echo "$@" > "{directory}/args"',
        'echo "INF Requesting new quick Tunnel" >&2',
    ]
    if print_url:
        lines.append(f'echo "INF |  {FAKE_URL}  |" >&2')
        # exec keeps the pid, so the recorded one is the process to end.
        lines.append(f'echo $$ > "{directory}/pid"')
        lines.append(f"exec sleep {lifetime}")
    script.write_text("\n".join(lines) + "\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


class QuickTunnelTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_reads_the_address_and_stop_ends_the_process(self):
        with tempfile.TemporaryDirectory() as directory:
            tunnel = public_tunnel.QuickTunnel(fake_cloudflared(Path(directory)))
            self.assertEqual(await tunnel.start(4321), FAKE_URL)
            process = tunnel.process
            self.assertIn("--url http://127.0.0.1:4321", (Path(directory) / "args").read_text())
            await tunnel.stop()
            self.assertIsNotNone(process.returncode)
            await tunnel.stop()  # idempotent

    async def test_cloudflared_exiting_without_an_address_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            tunnel = public_tunnel.QuickTunnel(fake_cloudflared(Path(directory), print_url=False))
            with self.assertRaises(RuntimeError):
                await tunnel.start(4321)


FUNNEL_HOST = "pc-1.tail0000.ts.net"


def fake_tailscale(directory: Path, *, funnel: str = "serve", running: bool = True) -> str:
    """A tailscale whose status names this machine and whose funnel either
    serves (prints the address and waits), asks for Funnel to be turned on,
    or exits refusing."""
    script = directory / "tailscale"
    state = "Running" if running else "Stopped"
    status = json.dumps({"BackendState": state, "Self": {"DNSName": FUNNEL_HOST + "."}})
    body = {
        "serve": ['echo "Available on the internet:"', 'echo ""', 'echo "https://$ADDR/"',
                  'echo "|-- proxy $3"', 'echo $$ > "$DIR/pid"', "exec sleep 300"],
        "enable": ['echo "Funnel is not enabled on your tailnet."',
                   'echo "To enable, visit:"', 'echo "  https://login.tailscale.com/f/funnel?node=abc"',
                   "exec sleep 300"],
        "denied": ['echo "Access denied: serve config denied" >&2', "exit 1"],
    }[funnel]
    lines = [
        "#!/bin/sh",
        f'DIR="{directory}"',
        f"if [ \"$1\" = status ]; then echo '{status}'; exit 0; fi",
        'echo "$@" > "$DIR/args"',
        'PORT=${2#--https=}',
        f'if [ "$PORT" = 443 ]; then ADDR={FUNNEL_HOST}; else ADDR={FUNNEL_HOST}:$PORT; fi',
        *body,
    ]
    script.write_text("\n".join(lines) + "\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


class TailscaleFunnelTests(unittest.IsolatedAsyncioTestCase):
    async def test_serves_the_machines_fixed_address_on_the_chosen_port(self):
        with tempfile.TemporaryDirectory() as directory:
            for port, address in ((443, f"https://{FUNNEL_HOST}"), (8443, f"https://{FUNNEL_HOST}:8443")):
                tunnel = public_tunnel.TailscaleFunnel(fake_tailscale(Path(directory)), port)
                self.assertEqual(await tunnel.start(4321), address)
                self.assertEqual((Path(directory) / "args").read_text().split(),
                                 ["funnel", f"--https={port}", "http://127.0.0.1:4321"])
                process = tunnel.process
                await tunnel.stop()
                self.assertIsNotNone(process.returncode)

    async def test_funnel_not_turned_on_says_where_to_turn_it_on(self):
        with tempfile.TemporaryDirectory() as directory:
            tunnel = public_tunnel.TailscaleFunnel(fake_tailscale(Path(directory), funnel="enable"))
            with self.assertRaises(RuntimeError) as raised:
                await tunnel.start(4321, timeout=10)
            self.assertIn("https://login.tailscale.com/f/funnel?node=abc", str(raised.exception))
            self.assertIsNone(tunnel.process)

    async def test_exiting_early_reports_what_it_said(self):
        with tempfile.TemporaryDirectory() as directory:
            tunnel = public_tunnel.TailscaleFunnel(fake_tailscale(Path(directory), funnel="denied"))
            with self.assertRaises(RuntimeError) as raised:
                await tunnel.start(4321, timeout=10)
            self.assertIn("serve config denied", str(raised.exception))

    async def test_not_connected_to_tailscale_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            tunnel = public_tunnel.TailscaleFunnel(fake_tailscale(Path(directory), running=False))
            with self.assertRaises(RuntimeError):
                await tunnel.start(4321, timeout=10)
            self.assertFalse((Path(directory) / "args").exists())

    def test_only_funnels_ports(self):
        with self.assertRaises(ValueError):
            public_tunnel.TailscaleFunnel("tailscale", 8080)

    def test_each_scenario_has_its_own_port_unless_given(self):
        def tunnel(*argv):
            args = web_server.parse_args(["--public", "--public-via", "tailscale", *argv])
            with unittest.mock.patch.object(public_tunnel, "find_tailscale", return_value="tailscale"):
                return web_server.public_tunnel_for(args)

        ports = {scenario: tunnel("--scenario", scenario).https_port
                 for scenario in web_server.FUNNEL_PORT_BY_SCENARIO}
        self.assertEqual(len(set(ports.values())), len(ports))
        self.assertEqual(tunnel("--scenario", "footprints", "--funnel-port", "10000").https_port, 10000)
        args = web_server.parse_args(["--public"])
        with unittest.mock.patch.object(public_tunnel, "find_cloudflared", return_value="cloudflared"):
            self.assertIsInstance(web_server.public_tunnel_for(args), public_tunnel.QuickTunnel)


class TunnelDyingTests(unittest.IsolatedAsyncioTestCase):
    async def test_server_stops_with_an_error_when_the_tunnel_ends(self):
        with tempfile.TemporaryDirectory() as directory:
            app = web_server.create_app(FakeSession, access_token="key")
            port = free_port()
            serving = web_server.serve_public(
                app, "127.0.0.1", port, fake_cloudflared(Path(directory), lifetime="0.5"), "/"
            )
            with self.assertRaises(RuntimeError) as raised:
                await asyncio.wait_for(serving, 20)
            self.assertIn("公開トンネル", str(raised.exception))
            # The server is down too, not left serving unpublished.
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", port), timeout=1).close()


class ViaTunnelTests(unittest.TestCase):
    def request(self, local_port: int, public_port: int | None):
        app = {} if public_port is None else {web_server.PUBLIC_PORT_KEY: public_port}
        transport = SimpleNamespace(get_extra_info=lambda key: ("127.0.0.1", local_port))
        return SimpleNamespace(app=app, transport=transport, remote="127.0.0.1")

    def test_told_apart_by_the_port_not_the_peer(self):
        self.assertTrue(web_server._via_public_tunnel(self.request(5555, 5555)))
        self.assertFalse(web_server._is_local_request(self.request(5555, 5555)))
        self.assertFalse(web_server._via_public_tunnel(self.request(8080, 5555)))
        self.assertTrue(web_server._is_local_request(self.request(8080, 5555)))
        self.assertTrue(web_server._is_local_request(self.request(8080, None)))


class AccessKeyTests(unittest.TestCase):
    def test_public_without_a_token_gets_a_fresh_random_key(self):
        first = web_server.resolve_access_token("", public=True)
        second = web_server.resolve_access_token("", public=True)
        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(first), 32)

    def test_a_configured_token_is_used_as_is(self):
        self.assertEqual(web_server.resolve_access_token("mine", public=True), "mine")

    def test_normal_launch_is_unchanged(self):
        self.assertEqual(web_server.resolve_access_token("", public=False), "")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class ServePublicTests(unittest.IsolatedAsyncioTestCase):
    """The real serve_public, with the stand-in cloudflared."""

    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.log_dir = root / "logs"
        self.log_dir.mkdir()
        (self.log_dir / "session_past.jsonl").write_text(json.dumps({
            "scenario": "eeyore_birthday", "source": "participant",
            "user_action": "ないしょ", "bot_response": "うん。", "interaction_mode": "narrative",
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        self.tablet = object()

        def factory(session_id: str) -> FakeSession:
            session = FakeSession(session_id)
            session.log_path = self.log_dir / f"session_x_{session_id[:8]}.jsonl"
            session.scenario = SimpleNamespace(key="eeyore_birthday")
            return session

        self.app = web_server.create_app(
            factory, log_dir=self.log_dir, access_token="key", local_output_listeners=[self.tablet]
        )
        self.port = free_port()
        self.server = asyncio.create_task(web_server.serve_public(
            self.app, "127.0.0.1", self.port, fake_cloudflared(root), "/?token=key"
        ))
        for _ in range(100):
            if web_server.PUBLIC_PORT_KEY in self.app and (root / "args").exists():
                break
            await asyncio.sleep(0.05)
        self.public_port = self.app[web_server.PUBLIC_PORT_KEY]
        self.http = aiohttp.ClientSession(headers={web_server.TOKEN_HEADER: "key"})

    async def asyncTearDown(self):
        await self.http.close()
        self.server.cancel()
        try:
            await self.server
        except asyncio.CancelledError:
            pass
        self.directory.cleanup()

    async def get(self, port: int, path: str):
        async with self.http.get(f"http://127.0.0.1:{port}{path}") as response:
            return response.status, await response.read()

    async def test_tunnel_gets_its_own_port(self):
        args = (Path(self.directory.name) / "args").read_text()
        self.assertIn(f"--url http://127.0.0.1:{self.public_port}", args)
        self.assertNotEqual(self.public_port, self.port)

    async def test_past_logs_are_refused_through_the_tunnel_only(self):
        for path in ("/api/logs", "/api/logs/session_past.jsonl",
                     "/api/logs/session_past.jsonl/storybook",
                     "/api/logs/session_past.jsonl/storybook.pdf"):
            self.assertEqual((await self.get(self.public_port, path))[0], 403, path)
        self.assertEqual((await self.get(self.port, "/api/logs"))[0], 200)

    async def test_page_through_the_tunnel_hides_the_past_log_viewer(self):
        _, body = await self.get(self.public_port, "/")
        self.assertIn(b".local-only-feature { display: none", body)
        _, body = await self.get(self.port, "/")
        self.assertNotIn(b".local-only-feature { display: none", body)

    async def test_tunnelled_session_has_its_own_book_but_not_the_tablet(self):
        async with self.http.post(f"http://127.0.0.1:{self.public_port}/api/sessions") as response:
            session_id = (await response.json())["session_id"]
        entry = self.app[web_server.REGISTRY_KEY].get(session_id)
        self.assertEqual(getattr(entry.session, "output_listeners", ()), ())
        status, _ = await self.get(self.public_port, f"/api/sessions/{session_id}/storybook")
        self.assertEqual(status, 200)
        async with self.http.post(f"http://127.0.0.1:{self.port}/api/sessions") as response:
            local_id = (await response.json())["session_id"]
        local = self.app[web_server.REGISTRY_KEY].get(local_id)
        self.assertEqual(local.session.output_listeners, (self.tablet,))

    async def test_key_is_still_required_through_the_tunnel(self):
        async with aiohttp.ClientSession() as anonymous:
            async with anonymous.post(f"http://127.0.0.1:{self.public_port}/api/sessions") as response:
                self.assertEqual(response.status, 401)

    async def test_stopping_the_server_ends_the_tunnel(self):
        pid_file = Path(self.directory.name) / "pid"
        for _ in range(50):
            if pid_file.exists() and pid_file.read_text().strip():
                break
            await asyncio.sleep(0.05)
        pid = pid_file.read_text().strip()
        self.assertTrue(os.path.exists(f"/proc/{pid}"))
        self.server.cancel()
        try:
            await self.server
        except asyncio.CancelledError:
            pass
        for _ in range(50):
            if not os.path.exists(f"/proc/{pid}"):
                break
            await asyncio.sleep(0.05)
        self.assertFalse(os.path.exists(f"/proc/{pid}"))
        with self.assertRaises(aiohttp.ClientError):
            await self.get(self.public_port, "/")


if __name__ == "__main__":
    unittest.main()

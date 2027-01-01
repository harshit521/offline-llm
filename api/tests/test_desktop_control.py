"""Tests for desktop process control, parent watchdog, and entrypoint config."""

from __future__ import annotations

import asyncio
import os
import signal
import unittest
from unittest.mock import patch

import support  # noqa: F401  (sets up env before app imports)

import desktop_control  # noqa: E402
import desktop_entry  # noqa: E402


class _FakeServer:
    def __init__(self) -> None:
        self.should_exit = False


class DesktopControlTests(unittest.TestCase):
    def tearDown(self) -> None:
        desktop_control.bind_server(None)

    def test_request_shutdown_marks_bound_server(self) -> None:
        server = _FakeServer()
        desktop_control.bind_server(server)
        desktop_control.request_shutdown()
        self.assertTrue(server.should_exit)

    def test_request_shutdown_without_server_signals_self(self) -> None:
        desktop_control.bind_server(None)
        with patch.object(desktop_control.os, "kill") as kill:
            desktop_control.request_shutdown()
        kill.assert_called_once_with(os.getpid(), signal.SIGTERM)

    def test_pid_alive_uses_real_process_lookup(self) -> None:
        self.assertTrue(desktop_control._pid_alive(os.getpid()))
        self.assertFalse(desktop_control._pid_alive(0))
        self.assertFalse(desktop_control._pid_alive(-5))
        with patch.object(desktop_control.os, "kill", side_effect=ProcessLookupError):
            self.assertFalse(desktop_control._pid_alive(999999))
        with patch.object(desktop_control.os, "kill", side_effect=PermissionError):
            self.assertTrue(desktop_control._pid_alive(999999))

    def test_watch_parent_ignores_missing_invalid_or_self_pid(self) -> None:
        async def scenario(env_value: str):
            server = _FakeServer()
            with patch.dict(os.environ, {"OFFLINE_LLM_PARENT_PID": env_value}):
                try:
                    await asyncio.wait_for(
                        desktop_control.watch_parent(server, interval=0.01),
                        timeout=0.5,
                    )
                except asyncio.TimeoutError:
                    self.fail("watch_parent should have returned immediately")
            return server

        for value in ("", "not-a-number", "0", "1", str(os.getpid())):
            server = asyncio.run(scenario(value))
            self.assertFalse(server.should_exit, value)

    def test_watch_parent_stops_server_when_parent_disappears(self) -> None:
        async def scenario():
            server = _FakeServer()
            with (
                patch.dict(os.environ, {"OFFLINE_LLM_PARENT_PID": "424242"}),
                patch.object(desktop_control, "_pid_alive", return_value=False),
            ):
                await asyncio.wait_for(
                    desktop_control.watch_parent(server, interval=0.01),
                    timeout=1,
                )
            return server

        server = asyncio.run(scenario())
        self.assertTrue(server.should_exit)

    def test_parent_pid_from_env_and_summary(self) -> None:
        with patch.dict(os.environ, {"OFFLINE_LLM_PARENT_PID": "1234"}):
            self.assertEqual(desktop_control.parent_pid_from_env(), 1234)
        with patch.dict(os.environ, {"OFFLINE_LLM_PARENT_PID": "nope"}):
            self.assertIsNone(desktop_control.parent_pid_from_env())
        with patch.dict(os.environ, {"OFFLINE_LLM_PARENT_PID": ""}):
            self.assertIsNone(desktop_control.parent_pid_from_env())
        self.assertIn("/", desktop_control.platform_summary())


class DesktopEntryTests(unittest.TestCase):
    def test_port_parsing_rejects_invalid_and_out_of_range(self) -> None:
        with patch.dict(os.environ, {"OFFLINE_LLM_API_PORT": "12345"}):
            self.assertEqual(desktop_entry._port(), 12345)
        with patch.dict(os.environ, {"OFFLINE_LLM_API_PORT": ""}):
            self.assertEqual(desktop_entry._port(), 8000)
        for value in ("abc", "0", "70000", "-1"):
            with patch.dict(os.environ, {"OFFLINE_LLM_API_PORT": value}):
                with self.assertRaises(SystemExit):
                    desktop_entry._port()


if __name__ == "__main__":
    unittest.main()

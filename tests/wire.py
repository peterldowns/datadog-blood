"""End-to-end check of the compiled example against loopback sockets.

Requires Python 3.10+, msgpack and Blood on PATH. Never uses credentials.
"""

import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
from http.client import parse_headers
from pathlib import Path

import msgpack

ROOT = Path(__file__).resolve().parents[1]
SERVICE = "bloodlang-sdk-smoke"
ENV = "bloodlang-sdk-sandbox"


class AgentWireTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(build.cleanup)
        cls.binary = Path(build.name) / "smoke"
        subprocess.run(
            ["blood", "build", "--dev", "example.main", "-o", cls.binary],
            cwd=ROOT,
            check=True,
        )

    def exchange(self, response, *, stall=False):
        with socket.socket() as http, socket.socket(type=socket.SOCK_DGRAM) as udp:
            for sock in (http, udp):
                sock.bind(("127.0.0.1", 0))
                sock.settimeout(5)
            http.listen(1)
            env = {k: v for k, v in os.environ.items() if not k.startswith("DD_")}
            env["DD_DOGSTATSD_PORT"] = str(udp.getsockname()[1])
            env["DD_TRACE_AGENT_PORT"] = str(http.getsockname()[1])
            with subprocess.Popen(
                [self.binary], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            ) as proc:
                try:
                    conn, _ = http.accept()
                    with conn, conn.makefile("rb") as request:
                        conn.settimeout(4)
                        self.assertEqual(request.readline(), b"POST /v0.4/traces HTTP/1.1\r\n")
                        headers = parse_headers(request)
                        body = request.read(int(headers["Content-Length"]))
                        for part in response:
                            conn.sendall(part)
                            if len(response) > 1:
                                time.sleep(0.01)
                        if not stall:
                            conn.shutdown(socket.SHUT_WR)
                        stdout, stderr = proc.communicate(timeout=4)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                packets = []
                while True:
                    packets.extend(udp.recv(65535).decode().splitlines())
                    if packets[-1].startswith("_e{"):
                        break
                return proc.returncode, json.loads(stdout), headers, body, packets, stderr

    def test_two_trace_chunks_cross_signal_correlation(self):
        code, log, headers, body, packets, stderr = self.exchange(
            [b"HTTP/1.", b"1 200 OK\r\nContent-Length: 2\r\n\r", b"\n{}"]
        )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(headers["Datadog-Meta-Lang"], "blood")
        self.assertEqual(headers["Content-Type"], "application/msgpack")
        self.assertEqual(headers["X-Datadog-Trace-Count"], "2")
        self.assertNotIn("DD-API-KEY", headers)
        (root, db, rpc), (worker,) = msgpack.unpackb(body, raw=False)
        self.assertEqual(root["parent_id"], 0)
        self.assertEqual(db["parent_id"], root["span_id"])
        self.assertEqual(rpc["parent_id"], root["span_id"])
        self.assertEqual(worker["parent_id"], rpc["span_id"])
        self.assertEqual(worker["span_links"][0]["span_id"], db["span_id"])
        self.assertEqual(root["span_events"][0]["name"], "basket.loaded")
        self.assertEqual(root["resource"], "GET /basket")
        self.assertEqual(db["metrics"]["db.row_count"], 1.0)
        for span in (root, db, rpc, worker):
            self.assertEqual(span["trace_id"], root["trace_id"])
            self.assertGreater(span["start"], 0)
            self.assertGreaterEqual(span["duration"], 0)
            self.assertEqual(span["service"], SERVICE)
            self.assertEqual(span["meta"]["env"], ENV)
            self.assertEqual(span["meta"]["source"], SERVICE)
        trace_id = root["meta"]["_dd.p.tid"] + format(root["trace_id"], "016x")
        self.assertEqual(log["dd.trace_id"], trace_id)
        self.assertEqual(log["dd.span_id"], str(root["span_id"]))
        self.assertEqual(log["ddsource"], SERVICE)
        self.assertEqual(log["env"], ENV)
        self.assertEqual(log["attributes"]["rows"], 1)
        for packet in packets:
            self.assertIn("env:" + ENV, packet)
            self.assertIn("source:" + SERVICE, packet)
        self.assertTrue(packets[0].startswith("bloodlang_sdk_smoke.requests:1|c|#"))
        self.assertIn("|ms|#", packets[1])
        self.assertTrue(packets[-2].startswith("_sc|bloodlang_sdk_smoke.ready|0|#"))
        self.assertIn("|s:" + SERVICE + "|t:success", packets[-1])

    def test_non_success_and_malformed_responses_fail(self):
        for response in (
            b"HTTP/1.1 429 Too Many Requests\r\n\r\n",
            b"HTTP/1.1 503 Unavailable\r\n\r\n",
            b"HTTP/1.1 307 Temporary Redirect\r\nLocation: /ignored\r\n\r\n",
            b"HTTP/1.1 200 OK\r\n",
            b"HTTP/1.1 200 OK\r\nX-Large: " + b"x" * 16384 + b"\r\n\r\n",
        ):
            with self.subTest(response=response[:32]):
                self.assertNotEqual(self.exchange([response])[0], 0)

    def test_stalled_peer_cannot_block_exit(self):
        self.assertNotEqual(self.exchange([], stall=True)[0], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

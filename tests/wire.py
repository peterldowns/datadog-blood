"""End-to-end check of the compiled example against loopback sockets.

Requires Python 3.10+, msgpack and Blood on PATH. Never uses credentials.
"""

import json
import os
import select
import socket
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, parse_headers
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


class WebTraceWireTest(unittest.TestCase):
    def test_scoped_tracing_and_metrics_for_sqlite_requests(self):
        with (
            tempfile.TemporaryDirectory() as build,
            socket.socket() as agent,
            socket.socket(type=socket.SOCK_DGRAM) as metrics,
        ):
            binary = Path(build) / "web"
            subprocess.run(
                ["blood", "build", "--dev", "example.web.main", "-o", binary],
                cwd=ROOT,
                check=True,
            )
            agent.bind(("127.0.0.1", 0))
            agent.listen()
            agent.settimeout(5)
            metrics.bind(("127.0.0.1", 0))
            metrics.settimeout(5)
            env = {k: v for k, v in os.environ.items() if not k.startswith("DD_")}
            env["BLOOD_WEB_PORT"] = "0"
            env["DD_TRACE_AGENT_PORT"] = str(agent.getsockname()[1])
            env["DD_DOGSTATSD_PORT"] = str(metrics.getsockname()[1])
            with subprocess.Popen([binary], stderr=subprocess.PIPE, env=env) as proc:
                try:
                    ready, _, _ = select.select([proc.stderr], [], [], 5)
                    self.assertTrue(ready, "web example did not report its port")
                    startup = proc.stderr.readline().decode().strip()
                    self.assertRegex(startup, r"^Blood web example at http://127\.0\.0\.1:\d+$")
                    port = int(startup.rsplit(":", 1)[1])
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        trace_id = "000000000000007b00000000000001c8"
                        known = pool.submit(self.request, port, "/items/notebook?ignored=1", trace_id)
                        (root, child, query), = self.receive(agent, 200)
                        status, header, body = known.result(timeout=5)
                        self.assertEqual((status, header), (200, trace_id))
                        self.assertEqual(json.loads(body)["name"], "Pocket notebook")
                        self.assertEqual(root["resource"], "GET /items/{sku}")
                        self.assertEqual(root["parent_id"], 0x789)
                        self.assertEqual(root["trace_id"], 0x1C8)
                        self.assertEqual(root["meta"]["http.status_code"], "200")
                        self.assertEqual(child["parent_id"], root["span_id"])
                        self.assertEqual(child["trace_id"], root["trace_id"])
                        self.assertEqual(child["name"], "catalog.lookup")
                        self.assertEqual(child["meta"]["catalog.category"], "stationery")
                        self.assertEqual(child["meta"]["catalog.backend"], "sqlite")
                        self.assertEqual(child["meta"]["catalog.result"], "hit")
                        self.assertEqual(query["parent_id"], child["span_id"])
                        self.assertEqual(query["trace_id"], root["trace_id"])
                        self.assertEqual(root["meta"]["_dd.p.tid"], "000000000000007b")
                        self.assertEqual(query["name"], "sqlite.query")
                        self.assertEqual(query["type"], "sql")
                        self.assertEqual(
                            query["resource"], "SELECT sku, name, category FROM items WHERE sku = ?"
                        )
                        self.assertEqual(query["meta"]["db.system"], "sqlite")
                        self.assertEqual(query["meta"]["db.operation"], "query")
                        self.assertEqual(
                            metrics.recv(4096),
                            b"web.requests:1|c|#service:blood-web-example,env:bloodlang-sdk-sandbox,"
                            b"source:blood,method:GET,route:/items/{sku},status:200",
                        )

                        missing = pool.submit(self.request, port, "/items/unknown")
                        (root, child, query), = self.receive(agent, 503)
                        status, header, _ = missing.result(timeout=5)
                        self.assertEqual((status, header), (404, None))
                        self.assertEqual(root["meta"]["http.status_code"], "404")
                        self.assertEqual(child["meta"]["catalog.result"], "miss")
                        self.assertEqual(query["parent_id"], child["span_id"])
                        self.assertEqual(query["error"], 0)
                        self.assertIn(b"route:/items/{sku},status:404", metrics.recv(4096))

                        # The next successful flush retries the whole failed request.
                        health = pool.submit(self.request, port, "/health")
                        (retried_root, retried_child, retried_query), (health_root,) = self.receive(agent, 200)
                        self.assertEqual((retried_root, retried_child, retried_query), (root, child, query))
                        self.assertEqual(health_root["resource"], "GET /health")
                        code, header, body = health.result(timeout=5)
                        self.assertEqual((code, body), (200, b"ok\n"))
                        self.assertIsNotNone(header)
                        self.assertIn(b"route:/health,status:200", metrics.recv(4096))
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()

    @staticmethod
    def request(port, route, trace_id=None):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"traceparent": f"00-{trace_id}-0000000000000789-01"} if trace_id else {}
        try:
            conn.request("GET", route, headers=headers)
            response = conn.getresponse()
            return response.status, response.getheader("x-trace-id"), response.read()
        finally:
            conn.close()

    def receive(self, agent, status):
        conn, _ = agent.accept()
        with conn, conn.makefile("rb") as request:
            conn.settimeout(5)
            self.assertEqual(request.readline(), b"POST /v0.4/traces HTTP/1.1\r\n")
            headers = parse_headers(request)
            body = request.read(int(headers["Content-Length"]))
            conn.sendall(f"HTTP/1.1 {status} Result\r\nContent-Length: 0\r\n\r\n".encode())
        return msgpack.unpackb(body, raw=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)

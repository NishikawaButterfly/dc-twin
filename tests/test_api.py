from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from dc_twin.canonical import loads_strict, sha256_json
from tests.test_replay import written_with

HAS_API = importlib.util.find_spec("fastapi") is not None

if HAS_API:
    from fastapi.testclient import TestClient
    from starlette.routing import Mount, Route

    from dc_twin.api import app
    from dc_twin.storage import MemoryRunStore
    from dc_twin.version import ENGINE_VERSION


@unittest.skipUnless(HAS_API, "FastAPI test dependencies are not installed")
class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)

    def test_run_whose_id_another_computation_holds_is_refused(self) -> None:
        run = "/api/v1/reference-scenarios/REF-DC-2N-HEALTHY/runs"
        result = self.client.post(run).json()
        earlier = result | {"computation_hash": "0" * 64}
        app.state.store = MemoryRunStore()
        app.state.store.save_run(earlier, snapshot={}, scenario={})

        refused = self.client.post(run)

        self.assertEqual(refused.status_code, 500)
        self.assertEqual(refused.headers["content-type"], "application/problem+json")
        self.assertEqual(refused.json()["error_code"], "storage.run_id_collision")
        self.assertEqual(self.client.get(f"/api/v1/runs/{result['run_id']}").json(), earlier)

    def test_health_catalog_run_get_replay_and_csv(self) -> None:
        live = self.client.get("/health/live")
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live.headers["x-content-type-options"], "nosniff")
        self.assertNotIn("access-control-allow-origin", live.headers)
        self.assertEqual(self.client.get("/health/ready").status_code, 200)

        catalog = self.client.get("/api/v1/reference-scenarios")
        self.assertEqual(catalog.status_code, 200)
        scenarios = catalog.json()["scenarios"]
        self.assertEqual(
            [item["scenario_id"] for item in scenarios],
            [
                "REF-DC-2N-001",
                "REF-DC-2N-GEN-SUCCESS",
                "REF-DC-2N-HEALTHY",
                "REF-DC-N-001",
                "REF-DC-NP1-001",
            ],
        )
        scenario_id = next(
            item["scenario_id"] for item in scenarios if item["scenario_id"] == "REF-DC-2N-001"
        )
        run = self.client.post(f"/api/v1/reference-scenarios/{scenario_id}/runs")
        self.assertEqual(run.status_code, 200)
        result = run.json()
        run_id = result["run_id"]
        self.assertEqual(self.client.get(f"/api/v1/runs/{run_id}").json(), result)
        replay = self.client.post(f"/api/v1/runs/{run_id}/replay")
        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.json()["matches"])
        self.assertEqual(replay.json()["verdict"], "reproduced")
        export = self.client.get(f"/api/v1/runs/{run_id}/telemetry.csv")
        self.assertEqual(export.status_code, 200)
        self.assertTrue(export.text.startswith("sequence,time_ms,component_id"))
        self.assertIn("attachment", export.headers["content-disposition"])

    def test_catalog_has_the_design_of_each_reference_run(self) -> None:
        catalog = self.client.get("/api/v1/reference-scenarios").json()
        self.assertIn("designs", catalog)
        for scenario in catalog["scenarios"]:
            scenario_id = scenario["scenario_id"]
            with self.subTest(scenario=scenario_id):
                run = self.client.post(f"/api/v1/reference-scenarios/{scenario_id}/runs")
                self.assertEqual(run.status_code, 200)
                snapshot_hash = run.json()["snapshot_hash"]
                self.assertIn(snapshot_hash, catalog["designs"])
                self.assertEqual(sha256_json(catalog["designs"][snapshot_hash]), snapshot_hash)

    def test_catalog_has_each_design_once_in_the_order_of_their_ids(self) -> None:
        # This refuses a key that is there twice, where response.json() keeps the last one.
        catalog = loads_strict(self.client.get("/api/v1/reference-scenarios").text)
        self.assertIn("designs", catalog)
        designs = catalog["designs"]
        self.assertEqual(
            [design["snapshot_id"] for design in designs.values()],
            ["reference-2n", "reference-n", "reference-n-plus-1"],
        )
        held = app.state.catalog.snapshots
        self.assertEqual(
            list(designs.items()),
            [(held[name].snapshot.source_hash, held[name].raw) for name in sorted(held)],
        )

    def test_catalog_keeps_its_other_members(self) -> None:
        expected = {
            "engine_version": ENGINE_VERSION,
            "data_classification": "synthetic",
            "disclaimer": (
                "Deterministic active-power capacity simulation; not AC power flow, "
                "protection, safety, control, or certification."
            ),
            "scenarios": [
                {
                    "scenario_id": "REF-DC-2N-001",
                    "label": (
                        "PDU B maintenance, utility A loss, generator failure, "
                        "and path B restoration"
                    ),
                    "description": (
                        "Composite maintenance, utility loss, generator-start failure, "
                        "UPS depletion, and service restoration."
                    ),
                    "modeled_redundancy": "event_dependent",
                    "horizon_ms": 600000,
                    "event_count": 6,
                    "data_classification": "synthetic",
                },
                {
                    "scenario_id": "REF-DC-2N-GEN-SUCCESS",
                    "label": (
                        "PDU B maintenance with utility A loss and successful generator A transfer"
                    ),
                    "description": (
                        "Planned path maintenance followed by utility loss, UPS bridge, "
                        "and successful generator start."
                    ),
                    "modeled_redundancy": "event_dependent",
                    "horizon_ms": 600000,
                    "event_count": 5,
                    "data_classification": "synthetic",
                },
                {
                    "scenario_id": "REF-DC-2N-HEALTHY",
                    "label": "Healthy 2N reference operation",
                    "description": (
                        "Healthy two-path reference operation with no injected events."
                    ),
                    "modeled_redundancy": "two_n",
                    "horizon_ms": 600000,
                    "event_count": 0,
                    "data_classification": "synthetic",
                },
                {
                    "scenario_id": "REF-DC-N-001",
                    "label": (
                        "Utility N loss, UPS ride-through to depletion, and utility restoration"
                    ),
                    "description": (
                        "Single-path utility loss, UPS ride-through to depletion, "
                        "and utility restoration."
                    ),
                    "modeled_redundancy": "event_dependent",
                    "horizon_ms": 600000,
                    "event_count": 2,
                    "data_classification": "synthetic",
                },
                {
                    "scenario_id": "REF-DC-NP1-001",
                    "label": (
                        "UPS R2 failure with immediate reserve pickup and delayed "
                        "reserve input closure"
                    ),
                    "description": (
                        "Single UPS failure absorbed by the reserve UPS with a bounded "
                        "battery bridge."
                    ),
                    "modeled_redundancy": "event_dependent",
                    "horizon_ms": 600000,
                    "event_count": 3,
                    "data_classification": "synthetic",
                },
            ],
        }
        answer = self.client.get("/api/v1/reference-scenarios")
        catalog = answer.json()
        catalog.pop("designs", None)
        self.assertEqual(catalog, expected)
        # The new member comes last: every byte before it is as it was.
        before = json.dumps(expected, ensure_ascii=False, separators=(",", ":")).removesuffix("}")
        self.assertEqual(answer.text[: len(before)], before)

    def test_replay_of_a_run_of_an_earlier_engine_says_so(self) -> None:
        run = "/api/v1/reference-scenarios/REF-DC-2N-HEALTHY/runs"
        result = self.client.post(run).json()
        stored = written_with(result, engine_version="1.0.0")
        app.state.store.save_run(stored, snapshot={}, scenario={})

        replay = self.client.post(f"/api/v1/runs/{stored['run_id']}/replay")

        self.assertEqual(replay.status_code, 200)
        self.assertEqual(
            replay.json(),
            {
                "run_id": stored["run_id"],
                "verdict": "engine_version_differs",
                "matches": False,
                "content_identical": True,
                "differences": {
                    "engine_version": {"expected": "1.0.0", "actual": result["engine_version"]}
                },
                "expected_computation_hash": stored["computation_hash"],
                "actual_computation_hash": result["computation_hash"],
                "replay_run_id": result["run_id"],
            },
        )

    def test_problem_details_do_not_expose_stack_traces(self) -> None:
        response = self.client.post("/api/v1/reference-scenarios/not-available/runs")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.headers["content-type"], "application/problem+json")
        body = response.json()
        self.assertEqual(body["error_code"], "reference.scenario_not_found")
        self.assertIn("request_id", body)
        self.assertNotIn("traceback", str(body).lower())

    def test_request_that_no_route_takes_is_answered_like_the_other_errors(self) -> None:
        run = "/api/v1/runs/run-0000000000000000"
        for method, path, status, allow in (
            ("GET", f"{run}/replay", 405, "POST"),
            ("GET", "/api/v1/reference-scenarios/REF-DC-2N-001/runs", 405, "POST"),
            ("DELETE", run, 405, "GET, HEAD"),
            ("PUT", f"{run}/telemetry.csv", 405, "GET, HEAD"),
            ("POST", "/health/live", 405, "GET, HEAD"),
            ("POST", "/", 405, "GET, HEAD"),
            ("POST", "/api/docs", 405, "GET, HEAD"),
            ("POST", "/app.js", 405, "GET, HEAD"),
            ("GET", "/api/v1/nothing", 404, None),
            ("POST", "/api/v1/nothing", 404, None),
            ("GET", "/nothing.html", 404, None),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path)

                self.assertEqual(response.status_code, status)
                self.assertEqual(response.headers["content-type"], "application/problem+json")
                self.assertEqual(response.headers["x-content-type-options"], "nosniff")
                self.assertEqual(response.headers.get("allow"), allow)
                body = response.json()
                code = {404: "api.route_not_found", 405: "api.method_not_allowed"}[status]
                self.assertEqual((body["status"], body["error_code"]), (status, code))
                if status == 405:
                    self.assertEqual(body["detail"], f"This path takes {allow} and not {method}.")
                self.assertEqual(body["instance"], path)
                self.assertEqual(body["request_id"], response.headers["x-request-id"])

    def test_static_interface_is_served(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        # The page takes its sentences from the language file, by the name of each entry.
        self.assertIn('data-i18n="header.brand.name"', response.text)
        sentences = self.client.get("/locales/en.json").json()
        self.assertEqual(sentences["header.brand.name"], "Electrical Simulator")

    def test_page_explains_its_drawing_and_has_a_note_for_a_missing_design(self) -> None:
        page = self.client.get("/").text
        sentences = self.client.get("/locales/en.json").json()
        for entry in ("topology.note.lines", "topology.no_design"):
            with self.subTest(entry=entry):
                self.assertIn(f'data-i18n="{entry}"', page)
                self.assertIn(entry, sentences)
        # The note of the fixed drawing that the page had before.
        self.assertNotIn("topology.note.layout", page)
        self.assertNotIn("topology.note.layout", sentences)

    def test_static_assets_carry_executable_media_types(self) -> None:
        # Every response is nosniff, so a text/plain guess (seen on Windows,
        # where mimetypes reads the registry) makes the browser refuse app.js.
        script = self.client.get("/app.js")
        self.assertEqual(script.status_code, 200)
        self.assertIn("javascript", script.headers["content-type"])
        styles = self.client.get("/styles.css")
        self.assertEqual(styles.status_code, 200)
        self.assertIn("text/css", styles.headers["content-type"])


class StoreIsDownError(Exception):
    """What a store raises that no handler of the API knows."""


def sent_by_the_application(
    method: str, path: str, *, server_sends_files: bool = False
) -> tuple[int, bytes]:
    """Ask the application without a server, and return the status and the body that it sends.

    The test client and the HTTP server drop the body of an answer to HEAD by themselves, so only
    the messages of the application show whether it sends one. A server that sends files by itself
    takes the path of a file as the body.
    """
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver")],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "extensions": {"http.response.pathsend": {}} if server_sends_files else {},
    }
    requests = [{"type": "http.request", "body": b"", "more_body": False}]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        if not requests:
            await asyncio.Event().wait()
        return requests.pop()

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    # The application answers 500 to an error that it does not know, and then raises it again.
    with contextlib.suppress(StoreIsDownError):
        asyncio.run(app(scope, receive, send))
    # One message ends the answer, and it is the last one.
    ends = [
        message["type"] == "http.response.pathsend" or not message.get("more_body", False)
        for message in sent[1:]
    ]
    assert ends == [False] * (len(ends) - 1) + [True], [message["type"] for message in sent]
    body = b"".join(
        Path(message["path"]).read_bytes()
        if message["type"] == "http.response.pathsend"
        else message.get("body", b"")
        for message in sent[1:]
    )
    return sent[0]["status"], body


@unittest.skipUnless(HAS_API, "FastAPI test dependencies are not installed")
class HeadTests(unittest.TestCase):
    """A HEAD request gets the status and the header fields of the GET, and no body."""

    def setUp(self) -> None:
        self.client = self.enterContext(TestClient(app, raise_server_exceptions=False))

    def paths_that_take_get(self) -> dict[str, str]:
        """Return the path of each route that takes GET, with the one of a stored run filled in."""
        run = self.client.post("/api/v1/reference-scenarios/REF-DC-2N-001/runs").json()
        # A route that is neither would be left out below without a word.
        self.assertEqual([r for r in app.routes if not isinstance(r, Route | Mount)], [])
        routes = [r for r in app.routes if isinstance(r, Route) and "GET" in (r.methods or ())]
        self.assertIn("/", [route.path for route in routes])
        # A new parameter needs a value here, and stops the tests until it has one.
        return {r.path: r.path_format.format(run_id=run["run_id"]) for r in routes}

    def assert_head_is_answered_as_get(self, path: str, status: int) -> None:
        asked = {"X-Request-ID": "the-same-for-both"}
        get = self.client.get(path, headers=asked)
        head = self.client.head(path, headers=asked)
        self.assertEqual(get.status_code, status)
        self.assertEqual(head.status_code, status)
        self.assertEqual(head.headers.multi_items(), get.headers.multi_items())
        self.assertEqual(head.content, b"")
        self.assertNotEqual(get.content, b"")
        if "content-length" in get.headers:
            self.assertEqual(int(head.headers["content-length"]), len(get.content))

    def test_every_route_that_takes_get_answers_head_the_same(self) -> None:
        for route, path in self.paths_that_take_get().items():
            with self.subTest(route=route):
                self.assert_head_is_answered_as_get(path, 200)

    def test_an_error_answers_head_as_it_answers_get(self) -> None:
        for path in (
            "/api/v1/runs/run-0000000000000000",
            "/api/v1/runs/run-0000000000000000/telemetry.csv",
            "/api/v1/runs/not-a-run",
            "/api/v1/runs/not-a-run/telemetry.csv",
            "/api/v1/nothing",
        ):
            with self.subTest(path=path):
                self.assert_head_is_answered_as_get(path, 404)

    def test_a_store_that_is_down_answers_head_as_it_answers_get(self) -> None:
        for outcome, status in (
            ({"return_value": False}, 503),
            ({"side_effect": StoreIsDownError}, 500),
        ):
            with (
                self.subTest(status=status),
                mock.patch.object(app.state.store, "ready", **outcome),
            ):
                self.assert_head_is_answered_as_get("/health/ready", status)

    def test_the_application_sends_no_body_to_head(self) -> None:
        paths = [
            *self.paths_that_take_get().values(),
            "/api/v1/runs/run-0000000000000000",
            "/api/v1/runs/run-0000000000000000/replay",
            "/api/v1/nothing",
            "/app.js",
            "/nothing.html",
        ]
        # The path that asks the store whether it is ready answers 500 here.
        with mock.patch.object(app.state.store, "ready", side_effect=StoreIsDownError):
            get = {path: sent_by_the_application("GET", path) for path in paths}
            head = {path: sent_by_the_application("HEAD", path) for path in paths}

        self.assertEqual(get["/health/ready"][0], 500)
        self.assertEqual(
            {path: status for path, (status, _) in head.items()},
            {path: status for path, (status, _) in get.items()},
        )
        self.assertEqual([path for path, (_, body) in get.items() if not body], [])
        self.assertEqual([path for path, (_, body) in head.items() if body], [])

    def test_no_file_is_sent_to_head_where_the_server_sends_files(self) -> None:
        for path in ("/", "/index.html", "/app.js", "/locales/es.json"):
            with self.subTest(path=path):
                get = sent_by_the_application("GET", path, server_sends_files=True)
                head = sent_by_the_application("HEAD", path, server_sends_files=True)

                self.assertEqual(get, (200, self.client.get(path).content))
                self.assertEqual(head, (200, b""))

    def test_the_files_of_the_page_answer_head_as_they_answer_get(self) -> None:
        for path, status in (
            ("/index.html", 200),
            ("/app.js", 200),
            ("/styles.css", 200),
            ("/locales/es.json", 200),
            ("/nothing.html", 404),
        ):
            with self.subTest(path=path):
                self.assert_head_is_answered_as_get(path, status)

    def test_head_is_refused_where_get_is_not_taken(self) -> None:
        run = "/api/v1/runs/run-0000000000000000"
        for path, status, allow in (
            (f"{run}/replay", 405, "POST"),
            ("/api/v1/reference-scenarios/REF-DC-2N-001/runs", 405, "POST"),
            ("/api/v1/nothing", 404, None),
            ("/nothing.html", 404, None),
        ):
            with self.subTest(path=path):
                response = self.client.head(path)

                self.assertEqual(response.status_code, status)
                self.assertEqual(response.headers.get("allow"), allow)
                self.assertEqual(response.headers["content-type"], "application/problem+json")
                self.assertEqual(response.content, b"")


if __name__ == "__main__":
    unittest.main()

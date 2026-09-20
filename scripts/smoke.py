"""Exercise a running deployment end to end and report what is broken.

    python scripts/smoke.py                          # against a local API
    python scripts/smoke.py --base-url https://api.example.com --api-key sk_...
    python scripts/smoke.py --with-chat              # include the assistant

The unit suite proves the code is right about data it is given. This proves a
*deployment* is right: that the database is migrated and populated, that every
endpoint answers, that the envelope every chart reads is well formed, and that
the numbers on two screens reconcile. Those are the failures that survive a
green test run — an empty catalogue answering zeroes, a migration not applied,
a key not configured, a source that stopped collecting.

Exit status is 0 only when every check passes, so a deploy pipeline can gate on
it. Checks are independent: one failure does not stop the rest, because the
useful output is the whole list, not the first line of it.
"""

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
TIMEOUT_SECONDS = 30.0
CHAT_TIMEOUT_SECONDS = 120.0
FRESHNESS_VALUES = {"fresh", "aging", "stale", "unknown"}
PERCENT_RANGE = (0.0, 100.0)

#: Every endpoint that must answer, with the parameters that exercise it.
ENDPOINTS = (
    "/insights/listing-share?limit=5",
    "/insights/zones?limit=5",
    "/insights/price-distribution",
    "/insights/property-mix",
    "/insights/delivery-pipeline",
    "/insights/whitespace?min_projects=5&limit=5",
    "/insights/payment-terms?min_projects=3",
    "/insights/glossary",
    "/projects?limit=5",
    "/launches?since=7d&limit=5",
    "/monitoring/quality",
)

#: Endpoints carrying the `meta` envelope every chart is supposed to render.
ENVELOPED = tuple(path for path in ENDPOINTS if path.startswith("/insights/")
                  and not path.startswith("/insights/glossary"))


@dataclass
class Report:
    passed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        if condition:
            self.passed.append(name)
        else:
            self.failed.append(f"{name}: {detail}" if detail else name)
        return condition

    @property
    def ok(self) -> bool:
        return not self.failed


class Api:
    """The deployment under test."""

    def __init__(self, base_url: str, api_key: str | None) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key

    def get(self, path: str, timeout: float = TIMEOUT_SECONDS) -> tuple[int, object]:
        return self._request(path, None, timeout)

    def post(self, path: str, body: dict, timeout: float = TIMEOUT_SECONDS) -> tuple[int, object]:
        return self._request(path, body, timeout)

    def _request(self, path: str, body: dict | None, timeout: float) -> tuple[int, object]:
        request = urllib.request.Request(
            f"{self._base_url}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers=self._headers(body is not None),
            method="POST" if body is not None else "GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read())
            except (ValueError, OSError):
                return exc.code, None
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            return 0, f"{type(exc).__name__}: {exc}"

    def _headers(self, has_body: bool) -> dict[str, str]:
        headers = {}
        if self._api_key:
            headers["X-API-Key"] = self._api_key
        if has_body:
            headers["Content-Type"] = "application/json"
        return headers


def check_health(api: Api, report: Report) -> None:
    """Liveness, and readiness — which is the one that knows about the data."""
    status, body = api.get("/health")
    report.check("/health answers 200", status == 200, f"got {status}")

    status, body = api.get("/health/ready")
    report.check("/health/ready answers 200", status == 200, f"got {status}")
    if not isinstance(body, dict):
        report.check("/health/ready returns a report", False, repr(body)[:80])
        return

    checks = body.get("checks", {})
    database = checks.get("database", {})
    report.check(
        "the catalogue is populated",
        bool(database.get("ok")),
        f"projects={database.get('projects')} — an empty catalogue answers every "
        "endpoint with zeroes, which reads as an empty market",
    )
    report.check(
        "the scraper database is reachable",
        bool(checks.get("scraper_db", {}).get("reachable")),
        "collection has nothing to read; the catalogue will go stale",
    )


def check_auth(api: Api, base_url: str, report: Report) -> None:
    """A deployment serving data without a key is the failure worth catching."""
    anonymous = Api(base_url, api_key=None)
    status, _ = anonymous.get("/insights/zones?limit=1")
    report.check(
        "an unauthenticated request is refused",
        status == 401,
        f"got {status} — the API is serving data to anyone who can reach it",
    )

    wrong = Api(base_url, api_key="not-a-real-key")
    status, _ = wrong.get("/insights/zones?limit=1")
    report.check("a wrong key is refused", status == 401, f"got {status}")


def check_endpoints(api: Api, report: Report) -> dict[str, object]:
    """Every endpoint answers, and returns the shape its clients bind to."""
    bodies: dict[str, object] = {}
    for path in ENDPOINTS:
        status, body = api.get(path)
        if not report.check(f"GET {path}", status == 200, f"got {status}"):
            continue
        bodies[path] = body
        if isinstance(body, dict) and "results" in body:
            report.check(
                f"{path} returns a results list",
                isinstance(body["results"], list),
                f"results was {type(body.get('results')).__name__}",
            )
    return bodies


def check_envelope(bodies: dict[str, object], report: Report) -> None:
    """The envelope every chart is supposed to render under itself."""
    for path in ENVELOPED:
        body = bodies.get(path)
        if not isinstance(body, dict):
            continue
        meta = body.get("meta")
        if not report.check(f"{path} carries meta", isinstance(meta, dict)):
            continue

        coverage = meta.get("coverage_pct")
        report.check(
            f"{path} coverage_pct is a percentage",
            isinstance(coverage, (int, float))
            and PERCENT_RANGE[0] <= coverage <= PERCENT_RANGE[1],
            f"got {coverage!r}",
        )
        report.check(
            f"{path} freshness is a known value",
            meta.get("freshness") in FRESHNESS_VALUES,
            f"got {meta.get('freshness')!r}",
        )
        report.check(
            f"{path} states a formula version",
            bool(meta.get("formula_version")),
        )


def check_reconciliation(api: Api, bodies: dict[str, object], report: Report) -> None:
    """Two screens reading the same catalogue must agree about its size.

    A dedup filter applied on one endpoint and not another is invisible in a
    single response and obvious the moment two are compared.
    """
    zones = bodies.get("/insights/zones?limit=5")
    share = bodies.get("/insights/listing-share?limit=5")
    if not (isinstance(zones, dict) and isinstance(share, dict)):
        return
    scoped = {
        "zones": zones.get("meta", {}).get("scoped_projects"),
        "listing-share": share.get("meta", {}).get("scoped_projects"),
    }
    report.check(
        "endpoints agree on how many projects are in scope",
        len(set(scoped.values())) == 1,
        f"{scoped} — one endpoint is counting a different catalogue",
    )

    status, detail = api.get("/projects?limit=1")
    if status == 200 and isinstance(detail, dict) and detail.get("results"):
        project_id = detail["results"][0]["project_id"]
        status, _ = api.get(f"/projects/{urllib.parse.quote(project_id)}")
        report.check("GET /projects/{id}", status == 200, f"got {status}")


def check_rejections(api: Api, report: Report) -> None:
    """A parameter an endpoint does not support must be refused, not ignored."""
    status, body = api.get("/insights/zones?not_a_parameter=1")
    report.check(
        "an unsupported parameter is refused",
        status == 400,
        f"got {status} — a filter the endpoint ignores returns unfiltered data "
        "with nothing to indicate it",
    )
    if status == 400 and isinstance(body, dict):
        report.check(
            "the refusal names what is supported",
            bool(body.get("supported")),
        )

    status, _ = api.get("/projects/not-a-uuid")
    report.check(
        "a malformed id is refused", status in (400, 404, 422), f"got {status}"
    )


def check_chat(api: Api, report: Report) -> None:
    """The assistant answers, and remembers the conversation it was given."""
    status, body = api.post(
        "/chat", {"message": "how many projects are in the catalogue?"},
        timeout=CHAT_TIMEOUT_SECONDS,
    )
    if status == 503:
        report.check(
            "chat is loaded",
            False,
            "503 — the agent did not start; the rest of the API is unaffected",
        )
        return
    if not report.check("POST /chat answers", status == 200, f"got {status}"):
        return
    if not isinstance(body, dict):
        return

    report.check("chat returns a reply", bool(body.get("reply")))
    conversation_id = body.get("conversation_id")
    if not report.check("chat returns a conversation id", bool(conversation_id)):
        return

    status, follow_up = api.post(
        "/chat",
        {"message": "and how many of those are launches?", "conversation_id": conversation_id},
        timeout=CHAT_TIMEOUT_SECONDS,
    )
    report.check("a follow-up turn is accepted", status == 200, f"got {status}")
    if status == 200 and isinstance(follow_up, dict):
        report.check(
            "the conversation is continued rather than restarted",
            follow_up.get("conversation_id") == conversation_id,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--api-key", default=None, help="Sent as X-API-Key.")
    parser.add_argument(
        "--with-chat",
        action="store_true",
        help="Include the assistant. Slow: each turn writes and runs SQL.",
    )
    args = parser.parse_args()

    api = Api(args.base_url, args.api_key)
    report = Report()

    check_health(api, report)
    if args.api_key:
        check_auth(api, args.base_url, report)
    bodies = check_endpoints(api, report)
    check_envelope(bodies, report)
    check_reconciliation(api, bodies, report)
    check_rejections(api, report)
    if args.with_chat:
        check_chat(api, report)

    print(f"\n{args.base_url}")
    print(f"  passed : {len(report.passed)}")
    print(f"  failed : {len(report.failed)}")
    for failure in report.failed:
        print(f"    ✗ {failure}")
    sys.exit(0 if report.ok else 1)


if __name__ == "__main__":
    main()

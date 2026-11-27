"""Automated Phase 2 non-functional requirement (NFR) verification suite.

Stdlib-only verification for actuator RBAC, RequestAdmissionFilter (503/Retry-After),
SSE capacity and Outbox->NOTIFY->SSE end-to-end latency, and Nginx rate/connection limits.
Seeds fixture accounts/auctions directly against --backend so Nginx limits do not skew setup.
"""
import argparse
import concurrent.futures
import http.client
import http.server
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import benchmark as common  # noqa: E402

ALL_CASES = ("actuator", "admission", "sse", "nginx")
FIXTURE_PASSWORD = "NfrTest123!"


def utc_now():
    return datetime.now(timezone.utc)


def _lower_headers(headers):
    if headers is None:
        return {}
    return {k.lower(): v for k, v in headers.items()}


class HttpClient:
    """Lightweight stdlib HTTP/JSON client preserving status, lowercase headers, and latency."""

    def __init__(self, base_url, timeout=30.0):
        self.base = base_url.rstrip("/")
        self.timeout = float(timeout)

    def call(self, path, method="GET", body=None, token=None, parse_json=True):
        headers = {}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            self.base + path, method=method, headers=headers, data=data
        )
        start = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                latency_ms = (time.perf_counter() - start) * 1000.0
                resp_headers = _lower_headers(response.headers)
                text = raw.decode("utf-8", errors="replace") if raw else ""
                if not parse_json:
                    return response.status, resp_headers, None, latency_ms, text
                payload = json.loads(text, parse_float=Decimal) if text else None
                return response.status, resp_headers, payload, latency_ms, text
        except urllib.error.HTTPError as error:
            raw = error.read()
            latency_ms = (time.perf_counter() - start) * 1000.0
            resp_headers = _lower_headers(error.headers)
            text = raw.decode("utf-8", errors="replace") if raw else ""
            payload = None
            if parse_json and text:
                try:
                    payload = json.loads(text, parse_float=Decimal)
                except ValueError:
                    payload = None
            return error.code, resp_headers, payload, latency_ms, text
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            latency_ms = (time.perf_counter() - start) * 1000.0
            return 0, {}, None, latency_ms, str(exc)
        except (ValueError, UnicodeError) as exc:
            latency_ms = (time.perf_counter() - start) * 1000.0
            return -1, {}, None, latency_ms, str(exc)

    def require(self, path, method="GET", body=None, token=None, expected=200):
        status, _, payload, _, text = self.call(path, method=method, body=body, token=token)
        if status != expected:
            raise RuntimeError(
                f"Setup {method} {path} failed: HTTP {status}, expected {expected} ({text[:200]})"
            )
        return payload


class SseStream:
    """Stdlib SSE client over http.client with thread-safe frame parsing and clean socket close."""

    def __init__(self, base_url):
        parsed = urllib.parse.urlsplit(base_url)
        self.scheme = parsed.scheme.lower()
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or (443 if self.scheme == "https" else 80)
        self.base_path = parsed.path.rstrip("/")
        self._conn = None
        self._sock = None
        self._response = None
        self._thread = None
        self._closed = False
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._events = []
        self.status = 0
        self.headers = {}
        self.latency_ms = 0.0
        self.error = None

    def open(self, path="/api/events", timeout=10.0, read_events=False):
        target = f"{self.base_path}{path}"
        start = time.perf_counter()
        try:
            if self.scheme == "https":
                conn = http.client.HTTPSConnection(self.host, self.port, timeout=timeout)
            else:
                conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
            self._conn = conn
            conn.request(
                "GET",
                target,
                headers={"Accept": "text/event-stream", "Cache-Control": "no-cache"},
            )
            self._sock = conn.sock
            response = conn.getresponse()
            self.latency_ms = (time.perf_counter() - start) * 1000.0
            self.status = response.status
            self.headers = _lower_headers(response.headers)
            self._response = response
            if self.status != 200:
                try:
                    response.read()
                except Exception:
                    pass
                self.close()
                return self.status
            if read_events:
                if self._sock is not None:
                    self._sock.settimeout(None)
                self._thread = threading.Thread(target=self._read_loop, daemon=True)
                self._thread.start()
            return self.status
        except Exception as exc:
            self.latency_ms = (time.perf_counter() - start) * 1000.0
            self.status = 0
            self.error = str(exc)
            self.close()
            return 0

    def _read_loop(self):
        event_name = "message"
        data_lines = []
        try:
            while True:
                with self._lock:
                    if self._closed:
                        return
                raw_line = self._response.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if line == "":
                    if data_lines:
                        raw_data = "\n".join(data_lines)
                        parsed_data = raw_data
                        try:
                            parsed_data = json.loads(raw_data)
                        except ValueError:
                            pass
                        with self._cond:
                            self._events.append((event_name, parsed_data, time.perf_counter()))
                            self._cond.notify_all()
                    event_name = "message"
                    data_lines = []
                    continue
                if line.startswith(":"):
                    continue
                field, sep, value = line.partition(":")
                if sep and value.startswith(" "):
                    value = value[1:]
                if field == "event":
                    event_name = value
                elif field == "data":
                    data_lines.append(value)
        except Exception:
            pass
        finally:
            with self._cond:
                self._cond.notify_all()

    def event_count(self):
        with self._lock:
            return len(self._events)

    def wait_for_auction_event(self, auction_id, min_index=0, min_timestamp=0.0, timeout=10.0):
        target_id = str(auction_id)
        deadline = time.perf_counter() + float(timeout)
        with self._cond:
            while True:
                for idx in range(min_index, len(self._events)):
                    name, data, ts = self._events[idx]
                    if (
                        name == "auction-changed"
                        and ts >= min_timestamp
                        and isinstance(data, dict)
                        and str(data.get("auctionId")) == target_id
                    ):
                        return idx, ts
                if self._closed:
                    return None
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    return None
                self._cond.wait(timeout=remaining)

    def close(self):
        with self._cond:
            if self._closed and self._conn is None and self._sock is None:
                return
            self._closed = True
            sock = self._sock
            conn = self._conn
            self._sock = None
            self._conn = None
            self._cond.notify_all()
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)


def seed_fixture(backend_client, need_auction=True):
    """Register USER accounts and optional ACTIVE auction directly against --backend."""
    suffix = uuid.uuid4().hex[:8]
    role_names = ["owner", "bidder1", "bidder2"] if need_auction else ["user"]
    accounts = []
    for role_tag in role_names:
        username = f"nfr_{suffix}_{role_tag}"
        user = backend_client.require(
            "/api/auth/register",
            method="POST",
            body={
                "username": username,
                "email": f"{username}@nfr.local",
                "password": FIXTURE_PASSWORD,
            },
            expected=201,
        )
        login_payload = backend_client.require(
            "/api/auth/login",
            method="POST",
            body={"login": username, "password": FIXTURE_PASSWORD},
            expected=200,
        )
        accounts.append(
            {
                "id": user["id"],
                "username": username,
                "password": FIXTURE_PASSWORD,
                "token": login_payload["accessToken"],
            }
        )

    fixture = {"owner": accounts[0], "bidders": accounts[1:] if need_auction else [], "auction": None}
    if need_auction:
        now = utc_now()
        auction = backend_client.require(
            "/api/auctions",
            method="POST",
            body={
                "name": f"NFR_{suffix}_item",
                "description": "Phase 2 NFR verification fixture",
                "condition": "NEW",
                "imageUrl": None,
                "startingPrice": "100",
                "minimumBidStep": "1",
                "startingTime": (now - timedelta(seconds=5)).isoformat(),
                "endingTime": (now + timedelta(hours=1)).isoformat(),
            },
            token=accounts[0]["token"],
            expected=201,
        )
        fixture["auction"] = auction
    return fixture


def _make_check(name, passed, detail):
    return {"name": name, "passed": bool(passed), "detail": detail}


def run_actuator(backend_client, user_token, admin_user, admin_pass):
    """Verify /actuator/health is public and /actuator/prometheus|/metrics require ADMIN JWT."""
    checks = []
    errors = []

    h_status, _, _, h_ms, _ = backend_client.call("/actuator/health", parse_json=True)
    checks.append(
        _make_check(
            "anonymous_health_public",
            h_status == 200,
            f"status={h_status} (expected 200), latencyMs={round(h_ms, 2)}",
        )
    )

    for label, token in (("anonymous", None), ("user", user_token)):
        for path in ("/actuator/prometheus", "/actuator/metrics"):
            st, _, _, ms, _ = backend_client.call(path, token=token, parse_json=False)
            ok = st in (401, 403)
            checks.append(
                _make_check(
                    f"{label}_{path.rsplit('/', 1)[-1]}_denied",
                    ok,
                    f"status={st} (expected 401/403), latencyMs={round(ms, 2)}",
                )
            )

    adm_status, _, adm_payload, _, adm_text = backend_client.call(
        "/api/auth/login",
        method="POST",
        body={"login": admin_user, "password": admin_pass},
        parse_json=True,
    )
    admin_token = (
        adm_payload.get("accessToken")
        if adm_status == 200 and isinstance(adm_payload, dict)
        else None
    )
    checks.append(
        _make_check(
            "admin_login",
            bool(admin_token),
            f"status={adm_status}" + ("" if admin_token else f" ({adm_text[:120]})"),
        )
    )

    if admin_token:
        p_status, _, _, p_ms, p_text = backend_client.call(
            "/actuator/prometheus", token=admin_token, parse_json=False
        )
        prom_ok = p_status == 200 and bool(p_text.strip()) and ("#" in p_text or "_" in p_text)
        checks.append(
            _make_check(
                "admin_prometheus_ok",
                prom_ok,
                f"status={p_status}, bytes={len(p_text)}, latencyMs={round(p_ms, 2)}",
            )
        )

        m_status, _, m_payload, m_ms, _ = backend_client.call(
            "/actuator/metrics", token=admin_token, parse_json=True
        )
        names = m_payload.get("names") if isinstance(m_payload, dict) else None
        metrics_ok = m_status == 200 and isinstance(names, list) and len(names) > 0
        checks.append(
            _make_check(
                "admin_metrics_ok",
                metrics_ok,
                f"status={m_status}, metricCount={len(names) if isinstance(names, list) else 0}, latencyMs={round(m_ms, 2)}",
            )
        )
    else:
        errors.append("Admin login failed; could not verify ADMIN access to actuator endpoints")
        checks.append(_make_check("admin_prometheus_ok", False, "skipped due to admin login failure"))
        checks.append(_make_check("admin_metrics_ok", False, "skipped due to admin login failure"))

    passed = all(c["passed"] for c in checks) and not errors
    return {
        "case": "actuator",
        "passed": passed,
        "checks": checks,
        "metrics": {"checksPassed": sum(c["passed"] for c in checks), "checksTotal": len(checks)},
        "errors": errors,
    }


def run_admission(backend_client, user_credentials, total_requests=150, reject_max_p95_ms=500.0):
    """Burst concurrent requests past API_MAX_CONCURRENT=48; verify 503 + Retry-After: 1 and no 500s."""
    if total_requests < 1:
        raise ValueError("total_requests must be positive")
    barrier = threading.Barrier(total_requests)
    login_body = {
        "login": user_credentials["username"],
        "password": user_credentials["password"],
    }

    def fire(_):
        barrier.wait()
        return backend_client.call("/api/auth/login", method="POST", body=login_body, parse_json=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=total_requests) as executor:
        results = list(executor.map(fire, range(total_requests)))

    statuses = Counter(r[0] for r in results)
    accepted_200 = statuses.get(200, 0)
    rejected_503 = [r for r in results if r[0] == 503]
    retry_after_ok = sum(
        1 for r in rejected_503 if str(r[1].get("retry-after", "")).strip() == "1"
    )
    reject_latencies = [r[3] for r in rejected_503]
    accept_latencies = [r[3] for r in results if r[0] == 200]
    unexpected_5xx = sum(1 for r in results if r[0] >= 500 and r[0] != 503)
    conn_errors = sum(1 for r in results if r[0] <= 0)

    reject_summary = common.latency_summary(reject_latencies)
    reject_p95 = reject_summary["p95Ms"]

    rec_status, _, _, rec_ms, _ = backend_client.call("/api/auctions?size=1", parse_json=True)

    checks = [
        _make_check(
            "no_500_or_connection_errors",
            unexpected_5xx == 0 and conn_errors == 0,
            f"unexpected5xx={unexpected_5xx}, connErrors={conn_errors}",
        ),
        _make_check(
            "admission_accepted_and_rejected",
            accepted_200 > 0 and len(rejected_503) > 0,
            f"accepted200={accepted_200}, rejected503={len(rejected_503)} of {total_requests}",
        ),
        _make_check(
            "rejected_have_retry_after_1",
            len(rejected_503) > 0 and retry_after_ok == len(rejected_503),
            f"retryAfter1={retry_after_ok}/{len(rejected_503)}",
        ),
        _make_check(
            "reject_latency_low",
            reject_p95 is not None and reject_p95 <= float(reject_max_p95_ms),
            f"rejectP95Ms={round(reject_p95, 2) if reject_p95 is not None else None} <= {reject_max_p95_ms}",
        ),
        _make_check(
            "capacity_recovered_after_burst",
            rec_status == 200,
            f"recovery GET /api/auctions?size=1 status={rec_status}, latencyMs={round(rec_ms, 2)}",
        ),
    ]
    passed = all(c["passed"] for c in checks)
    return {
        "case": "admission",
        "passed": passed,
        "checks": checks,
        "metrics": {
            "totalRequests": total_requests,
            "statuses": {str(k): v for k, v in sorted(statuses.items())},
            "accepted200": accepted_200,
            "rejected503": len(rejected_503),
            "retryAfterValidCount": retry_after_ok,
            "rejectLatency": reject_summary,
            "acceptLatency": common.latency_summary(accept_latencies),
            "recoveryStatus": rec_status,
        },
        "errors": [c["detail"] for c in checks if not c["passed"]],
    }


def run_sse(
    backend_url,
    backend_client,
    fixture,
    max_clients=200,
    bid_count=5,
    event_timeout=10.0,
):
    """Open SSE_MAX_CLIENTS streams, verify 201st returns 503, then measure Outbox->NOTIFY->SSE E2E."""
    if max_clients < 1 or bid_count < 1:
        raise ValueError("max_clients and bid_count must be positive")
    if len(fixture.get("bidders", [])) < 2 or not fixture.get("auction"):
        raise ValueError("SSE test requires at least 2 bidders and an active auction")

    auction = fixture["auction"]
    auction_id = auction["id"]
    base_price = Decimal(str(auction["currentPrice"]))
    step = Decimal(str(auction["minimumBidStep"]))
    bidders = fixture["bidders"]

    observer_indices = {0, max_clients // 2, max_clients - 1}
    streams = [SseStream(backend_url) for _ in range(max_clients)]
    overflow_stream = SseStream(backend_url)
    checks = []
    errors = []
    e2e_latencies = []
    send_latencies = []
    bid_statuses = []

    try:
        def open_one(idx):
            return streams[idx].open(
                "/api/events", timeout=10.0, read_events=(idx in observer_indices)
            )

        opener_workers = min(16, max_clients)
        with concurrent.futures.ThreadPoolExecutor(max_workers=opener_workers) as executor:
            open_statuses = list(executor.map(open_one, range(max_clients)))

        opened_200 = sum(1 for st in open_statuses if st == 200)
        checks.append(
            _make_check(
                "sse_max_clients_opened",
                opened_200 == max_clients,
                f"opened200={opened_200}/{max_clients}",
            )
        )

        overflow_status = overflow_stream.open("/api/events", timeout=10.0, read_events=False)
        overflow_retry = str(overflow_stream.headers.get("retry-after", "")).strip()
        checks.append(
            _make_check(
                "sse_overflow_rejected_503",
                overflow_status == 503,
                f"overflowStatus={overflow_status} (expected 503), retryAfter={overflow_retry!r}",
            )
        )

        observer = streams[0]
        all_bids_ok = opened_200 == max_clients
        if all_bids_ok:
            for i in range(bid_count):
                bidder = bidders[i % len(bidders)]
                amount = base_price + step * i if i == 0 and auction.get("winningBidId") is None else base_price + step * (i + 1)
                if auction.get("winningBidId") is None:
                    amount = base_price + step * i
                min_index = observer.event_count()
                before_send = time.perf_counter()
                st, _, payload, bid_ms, text = backend_client.call(
                    f"/api/auctions/{auction_id}/bids",
                    method="POST",
                    body={"amount": str(amount)},
                    token=bidder["token"],
                    parse_json=True,
                )
                ack_time = time.perf_counter()
                bid_statuses.append({"bid": i + 1, "status": st, "bidLatencyMs": round(bid_ms, 2)})
                if st != 201 or not isinstance(payload, dict):
                    all_bids_ok = False
                    errors.append(f"Bid {i + 1} failed: HTTP {st} ({text[:120]})")
                    break
                matched = observer.wait_for_auction_event(
                    auction_id,
                    min_index=min_index,
                    min_timestamp=before_send,
                    timeout=event_timeout,
                )
                if matched is None:
                    all_bids_ok = False
                    errors.append(
                        f"Bid {i + 1} (HTTP 201) did not trigger SSE auction-changed within {event_timeout}s"
                    )
                    break
                _, event_ts = matched
                e2e_ms = max(0.0, (event_ts - ack_time) * 1000.0)
                send_ms = max(0.0, (event_ts - before_send) * 1000.0)
                e2e_latencies.append(e2e_ms)
                send_latencies.append(send_ms)

        checks.append(
            _make_check(
                "sse_e2e_outbox_delivery",
                all_bids_ok and len(e2e_latencies) == bid_count,
                f"delivered={len(e2e_latencies)}/{bid_count}, ackToSse={common.latency_summary(e2e_latencies)}",
            )
        )
    finally:
        overflow_stream.close()
        for stream in streams:
            stream.close()

    e2e_summary = common.latency_summary(e2e_latencies)
    e2e_summary["maxMs"] = max(e2e_latencies) if e2e_latencies else None
    send_summary = common.latency_summary(send_latencies)
    send_summary["maxMs"] = max(send_latencies) if send_latencies else None

    passed = all(c["passed"] for c in checks) and not errors
    return {
        "case": "sse",
        "passed": passed,
        "checks": checks,
        "metrics": {
            "maxClients": max_clients,
            "opened200": sum(1 for s in streams if s.status == 200),
            "overflowStatus": overflow_stream.status,
            "bidCount": bid_count,
            "deliveredEvents": len(e2e_latencies),
            "ackToSseLatencyMs": e2e_summary,
            "sendToSseLatencyMs": send_summary,
            "bids": bid_statuses,
        },
        "errors": errors + [c["detail"] for c in checks if not c["passed"] and c["detail"] not in errors],
    }


def run_nginx(
    nginx_url,
    nginx_client,
    fixture,
    sse_total=7,
    sse_limit=5,
    bid_burst=35,
    login_burst=15,
):
    """Verify Nginx limit_conn ktpm_streams=5 and 429 rate limits on /bids and /auth/login."""
    auction_id = fixture["auction"]["id"]
    cred = fixture["bidders"][0] if fixture.get("bidders") else fixture["owner"]

    # 1. SSE concurrent connection limit: 7 connections -> 5x 200, 2x 503
    sse_streams = [SseStream(nginx_url) for _ in range(sse_total)]
    sse_barrier = threading.Barrier(sse_total)
    try:
        def open_nginx_sse(stream):
            sse_barrier.wait()
            return stream.open("/api/events", timeout=10.0, read_events=False)

        with concurrent.futures.ThreadPoolExecutor(max_workers=sse_total) as executor:
            sse_statuses = list(executor.map(open_nginx_sse, sse_streams))
    finally:
        for stream in sse_streams:
            stream.close()

    sse_counts = Counter(sse_statuses)
    sse_ok_count = sse_counts.get(200, 0)
    sse_503_count = sse_counts.get(503, 0)

    # 2. Bid endpoint burst: 35 requests -> expect 429 (rate=10r/s, burst=20 nodelay)
    bid_barrier = threading.Barrier(bid_burst)

    def fire_bid_get(_):
        bid_barrier.wait()
        return nginx_client.call(f"/api/auctions/{auction_id}/bids?page=0&size=20", parse_json=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=bid_burst) as executor:
        bid_results = list(executor.map(fire_bid_get, range(bid_burst)))

    bid_counts = Counter(r[0] for r in bid_results)
    bid_429 = bid_counts.get(429, 0)
    bid_200 = bid_counts.get(200, 0)
    bid_unexpected = sum(v for k, v in bid_counts.items() if k not in (200, 429))

    # 3. Login endpoint burst: 15 requests -> expect 429 (rate=3r/s, burst=10 nodelay)
    login_barrier = threading.Barrier(login_burst)
    login_body = {"login": cred["username"], "password": cred["password"]}

    def fire_login(_):
        login_barrier.wait()
        return nginx_client.call("/api/auth/login", method="POST", body=login_body, parse_json=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=login_burst) as executor:
        login_results = list(executor.map(fire_login, range(login_burst)))

    login_counts = Counter(r[0] for r in login_results)
    login_429 = login_counts.get(429, 0)
    login_200 = login_counts.get(200, 0)
    login_unexpected = sum(v for k, v in login_counts.items() if k not in (200, 429, 503))

    checks = [
        _make_check(
            "nginx_sse_limit_conn",
            sse_ok_count == sse_limit and sse_503_count == (sse_total - sse_limit),
            f"200={sse_ok_count} (expected {sse_limit}), 503={sse_503_count} (expected {sse_total - sse_limit}), all={dict(sse_counts)}",
        ),
        _make_check(
            "nginx_bid_rate_limit_429",
            bid_429 > 0 and bid_200 > 0 and bid_unexpected == 0,
            f"200={bid_200}, 429={bid_429}, unexpected={bid_unexpected}, all={dict(bid_counts)}",
        ),
        _make_check(
            "nginx_login_rate_limit_429",
            login_429 > 0 and login_200 > 0 and login_unexpected == 0,
            f"200={login_200}, 429={login_429}, unexpected={login_unexpected}, all={dict(login_counts)}",
        ),
    ]
    passed = all(c["passed"] for c in checks)
    return {
        "case": "nginx",
        "passed": passed,
        "checks": checks,
        "metrics": {
            "sse": {"total": sse_total, "statuses": {str(k): v for k, v in sorted(sse_counts.items())}},
            "bidBurst": {"total": bid_burst, "statuses": {str(k): v for k, v in sorted(bid_counts.items())}},
            "loginBurst": {"total": login_burst, "statuses": {str(k): v for k, v in sorted(login_counts.items())}},
        },
        "errors": [c["detail"] for c in checks if not c["passed"]],
    }


def _summarize_metric(result):
    name = result["case"]
    m = result["metrics"]
    if name == "actuator":
        return f"checks={m['checksPassed']}/{m['checksTotal']}"
    if name == "admission":
        p95 = m["rejectLatency"]["p95Ms"]
        p95_txt = f"{p95:.2f}ms" if p95 is not None else "n/a"
        return f"200={m['accepted200']}, 503={m['rejected503']} (Retry-After={m['retryAfterValidCount']}), p95={p95_txt}"
    if name == "sse":
        p95 = m["ackToSseLatencyMs"]["p95Ms"]
        p95_txt = f"{p95:.2f}ms" if p95 is not None else "n/a"
        return f"open={m['opened200']}/{m['maxClients']}, #N+1={m['overflowStatus']}, delivered={m['deliveredEvents']}/{m['bidCount']}, p95={p95_txt}"
    if name == "nginx":
        return (
            f"sse={m['sse']['statuses']}, "
            f"bid429={m['bidBurst']['statuses'].get('429', 0)}, "
            f"login429={m['loginBurst']['statuses'].get('429', 0)}"
        )
    return ""


def format_console_table(report):
    lines = [
        "+------------+--------+--------------------------------------------------------------------------+",
        "| Case       | Result | Summary                                                                  |",
        "+------------+--------+--------------------------------------------------------------------------+",
    ]
    for res in report["results"]:
        status = "PASS" if res["passed"] else "FAIL"
        summary = _summarize_metric(res)
        if len(summary) > 72:
            summary = summary[:69] + "..."
        lines.append(f"| {res['case']:<10} | {status:<6} | {summary:<72} |")
    lines.append("+------------+--------+--------------------------------------------------------------------------+")
    overall = "PASS" if report["overallPassed"] else "FAIL"
    lines.append(f"Overall: {overall} ({sum(r['passed'] for r in report['results'])}/{len(report['results'])} passed)")
    return "\n".join(lines)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", default="http://localhost:8080")
    parser.add_argument("--nginx", default="http://localhost:5173")
    parser.add_argument(
        "--case",
        nargs="+",
        choices=("all",) + ALL_CASES,
        default=["all"],
        help="NFR scenarios to execute",
    )
    parser.add_argument("--admin-user", default="admin")
    parser.add_argument("--admin-pass", default="Admin123!")
    parser.add_argument("--output", help="Optional path to write JSON summary report")
    parser.add_argument("--admission-requests", type=int, default=150)
    parser.add_argument("--admission-reject-max-ms", type=float, default=500.0)
    parser.add_argument("--sse-max-clients", type=int, default=200)
    parser.add_argument("--sse-bids", type=int, default=5)
    parser.add_argument("--sse-timeout", type=float, default=10.0)
    parser.add_argument("--nginx-sse-total", type=int, default=7)
    parser.add_argument("--nginx-sse-limit", type=int, default=5)
    parser.add_argument("--nginx-bid-burst", type=int, default=35)
    parser.add_argument("--nginx-login-burst", type=int, default=15)
    parser.add_argument("--timeout", type=float, default=30.0)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    selected = list(ALL_CASES) if "all" in args.case else list(dict.fromkeys(args.case))
    backend_client = HttpClient(args.backend, timeout=args.timeout)
    nginx_client = HttpClient(args.nginx, timeout=args.timeout)

    need_auction = any(c in ("sse", "nginx") for c in selected)
    fixture = seed_fixture(backend_client, need_auction=need_auction)

    results = []
    for case in selected:
        if case == "actuator":
            results.append(
                run_actuator(
                    backend_client,
                    fixture["owner"]["token"],
                    args.admin_user,
                    args.admin_pass,
                )
            )
        elif case == "admission":
            results.append(
                run_admission(
                    backend_client,
                    fixture["owner"],
                    total_requests=args.admission_requests,
                    reject_max_p95_ms=args.admission_reject_max_ms,
                )
            )
        elif case == "sse":
            results.append(
                run_sse(
                    args.backend,
                    backend_client,
                    fixture,
                    max_clients=args.sse_max_clients,
                    bid_count=args.sse_bids,
                    event_timeout=args.sse_timeout,
                )
            )
        elif case == "nginx":
            results.append(
                run_nginx(
                    args.nginx,
                    nginx_client,
                    fixture,
                    sse_total=args.nginx_sse_total,
                    sse_limit=args.nginx_sse_limit,
                    bid_burst=args.nginx_bid_burst,
                    login_burst=args.nginx_login_burst,
                )
            )

    overall_passed = all(r["passed"] for r in results)
    report = {
        "recordedAtUtc": utc_now().isoformat(),
        "backend": args.backend,
        "nginx": args.nginx,
        "selectedCases": selected,
        "overallPassed": overall_passed,
        "results": results,
    }

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(format_console_table(report))
    print(json.dumps(report, indent=2))
    return 0 if overall_passed else 1


# ---------------------------------------------------------------------------
# In-process mock HTTP servers & unit tests (discovered by `unittest discover`)
# ---------------------------------------------------------------------------


class _SilentHttpServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 256

    def handle_error(self, request, client_address):
        _, exc, _ = sys.exc_info()
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError)):
            return
        super().handle_error(request, client_address)


class _MockCluster:
    """Thread-safe simulated backend + Nginx servers for offline NFR unit testing."""

    def __init__(
        self,
        admission_slots=4,
        sse_max_clients=6,
        leak_prometheus=False,
        omit_retry_after=False,
        inject_500_on_admission=False,
        nginx_sse_limit=5,
        nginx_bid_allow=20,
        nginx_login_allow=10,
    ):
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.admission_sem = threading.Semaphore(admission_slots)
        self.sse_max_clients = sse_max_clients
        self.leak_prometheus = leak_prometheus
        self.omit_retry_after = omit_retry_after
        self.inject_500_on_admission = inject_500_on_admission
        self.nginx_sse_limit = nginx_sse_limit
        self.nginx_bid_allow = nginx_bid_allow
        self.nginx_login_allow = nginx_login_allow

        self.next_user_id = 1
        self.next_auction_id = 1
        self.next_bid_id = 1
        self.users = {"admin": {"id": 999, "password": "Admin123!", "role": "ADMIN", "token": "TOK_ADMIN"}}
        self.tokens = {"TOK_ADMIN": "admin"}
        self.auctions = {}
        self.sse_queues = []
        self.nginx_sse_active = 0
        self.nginx_bid_count = 0
        self.nginx_login_count = 0

        cluster = self

        class BackendHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def _send_json(self, status, obj, extra_headers=None):
                raw = json.dumps(obj).encode("utf-8") if obj is not None else b""
                self.send_response(status)
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                if raw:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if raw:
                    self.wfile.write(raw)

            def _send_text(self, status, text):
                raw = text.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self):
                length = int(self.headers.get("Content-Length", "0"))
                return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            def _current_role(self):
                auth = self.headers.get("Authorization", "")
                if not auth.startswith("Bearer "):
                    return None, None
                uname = cluster.tokens.get(auth[7:])
                if not uname:
                    return None, None
                return uname, cluster.users[uname]["role"]

            def do_GET(self):
                path = urllib.parse.urlsplit(self.path).path
                if path == "/api/events":
                    q = []
                    with cluster.lock:
                        if len(cluster.sse_queues) >= cluster.sse_max_clients:
                            self.close_connection = True
                            self._send_json(
                                503,
                                {"status": 503, "message": "Realtime is busy"},
                                {"Retry-After": "1"},
                            )
                            return
                        ev = threading.Condition()
                        cluster.sse_queues.append((q, ev))
                    self.close_connection = True
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    try:
                        self.wfile.write(b'event:resync\ndata:{"reason":"connected"}\n\n')
                        self.wfile.flush()
                        sent = 0
                        while not cluster.stop_event.is_set():
                            with ev:
                                while sent >= len(q) and not cluster.stop_event.is_set():
                                    if not ev.wait(timeout=0.05):
                                        break
                                if cluster.stop_event.is_set():
                                    break
                                if sent < len(q):
                                    msg = q[sent]
                                    sent += 1
                                else:
                                    msg = None
                            if msg is not None:
                                payload = f"event:{msg[0]}\ndata:{json.dumps(msg[1])}\n\n".encode("utf-8")
                                self.wfile.write(payload)
                            else:
                                self.wfile.write(b":ping\n\n")
                            self.wfile.flush()
                    except OSError:
                        pass
                    finally:
                        with cluster.lock:
                            cluster.sse_queues = [item for item in cluster.sse_queues if item[0] is not q]
                    return

                if path == "/actuator/health":
                    self._send_json(200, {"status": "UP"})
                    return
                if path == "/actuator/prometheus":
                    _, role = self._current_role()
                    if cluster.leak_prometheus or role == "ADMIN":
                        self._send_text(200, "# HELP jvm_memory_used_bytes\njvm_memory_used_bytes 1024\n")
                    else:
                        self._send_json(403 if role else 401, {"status": 403 if role else 401})
                    return
                if path == "/actuator/metrics":
                    _, role = self._current_role()
                    if role == "ADMIN":
                        self._send_json(200, {"names": ["http.server.requests", "ktpm.bid.reserve"]})
                    else:
                        self._send_json(403 if role else 401, {"status": 403 if role else 401})
                    return
                if path == "/api/auctions":
                    self._send_json(200, {"content": list(cluster.auctions.values()), "totalElements": len(cluster.auctions)})
                    return
                if path.startswith("/api/auctions/") and path.endswith("/bids"):
                    self._send_json(200, {"content": [], "totalElements": 0})
                    return
                self._send_json(404, {"status": 404})

            def do_POST(self):
                path = urllib.parse.urlsplit(self.path).path
                if path == "/api/auth/login":
                    if not cluster.admission_sem.acquire(blocking=False):
                        if cluster.inject_500_on_admission:
                            self._send_json(500, {"status": 500})
                            return
                        headers = {} if cluster.omit_retry_after else {"Retry-After": "1"}
                        self._send_json(503, {"status": 503, "message": "Busy"}, headers)
                        return
                    try:
                        time.sleep(0.05)
                        body = self._read_json()
                        u = cluster.users.get(body.get("login"))
                        if not u or u["password"] != body.get("password"):
                            self._send_json(401, {"status": 401})
                            return
                        self._send_json(200, {"accessToken": u["token"], "tokenType": "Bearer", "expiresIn": 3600})
                    finally:
                        cluster.admission_sem.release()
                    return

                if path == "/api/auth/register":
                    body = self._read_json()
                    with cluster.lock:
                        uid = cluster.next_user_id
                        cluster.next_user_id += 1
                        tok = f"TOK_USER_{uid}_{uuid.uuid4().hex[:6]}"
                        uname = body["username"]
                        cluster.users[uname] = {"id": uid, "password": body["password"], "role": "USER", "token": tok}
                        cluster.tokens[tok] = uname
                    self._send_json(201, {"id": uid, "username": uname, "role": "USER"})
                    return

                if path == "/api/auctions":
                    uname, _ = self._current_role()
                    if not uname:
                        self._send_json(401, {"status": 401})
                        return
                    body = self._read_json()
                    with cluster.lock:
                        aid = cluster.next_auction_id
                        cluster.next_auction_id += 1
                        auction = {
                            "id": aid,
                            "sellerId": cluster.users[uname]["id"],
                            "name": body["name"],
                            "currentPrice": float(body["startingPrice"]),
                            "minimumBidStep": float(body["minimumBidStep"]),
                            "winningBidId": None,
                            "winnerUserId": None,
                            "status": "ACTIVE",
                        }
                        cluster.auctions[aid] = auction
                    self._send_json(201, auction)
                    return

                if path.startswith("/api/auctions/") and path.endswith("/bids"):
                    uname, _ = self._current_role()
                    if not uname:
                        self._send_json(401, {"status": 401})
                        return
                    aid = int(path.split("/")[3])
                    body = self._read_json()
                    amount = float(body["amount"])
                    with cluster.lock:
                        a = cluster.auctions[aid]
                        uid = cluster.users[uname]["id"]
                        if a["winnerUserId"] == uid:
                            self._send_json(409, {"status": 409})
                            return
                        bid_id = cluster.next_bid_id
                        cluster.next_bid_id += 1
                        a["currentPrice"] = amount
                        a["winnerUserId"] = uid
                        a["winningBidId"] = bid_id
                        listeners = list(cluster.sse_queues)
                    for q, ev in listeners:
                        with ev:
                            q.append(("auction-changed", {"auctionId": str(aid)}))
                            ev.notify_all()
                    self._send_json(201, {"id": bid_id, "auctionId": aid, "bidderId": uid, "amount": amount})
                    return

                self._send_json(404, {"status": 404})

        class NginxHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def _send_json(self, status, obj):
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                path = urllib.parse.urlsplit(self.path).path
                if path == "/api/events":
                    with cluster.lock:
                        if cluster.nginx_sse_active >= cluster.nginx_sse_limit:
                            self.close_connection = True
                            self._send_json(503, {"status": 503})
                            return
                        cluster.nginx_sse_active += 1
                    self.close_connection = True
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    try:
                        self.wfile.write(b'event:resync\ndata:{"reason":"connected"}\n\n')
                        self.wfile.flush()
                        while not cluster.stop_event.is_set():
                            # Detect client close cleanly during test.
                            time.sleep(0.05)
                            self.wfile.write(b":ping\n\n")
                            self.wfile.flush()
                    except OSError:
                        pass
                    finally:
                        with cluster.lock:
                            cluster.nginx_sse_active -= 1
                    return

                if path.startswith("/api/auctions/") and path.endswith("/bids"):
                    with cluster.lock:
                        cluster.nginx_bid_count += 1
                        allowed = cluster.nginx_bid_count <= cluster.nginx_bid_allow
                    if not allowed:
                        self._send_json(429, {"status": 429})
                        return
                    self._send_json(200, {"content": [], "totalElements": 0})
                    return

                self._send_json(404, {"status": 404})

            def do_POST(self):
                path = urllib.parse.urlsplit(self.path).path
                if path == "/api/auth/login":
                    length = int(self.headers.get("Content-Length", "0"))
                    if length:
                        self.rfile.read(length)
                    with cluster.lock:
                        cluster.nginx_login_count += 1
                        allowed = cluster.nginx_login_count <= cluster.nginx_login_allow
                    if not allowed:
                        self._send_json(429, {"status": 429})
                        return
                    self._send_json(200, {"accessToken": "TOK_NGINX", "tokenType": "Bearer"})
                    return
                self._send_json(404, {"status": 404})

        self.backend_srv = _SilentHttpServer(("127.0.0.1", 0), BackendHandler)
        self.nginx_srv = _SilentHttpServer(("127.0.0.1", 0), NginxHandler)
        self.backend_url = f"http://127.0.0.1:{self.backend_srv.server_address[1]}"
        self.nginx_url = f"http://127.0.0.1:{self.nginx_srv.server_address[1]}"
        self._threads = [
            threading.Thread(
                target=self.backend_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
            ),
            threading.Thread(
                target=self.nginx_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
            ),
        ]

    def __enter__(self):
        for t in self._threads:
            t.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop_event.set()
        self.backend_srv.shutdown()
        self.nginx_srv.shutdown()
        self.backend_srv.server_close()
        self.nginx_srv.server_close()
        for t in self._threads:
            t.join(timeout=2.0)


class PhaseTwoNfrTests(unittest.TestCase):
    def test_actuator_rbac_pass_and_secret_redaction(self):
        with _MockCluster() as mock:
            client = HttpClient(mock.backend_url)
            fixture = seed_fixture(client, need_auction=False)
            res = run_actuator(client, fixture["owner"]["token"], "admin", "Admin123!")
            self.assertTrue(res["passed"], res)
            dumped = json.dumps(res)
            self.assertNotIn("TOK_ADMIN", dumped)
            self.assertNotIn("Admin123!", dumped)
            self.assertNotIn(fixture["owner"]["token"], dumped)
            self.assertNotIn(FIXTURE_PASSWORD, dumped)

    def test_actuator_fails_on_public_prometheus(self):
        with _MockCluster(leak_prometheus=True) as mock:
            client = HttpClient(mock.backend_url)
            fixture = seed_fixture(client, need_auction=False)
            res = run_actuator(client, fixture["owner"]["token"], "admin", "Admin123!")
            self.assertFalse(res["passed"])
            failed_names = [c["name"] for c in res["checks"] if not c["passed"]]
            self.assertIn("anonymous_prometheus_denied", failed_names)
            self.assertIn("user_prometheus_denied", failed_names)

    def test_admission_503_retry_after_and_failure_detection(self):
        with _MockCluster(admission_slots=4) as mock:
            client = HttpClient(mock.backend_url)
            fixture = seed_fixture(client, need_auction=False)
            res = run_admission(client, fixture["owner"], total_requests=20, reject_max_p95_ms=5000.0)
            self.assertTrue(res["passed"], res)
            self.assertGreater(res["metrics"]["rejected503"], 0)
            self.assertEqual(res["metrics"]["rejected503"], res["metrics"]["retryAfterValidCount"])
            self.assertEqual(200, res["metrics"]["recoveryStatus"])

        with _MockCluster(admission_slots=4, omit_retry_after=True) as mock:
            client = HttpClient(mock.backend_url)
            fixture = seed_fixture(client, need_auction=False)
            res = run_admission(client, fixture["owner"], total_requests=20, reject_max_p95_ms=5000.0)
            self.assertFalse(res["passed"])

        with _MockCluster(admission_slots=4, inject_500_on_admission=True) as mock:
            client = HttpClient(mock.backend_url)
            fixture = seed_fixture(client, need_auction=False)
            res = run_admission(client, fixture["owner"], total_requests=20, reject_max_p95_ms=5000.0)
            self.assertFalse(res["passed"])

    def test_sse_max_clients_and_e2e_delivery(self):
        with _MockCluster(sse_max_clients=6) as mock:
            client = HttpClient(mock.backend_url)
            fixture = seed_fixture(client, need_auction=True)
            res = run_sse(
                mock.backend_url, client, fixture, max_clients=6, bid_count=5, event_timeout=5.0
            )
            self.assertTrue(res["passed"], res)
            self.assertEqual(6, res["metrics"]["opened200"])
            self.assertEqual(503, res["metrics"]["overflowStatus"])
            self.assertEqual(5, res["metrics"]["deliveredEvents"])
            self.assertIsNotNone(res["metrics"]["ackToSseLatencyMs"]["p95Ms"])
            # Give server threads a moment to observe client socket shutdown
            deadline = time.perf_counter() + 2.0
            while mock.sse_queues and time.perf_counter() < deadline:
                time.sleep(0.02)
            self.assertEqual(0, len(mock.sse_queues))

    def test_nginx_sse_limit_and_rate_limits(self):
        with _MockCluster(nginx_sse_limit=5, nginx_bid_allow=20, nginx_login_allow=10) as mock:
            backend_client = HttpClient(mock.backend_url)
            nginx_client = HttpClient(mock.nginx_url)
            fixture = seed_fixture(backend_client, need_auction=True)
            res = run_nginx(
                mock.nginx_url,
                nginx_client,
                fixture,
                sse_total=7,
                sse_limit=5,
                bid_burst=35,
                login_burst=15,
            )
            self.assertTrue(res["passed"], res)
            self.assertEqual({"200": 5, "503": 2}, res["metrics"]["sse"]["statuses"])
            self.assertEqual(15, res["metrics"]["bidBurst"]["statuses"]["429"])
            self.assertEqual(5, res["metrics"]["loginBurst"]["statuses"]["429"])

    def test_cli_all_report_and_exit_codes(self):
        import contextlib
        import io

        with _MockCluster(admission_slots=4, sse_max_clients=6) as mock:
            with tempfile.TemporaryDirectory() as tmpdir:
                out_file = Path(tmpdir) / "nfr-report.json"
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = main(
                        [
                            "--backend",
                            mock.backend_url,
                            "--nginx",
                            mock.nginx_url,
                            "--case",
                            "all",
                            "--admission-requests",
                            "20",
                            "--admission-reject-max-ms",
                            "5000",
                            "--sse-max-clients",
                            "6",
                            "--sse-bids",
                            "5",
                            "--output",
                            str(out_file),
                        ]
                    )
                self.assertEqual(0, code, buf.getvalue())
                self.assertTrue(out_file.exists())
                saved = json.loads(out_file.read_text(encoding="utf-8"))
                self.assertTrue(saved["overallPassed"])
                self.assertEqual(["actuator", "admission", "sse", "nginx"], saved["selectedCases"])
                self.assertNotIn("TOK_ADMIN", out_file.read_text(encoding="utf-8"))

        with _MockCluster(leak_prometheus=True) as mock:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(["--backend", mock.backend_url, "--case", "actuator"])
            self.assertEqual(1, code)


if __name__ == "__main__":
    sys.exit(main())

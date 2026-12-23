# Copyright 2026 The Krkn Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""
HTTP Health Check Plugin

This plugin provides HTTP-based health checking functionality for monitoring
web services and API endpoints during chaos engineering experiments.

Example configuration in config.yaml:
    health_checks:
      type: http_health_check
      interval: 2
      exit_on_failure: false       # Optional, default: false
      timeout: 3                   # Optional, default: 3 seconds
      config:
        - url: "http://example.com/health"
          method: GET              # Optional, default: GET (GET, HEAD)
          expected_status: 200     # Optional, int or list of ints (e.g. [200, 204]), default: 200
          headers:                 # Optional custom headers dict
            Accept: "application/json"
          bearer_token: "your-token"  # Optional Bearer auth
          # auth: "username,password" # Optional Basic auth (takes precedence over bearer_token)
          body_contains: "ok"      # Optional substring match in response body (GET only)
          timeout: 5               # Optional per-endpoint request timeout in seconds
          verify_url: true         # Optional, default: true

Notes:
    - Redirects (e.g. 301/302) are followed automatically by ``requests``, so
      ``expected_status`` is evaluated against the final response status code.
    - ``body_contains`` performs a literal substring check (``token in response.text``),
      so e.g. ``"READY"`` also matches ``"NOT_READY"``.
    - If both ``auth`` and ``bearer_token`` are configured, a warning is logged
      and Basic Auth takes precedence (matching legacy behavior).
"""

import logging
import math
import queue
import time
from datetime import datetime, timezone
from typing import Any, Optional

import requests
from krkn_lib.models.telemetry.models import HealthCheck

from krkn.health_checks.abstract_health_check_plugin import AbstractHealthCheckPlugin

DEFAULT_TIMEOUT = 3
DEFAULT_METHOD = "GET"
DEFAULT_EXPECTED_STATUS = (200,)
VALID_METHODS = {"GET", "HEAD"}


def _normalize_method(method: Any) -> str:
    """Normalize and validate an HTTP method name (GET or HEAD)."""
    if method is None:
        return DEFAULT_METHOD
    if not isinstance(method, str):
        raise ValueError(f"method must be a string, got {type(method).__name__}")
    normalized = method.strip().upper() or DEFAULT_METHOD
    if normalized not in VALID_METHODS:
        raise ValueError(
            f"method must be one of {', '.join(sorted(VALID_METHODS))}, got {normalized!r}"
        )
    return normalized


def _normalize_expected_status(expected_status: Any) -> tuple[int, ...]:
    """Normalize an expected HTTP status code or collection of codes (100-599)."""
    if expected_status is None:
        return DEFAULT_EXPECTED_STATUS
    if isinstance(expected_status, bool):
        raise ValueError("expected_status must be an integer or list of integers, got bool")

    if isinstance(expected_status, int):
        raw_items: list[Any] = [expected_status]
    elif isinstance(expected_status, str):
        stripped = expected_status.strip()
        if not stripped:
            return DEFAULT_EXPECTED_STATUS
        raw_items = [item.strip() for item in stripped.split(",")]
    elif isinstance(expected_status, (list, tuple, set)) and expected_status:
        raw_items = list(expected_status)
    else:
        raise ValueError("expected_status must be a non-empty integer or list of integers")

    codes: list[int] = []
    for item in raw_items:
        if isinstance(item, (bool, float)) or not (
            isinstance(item, int)
            or (isinstance(item, str) and item.strip().isascii() and item.strip().isdigit())
        ):
            raise ValueError(f"expected_status entries must be integers, got {item!r}")
        code = int(item)
        if not 100 <= code <= 599:
            raise ValueError(f"expected_status must be in 100-599, got {code}")
        if code not in codes:
            codes.append(code)
    return tuple(codes)


def _normalize_timeout(timeout: Any) -> int | float:
    """Normalize and validate a positive finite request timeout in seconds."""
    if timeout is None or (isinstance(timeout, str) and not timeout.strip()):
        return DEFAULT_TIMEOUT
    if isinstance(timeout, bool):
        raise ValueError("timeout must be a positive number, got bool")
    try:
        value: int | float = (
            timeout if isinstance(timeout, (int, float))
            else int(timeout.strip()) if isinstance(timeout, str) and timeout.strip().isdigit()
            else float(timeout)
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"timeout must be a positive number, got {timeout!r}") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"timeout must be positive and finite, got {timeout!r}")
    return value


def _normalize_body_contains(body_contains: Any, method: str) -> Optional[str]:
    """Validate optional response body substring check (disallowed for HEAD)."""
    if body_contains is None:
        return None
    if not isinstance(body_contains, str):
        raise ValueError(f"body_contains must be a string, got {type(body_contains).__name__}")
    if not body_contains:
        return None
    if method == "HEAD":
        raise ValueError("body_contains cannot be used with HTTP HEAD requests")
    return body_contains


def _parse_auth(raw_auth: Any) -> Optional[tuple[str, str]]:
    """Parse basic auth credentials from 'username,password' or a 2-item sequence."""
    if not raw_auth:
        return None
    if isinstance(raw_auth, (list, tuple)) and len(raw_auth) == 2:
        return (str(raw_auth[0]), str(raw_auth[1]))
    if isinstance(raw_auth, str) and "," in raw_auth:
        return tuple(raw_auth.split(",", 1))  # type: ignore[return-value]
    raise ValueError("auth must be in 'username,password' format")


def _build_headers(raw_headers: Any, bearer_token: Any) -> Optional[dict[str, str]]:
    """Build merged HTTP request headers from custom headers and optional bearer token."""
    merged: dict[str, str] = {}
    if raw_headers not in (None, ""):
        if not isinstance(raw_headers, dict):
            raise ValueError(f"headers must be a mapping, got {type(raw_headers).__name__}")
        for k, v in raw_headers.items():
            if k is None or v is None:
                continue
            key = str(k).strip()
            if not key:
                raise ValueError("header names cannot be empty")
            merged[key] = str(v)

    if bearer_token:
        if not isinstance(bearer_token, str):
            raise ValueError(f"bearer_token must be a string, got {type(bearer_token).__name__}")
        merged["Authorization"] = f"Bearer {bearer_token}"

    return merged or None


def _parse_verify_url(raw_verify: Any) -> bool | str:
    """Normalize TLS verification flag or CA bundle path."""
    if raw_verify in (None, ""):
        return True
    if isinstance(raw_verify, str) and raw_verify.strip().lower() in ("true", "false"):
        return raw_verify.strip().lower() == "true"
    return raw_verify


def _pick_option(
    check_config: dict[str, Any], section_config: dict[str, Any], key: str
) -> Any:
    """Return per-endpoint value when set and non-blank, else fall back to section default."""
    val = check_config.get(key)
    if val is not None and not (isinstance(val, str) and not val.strip()):
        return val
    return section_config.get(key)


class HttpHealthCheckPlugin(AbstractHealthCheckPlugin):
    """
    HTTP-based health check plugin that monitors web services by making periodic HTTP requests.

    This plugin tracks the health status of HTTP endpoints, detects status changes,
    and collects telemetry data about uptime and downtime periods.
    """

    def __init__(
        self,
        health_check_type: str = "http_health_check",
        iterations: int = 1,
        **kwargs
    ):
        """
        Initializes the HTTP health check plugin.

        :param health_check_type: the health check type identifier
        :param iterations: the number of chaos iterations to monitor
        :param kwargs: additional keyword arguments
        """
        super().__init__(health_check_type)
        self.iterations = iterations
        self.current_iterations = 0
        self.http_session = requests.Session()

    def close(self) -> None:
        """Close the HTTP session and release resources."""
        if self.http_session:
            self.http_session.close()
            self.http_session = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def get_health_check_types(self) -> list[str]:
        """
        Returns the health check types this plugin handles.

        :return: list of health check type identifiers
        """
        return ["http_health_check"]

    def get_config_key(self) -> str:
        """
        Returns the top-level config.yaml key this plugin reads from.

        :return: config key string
        """
        return "health_checks"

    def is_configured(self, config: dict[str, Any]) -> bool:
        """Run only when at least one HTTP check has a non-empty URL."""
        checks = config.get("config") or []
        if not isinstance(checks, list):
            return False
        return any(
            isinstance(check, dict) and str(check.get("url") or "").strip()
            for check in checks
        )

    def increment_iterations(self) -> None:
        """
        Increments the current iteration counter.

        :return: None
        """
        self.current_iterations += 1

    @classmethod
    def _prepare_checks(
        cls, config: dict[str, Any]
    ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """Extract and validate per-endpoint options upfront with section defaults."""
        prepared: list[tuple[dict[str, Any], dict[str, Any]]] = []
        section_headers = config.get("headers")
        if section_headers not in (None, "") and not isinstance(section_headers, dict):
            raise ValueError(f"headers must be a mapping, got {type(section_headers).__name__}")
        for check_config in config.get("config") or []:
            if not (isinstance(check_config, dict) and str(check_config.get("url") or "").strip()):
                continue
            check_headers = check_config.get("headers")
            if isinstance(section_headers, dict) and isinstance(check_headers, dict):
                raw_headers: Any = {**section_headers, **check_headers}
            elif check_headers not in (None, ""):
                raw_headers = check_headers
            else:
                raw_headers = section_headers
            method = _normalize_method(_pick_option(check_config, config, "method"))
            body_contains = _normalize_body_contains(
                _pick_option(check_config, config, "body_contains"), method
            )
            raw_status = _pick_option(check_config, config, "expected_status")
            auth = _parse_auth(check_config.get("auth"))
            bearer_token = check_config.get("bearer_token")
            if auth is not None and bearer_token:
                logging.warning(
                    "Both 'auth' and 'bearer_token' are configured for %s; "
                    "Basic auth takes precedence and 'bearer_token' will be ignored",
                    check_config["url"],
                )
                bearer_token = None
            opts = {
                "auth": auth,
                "headers": _build_headers(raw_headers, bearer_token),
                "verify_url": _parse_verify_url(check_config.get("verify_url")),
                "timeout": _normalize_timeout(_pick_option(check_config, config, "timeout")),
                "method": method,
                "expected_status": (
                    _normalize_expected_status(raw_status)
                    if raw_status is not None and str(raw_status).strip() != ""
                    else None
                ),
                "body_contains": body_contains,
            }
            prepared.append((check_config, opts))
        return prepared

    def _dispatch_request(self, url: str, opts: dict[str, Any]) -> dict[str, Any]:
        """Invoke make_request using positional arguments for mock compatibility."""
        extra = (
            (opts["timeout"], opts["method"], opts["expected_status"], opts["body_contains"])
            if (
                opts["timeout"] != DEFAULT_TIMEOUT
                or opts["method"] != DEFAULT_METHOD
                or opts["expected_status"] is not None
                or opts["body_contains"] is not None
            )
            else ()
        )
        return self.make_request(url, opts["auth"], opts["headers"], opts["verify_url"], *extra)

    def make_request(
        self,
        url: str,
        auth=None,
        headers=None,
        verify: bool | str = True,
        timeout: int | float = DEFAULT_TIMEOUT,
        method: str = DEFAULT_METHOD,
        expected_status=None,
        body_contains: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Makes an HTTP request to the specified URL and evaluates status and body checks.

        :param url: the URL to request
        :param auth: optional authentication tuple (username, password)
        :param headers: optional HTTP headers dictionary
        :param verify: whether to verify SSL certificates or path to CA bundle
        :param timeout: request timeout in seconds (must be positive)
        :param method: HTTP method (default: GET)
        :param expected_status: expected status code or sequence of status codes (default: 200)
        :param body_contains: optional substring expected in the response body
        :return: dictionary with url, status, status_code (and error if body check failed)
        """
        normalized_method = _normalize_method(method)
        normalized_timeout = _normalize_timeout(timeout)
        allowed_statuses = _normalize_expected_status(expected_status)
        normalized_body = _normalize_body_contains(body_contains, normalized_method)

        response_data: dict[str, Any] = {"url": url, "status": False, "status_code": 500}
        try:
            if self.http_session is None:
                raise RuntimeError("HTTP session is closed")
            req_kwargs = {
                "auth": auth,
                "headers": headers,
                "verify": verify,
                "timeout": normalized_timeout,
            }
            response = (
                self.http_session.get(url, **req_kwargs)
                if normalized_method == DEFAULT_METHOD
                else self.http_session.request(normalized_method, url, **req_kwargs)
            )
            status_matched = response.status_code in allowed_statuses
            body_matched = True
            if status_matched and normalized_body is not None:
                response_text = getattr(response, "text", None)
                body_matched = isinstance(response_text, str) and normalized_body in response_text

            response_data["status"] = status_matched and body_matched
            response_data["status_code"] = response.status_code
            if status_matched and not body_matched:
                response_data["error"] = f"response body did not contain {normalized_body!r}"
        except Exception as e:
            logging.debug(f"HTTP request to {url} failed: {e}")

        return response_data

    @staticmethod
    def _record_period(
        telemetry_list: list[HealthCheck],
        url: str,
        status: bool,
        status_code: Any,
        start_timestamp: datetime,
        end_timestamp: datetime,
        only_failures: bool,
    ) -> None:
        """Append a HealthCheck telemetry record for a monitored interval when eligible."""
        if only_failures and status:
            return
        telemetry_list.append(
            HealthCheck(
                {
                    "url": url,
                    "status": status,
                    "status_code": str(status_code),
                    "start_timestamp": start_timestamp.isoformat(),
                    "end_timestamp": end_timestamp.isoformat(),
                    "duration": (end_timestamp - start_timestamp).total_seconds(),
                    "phase": "during",
                }
            )
        )

    def run_health_check(
        self,
        config: dict[str, Any],
        telemetry_queue: queue.Queue,
    ) -> None:
        """
        Runs the HTTP health check monitoring loop.

        Continuously monitors the configured HTTP endpoints until the specified
        number of iterations is complete. Tracks status changes and collects
        telemetry data about uptime/downtime periods.

        :param config: the health check configuration dictionary
        :param telemetry_queue: a queue to put telemetry data for collection
        :return: None
        """
        if not config or not self.is_configured(config):
            logging.debug("HTTP health check config is not defined, skipping")
            return

        health_check_telemetry: list[HealthCheck] = []
        # Key by endpoint index so multiple checks sharing a URL track independently.
        health_check_tracker: dict[int, dict[str, Any]] = {}
        interval = config.get("interval", 2)
        only_failures = config.get("only_failures", False)
        section_exit_on_failure = config.get("exit_on_failure")

        try:
            prepared_checks = self._prepare_checks(config)
        except ValueError as e:
            logging.error(f"Invalid HTTP health check configuration: {e}")
            # Always fail the run on misconfiguration, even when exit_on_failure is False.
            if self.ret_value == 0:
                self.ret_value = 3
            telemetry_queue.put([])
            raise

        while self.current_iterations < self.iterations and not self._stop_event.is_set():
            for idx, (check_config, opts) in enumerate(prepared_checks):
                url = check_config["url"]

                try:
                    response = self._dispatch_request(url, opts)
                except Exception as e:
                    logging.error(f"Exception during HTTP health check: {e}")
                    response = {
                        "url": url,
                        "status": False,
                        "status_code": 500,
                    }

                should_exit = (
                    section_exit_on_failure
                    if section_exit_on_failure is not None
                    else check_config.get("exit_on_failure", False)
                )
                if not response["status"] and should_exit and self.ret_value == 0:
                    self.ret_value = 3

                prev = health_check_tracker.get(idx)
                if (
                    not response["status"]
                    and response.get("error")
                    and (
                        prev is None
                        or response["status"] != prev["status"]
                        or response["status_code"] != prev["status_code"]
                    )
                ):
                    log_fn = logging.error if should_exit else logging.warning
                    log_fn(
                        f"HTTP health check failed for {url} "
                        f"(status {response['status_code']}): {response['error']}"
                    )

                if prev is None:
                    health_check_tracker[idx] = {
                        "url": url,
                        "status": response["status"],
                        "status_code": response["status_code"],
                        "start_timestamp": datetime.now(),
                    }
                elif (
                    response["status_code"] != prev["status_code"]
                    or response["status"] != prev["status"]
                ):
                    transition_ts = datetime.now()
                    self._record_period(
                        health_check_telemetry,
                        prev["url"],
                        prev["status"],
                        prev["status_code"],
                        prev["start_timestamp"],
                        transition_ts,
                        only_failures,
                    )
                    # Start tracking the new state immediately instead of dropping it.
                    health_check_tracker[idx] = {
                        "url": url,
                        "status": response["status"],
                        "status_code": response["status_code"],
                        "start_timestamp": transition_ts,
                    }

            time.sleep(interval)

        # Record final status for all tracked endpoints
        health_check_end_timestamp = datetime.now()
        for entry in health_check_tracker.values():
            self._record_period(
                health_check_telemetry,
                entry["url"],
                entry["status"],
                entry["status_code"],
                entry["start_timestamp"],
                health_check_end_timestamp,
                only_failures,
            )

        # Put telemetry data in the queue
        telemetry_queue.put(health_check_telemetry)

    def run_once(
        self,
        config: dict[str, Any],
        telemetry_queue: queue.Queue = None,
        phase: str = None
    ) -> dict[str, Any]:
        """
        Runs a one-time HTTP health check for all configured endpoints.

        :param config: the health check configuration dictionary
        :param telemetry_queue: optional queue to put telemetry data
        :param phase: optional phase identifier (pre, during, post)
        :return: dictionary with results:
                 {
                   "passed": bool,
                   "failures": list of {"url": str, "status_code": int, "message": str},
                   "details": dict with per-URL status
                 }
        """
        if not config or not self.is_configured(config):
            logging.debug("HTTP health check config is not defined, skipping one-time check")
            return {"passed": True, "failures": [], "details": {}}

        failures = []
        details = {}
        only_failures = config.get("only_failures", False)
        try:
            prepared_checks = self._prepare_checks(config)
        except ValueError as e:
            logging.error(f"Invalid HTTP health check configuration: {e}")
            raise

        for check_config, opts in prepared_checks:
            url = check_config["url"]

            try:
                start_time = time.time()
                start_timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

                response = self._dispatch_request(url, opts)

                end_time = time.time()
                end_timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                duration = end_time - start_time

                detail_entry = {
                    "status_code": response["status_code"],
                    "passed": response["status"],
                }
                if "error" in response:
                    detail_entry["error"] = response["error"]
                # Preserve an earlier failure if multiple checks share the same URL.
                if url not in details or details[url].get("passed", True):
                    details[url] = detail_entry

                # Create telemetry record if queue provided
                # Only include if: not only_failures OR check failed
                if telemetry_queue is not None and (not only_failures or not response["status"]):
                    telemetry_record = {
                        "url": url,
                        "status": response["status"],
                        "status_code": str(response["status_code"]),
                        "start_timestamp": start_timestamp,
                        "end_timestamp": end_timestamp,
                        "duration": duration,
                        "phase": phase if phase else "during",
                    }
                    telemetry_queue.put(HealthCheck(telemetry_record))

                if not response["status"]:
                    if "error" in response:
                        message = (
                            f"HTTP health check failed for {url}: "
                            f"{response['error']} (status {response['status_code']})"
                        )
                    else:
                        message = (
                            f"HTTP health check failed for {url}: "
                            f"status {response['status_code']}"
                        )
                    failures.append({
                        "url": url,
                        "status_code": response["status_code"],
                        "message": message,
                    })
            except Exception as e:
                logging.error(f"Exception during one-time HTTP health check for {url}: {e}")
                details[url] = {"status_code": 500, "passed": False, "error": str(e)}
                failures.append({
                    "url": url,
                    "status_code": 500,
                    "message": f"HTTP health check exception for {url}: {str(e)}",
                })

        passed = len(failures) == 0
        return {
            "passed": passed,
            "failures": failures,
            "details": details,
        }

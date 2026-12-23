#!/usr/bin/env python3
"""
Test suite for HttpHealthCheckPlugin

This test file provides comprehensive coverage for the HTTP health check plugin:
- Plugin creation via factory
- HTTP request making with various authentication methods
- Health check monitoring with status tracking
- Failure detection and recovery tracking
- Exit on failure behavior
- Telemetry collection

How to run:
    # Run directly (requires full krkn environment with dependencies)
    python3 tests/test_http_health_check_plugin.py

    # Run from project root
    cd /path/to/kraken
    python3 tests/test_http_health_check_plugin.py

    # Run with pytest
    pytest tests/test_http_health_check_plugin.py -v

    # Run with unittest
    python3 -m unittest tests/test_http_health_check_plugin.py -v

    # Run specific test
    python3 -m unittest tests.test_http_health_check_plugin.TestHttpHealthCheckPlugin.test_make_request_success -v

    # Run with coverage
    coverage run -m pytest tests/test_http_health_check_plugin.py -v
    coverage report

Requirements:
    - requests library (pip install requests)
    - krkn_lib library (pip install krkn-lib)
    - All dependencies in requirements.txt
    - pytest (pip install pytest) if running via pytest — it is not in
      root requirements.txt; CI installs it in .github/workflows/tests.yml

Note:
    - Tests will be skipped if http_health_check plugin fails to load
    - Plugin may fail to load if 'requests' module is not installed
    - Use a virtual environment with all dependencies installed

Migrated from test_health_checker.py to use the plugin architecture.
"""

import queue
import sys
import os
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

# Add parent directory to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from krkn_lib.models.telemetry.models import HealthCheck
from krkn.health_checks import HealthCheckFactory, HealthCheckPluginNotFound


class TestHttpHealthCheckPlugin(unittest.TestCase):

    def setUp(self):
        """Set up test fixtures for HTTP health check plugin"""
        self.factory = HealthCheckFactory()

        # Skip tests if plugin not loaded (missing dependencies)
        if "http_health_check" not in self.factory.loaded_plugins:
            self.skipTest("HTTP health check plugin not loaded (missing dependencies)")

        self.plugin = self.factory.create_plugin("http_health_check", iterations=5)
        self.health_check_queue = queue.Queue()

    def tearDown(self):
        """Clean up after each test"""
        if hasattr(self, 'plugin'):
            self.plugin.close()
            self.plugin.current_iterations = 0
            self.plugin.set_return_value(0)

    def make_increment_side_effect(self, response_data):
        """Helper to create a side effect that increments current_iterations"""
        def side_effect(*args, **kwargs):
            self.plugin.current_iterations += 1
            return response_data
        return side_effect

    def _make_mock_session(self):
        """Create a mock session that returns a 200 response by default"""
        mock_session = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_session.get.return_value = mock_response
        return mock_session

    def test_make_request_success(self):
        """Test make_request returns success for 200 status code"""
        self.plugin.http_session = self._make_mock_session()

        result = self.plugin.make_request("http://example.com")

        self.assertEqual(result["url"], "http://example.com")
        self.assertEqual(result["status"], True)
        self.assertEqual(result["status_code"], 200)
        self.plugin.http_session.get.assert_called_once_with(
            "http://example.com",
            auth=None,
            headers=None,
            verify=True,
            timeout=3,
        )

    def test_make_request_with_auth(self):
        """Test make_request with basic authentication"""
        self.plugin.http_session = self._make_mock_session()

        auth = ("user", "pass")
        result = self.plugin.make_request("http://example.com", auth=auth)

        self.assertEqual(result["status"], True)
        self.plugin.http_session.get.assert_called_once_with(
            "http://example.com",
            auth=auth,
            headers=None,
            verify=True,
            timeout=3,
        )

    def test_make_request_with_bearer_token(self):
        """Test make_request with bearer token authentication"""
        self.plugin.http_session = self._make_mock_session()

        headers = {"Authorization": "Bearer token123"}
        result = self.plugin.make_request("http://example.com", headers=headers)

        self.assertEqual(result["status"], True)
        self.plugin.http_session.get.assert_called_once_with(
            "http://example.com",
            auth=None,
            headers=headers,
            verify=True,
            timeout=3,
        )

    def test_make_request_failure(self):
        """Test make_request returns failure for non-200 status code"""
        mock_session = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_session.get.return_value = mock_response
        self.plugin.http_session = mock_session

        result = self.plugin.make_request("http://example.com")

        self.assertEqual(result["status"], False)
        self.assertEqual(result["status_code"], 500)

    @patch("krkn.health_checks.http_health_check_plugin.logging.debug")
    def test_make_request_exception_is_logged_at_debug(self, mock_debug):
        """Test request exceptions are logged at debug level."""
        mock_session = MagicMock()
        mock_session.get.side_effect = RuntimeError("Connection error")
        self.plugin.http_session = mock_session

        result = self.plugin.make_request("http://example.com")

        self.assertEqual(result["status"], False)
        self.assertEqual(result["status_code"], 500)
        mock_debug.assert_called_once_with(
            "HTTP request to http://example.com failed: Connection error"
        )

    def test_make_request_with_verify_false(self):
        """Test make_request with SSL verification disabled"""
        self.plugin.http_session = self._make_mock_session()

        result = self.plugin.make_request("https://example.com", verify=False)

        self.assertEqual(result["status"], True)
        self.plugin.http_session.get.assert_called_once_with(
            "https://example.com",
            auth=None,
            headers=None,
            verify=False,
            timeout=3,
        )

    def test_make_request_network_error_returns_500(self):
        """Test make_request returns status 500 when the session raises"""
        mock_session = MagicMock()
        mock_session.get.side_effect = Exception("Connection refused")
        self.plugin.http_session = mock_session

        result = self.plugin.make_request("http://example.com")

        self.assertEqual(result["status"], False)
        self.assertEqual(result["status_code"], 500)

    def test_plugin_uses_session_for_connection_pooling(self):
        """Test that the plugin creates and holds a requests.Session"""
        import requests
        self.assertTrue(hasattr(self.plugin, 'http_session'))
        self.assertIsInstance(self.plugin.http_session, requests.Session)

    def test_session_reused_across_requests(self):
        """Test that the same session object is used for every make_request call"""
        self.plugin.http_session = self._make_mock_session()
        original_session = self.plugin.http_session

        self.plugin.make_request("http://example1.com")
        self.plugin.make_request("http://example2.com")

        self.assertIs(self.plugin.http_session, original_session)
        self.assertEqual(self.plugin.http_session.get.call_count, 2)

    def test_close_closes_session_and_sets_none(self):
        """Test that close() closes the session and sets it to None"""
        import requests
        mock_session = MagicMock(spec=requests.Session)
        self.plugin.http_session = mock_session

        self.plugin.close()

        mock_session.close.assert_called_once()
        self.assertIsNone(self.plugin.http_session)

    def test_close_twice_is_safe(self):
        """Test that calling close() twice does not raise"""
        self.plugin.close()
        self.plugin.close()  # must not raise
        self.assertIsNone(self.plugin.http_session)

    def test_context_manager_closes_session_on_exit(self):
        """Test that the plugin can be used as a context manager"""
        from krkn.health_checks.http_health_check_plugin import HttpHealthCheckPlugin
        with HttpHealthCheckPlugin(iterations=1) as plugin:
            mock_session = self._make_mock_session()
            plugin.http_session = mock_session
            plugin.make_request("http://example.com")
            mock_session.get.assert_called_once()
        self.assertIsNone(plugin.http_session)

    def test_plugin_creation(self):
        """Test plugin is created correctly via factory"""
        self.assertIsNotNone(self.plugin)
        self.assertEqual(self.plugin.iterations, 5)
        self.assertEqual(self.plugin.current_iterations, 0)
        self.assertEqual(self.plugin.get_return_value(), 0)

    def test_get_health_check_types(self):
        """Test plugin returns correct health check types"""
        types = self.plugin.get_health_check_types()
        self.assertIn("http_health_check", types)

    def test_increment_iterations(self):
        """Test increment_iterations method"""
        initial = self.plugin.current_iterations
        self.plugin.increment_iterations()
        self.assertEqual(self.plugin.current_iterations, initial + 1)

    def test_return_value_methods(self):
        """Test get/set return value methods"""
        self.assertEqual(self.plugin.get_return_value(), 0)

        self.plugin.set_return_value(2)
        self.assertEqual(self.plugin.get_return_value(), 2)

        self.plugin.set_return_value(0)
        self.assertEqual(self.plugin.get_return_value(), 0)

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_empty_config(self, mock_sleep, mock_make_request):
        """Test run_health_check with empty config skips checks"""
        config = {
            "config": [],
            "interval": 2
        }

        self.plugin.run_health_check(config, self.health_check_queue)

        mock_make_request.assert_not_called()

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_successful_requests(self, mock_sleep, mock_make_request):
        """Test run_health_check with all successful requests"""
        mock_make_request.side_effect = self.make_increment_side_effect({
            "url": "http://example.com",
            "status": True,
            "status_code": 200
        })

        config = {
            "config": [
                {
                    "url": "http://example.com",
                    "bearer_token": None,
                    "auth": None,
                    "exit_on_failure": False
                }
            ],
            "interval": 0.01
        }

        self.plugin.iterations = 2
        self.plugin.run_health_check(config, self.health_check_queue)

        # Should have telemetry
        self.assertFalse(self.health_check_queue.empty())
        telemetry = self.health_check_queue.get()
        self.assertEqual(len(telemetry), 1)
        self.assertEqual(telemetry[0].status, True)

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_exit_on_failure(self, mock_sleep, mock_make_request):
        """Test run_health_check sets ret_value=2 when exit_on_failure is True"""
        mock_make_request.side_effect = self.make_increment_side_effect({
            "url": "http://example.com",
            "status": False,
            "status_code": 500
        })

        config = {
            "config": [
                {
                    "url": "http://example.com",
                    "bearer_token": None,
                    "auth": None,
                    "exit_on_failure": True
                }
            ],
            "interval": 0.01
        }

        self.plugin.iterations = 1
        self.plugin.run_health_check(config, self.health_check_queue)

        # ret_value should be set to 3 on health check failure
        self.assertEqual(self.plugin.get_return_value(), 3)

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_section_exit_on_failure(self, mock_sleep, mock_make_request):
        """Test section-level exit_on_failure applies to endpoint failures."""
        mock_make_request.side_effect = self.make_increment_side_effect({
            "url": "http://example.com",
            "status": False,
            "status_code": 500
        })

        config = {
            "exit_on_failure": True,
            "config": [{"url": "http://example.com"}],
            "interval": 0.01
        }

        self.plugin.iterations = 1
        self.plugin.run_health_check(config, self.health_check_queue)

        self.assertEqual(self.plugin.get_return_value(), 3)

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_uses_boolean_status(self, mock_sleep, mock_make_request):
        """Test status decisions do not depend on the status code type."""
        mock_make_request.side_effect = self.make_increment_side_effect({
            "url": "http://example.com",
            "status": True,
            "status_code": "200",
        })

        config = {
            "config": [{
                "url": "http://example.com",
                "exit_on_failure": True,
            }],
            "interval": 0.01,
        }

        self.plugin.iterations = 1
        self.plugin.run_health_check(config, self.health_check_queue)

        self.assertEqual(self.plugin.get_return_value(), 0)
        telemetry = self.health_check_queue.get()
        self.assertTrue(telemetry[0].status)

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_multiple_urls(self, mock_sleep, mock_make_request):
        """Test run_health_check with multiple URLs"""
        call_count = [0]
        def side_effect(*args, **kwargs):
            call_count[0] += 1
            # Increment only after both URLs are called (one iteration)
            if call_count[0] % 2 == 0:
                self.plugin.current_iterations += 1
            return {
                "url": args[0] if args else "http://example.com",
                "status": True,
                "status_code": 200
            }

        mock_make_request.side_effect = side_effect

        config = {
            "config": [
                {
                    "url": "http://example1.com",
                    "bearer_token": None,
                    "auth": None,
                    "exit_on_failure": False
                },
                {
                    "url": "http://example2.com",
                    "bearer_token": None,
                    "auth": None,
                    "exit_on_failure": False
                }
            ],
            "interval": 0.01
        }

        self.plugin.iterations = 1
        self.plugin.run_health_check(config, self.health_check_queue)

        # Should have called make_request for both URLs
        self.assertEqual(mock_make_request.call_count, 2)

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    def test_run_health_check_failure_then_recovery(self, mock_make_request):
        """Test run_health_check records a telemetry entry when status changes"""
        call_count = [0]

        def side_effect(*_):
            self.plugin.current_iterations += 1
            call_count[0] += 1
            if call_count[0] == 1:
                return {"url": "http://example.com", "status": False, "status_code": 500}
            return {"url": "http://example.com", "status": True, "status_code": 200}

        mock_make_request.side_effect = side_effect

        config = {
            "config": [{"url": "http://example.com", "bearer_token": None, "auth": None, "exit_on_failure": False}],
            "interval": 0.01,
        }

        self.plugin.iterations = 3
        self.plugin.run_health_check(config, self.health_check_queue)

        self.assertFalse(self.health_check_queue.empty())
        telemetry = self.health_check_queue.get()
        self.assertGreaterEqual(len(telemetry), 1)
        change_entry = telemetry[0]
        self.assertFalse(change_entry.status)

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_with_bearer_token(self, mock_sleep, mock_make_request):
        """Test run_health_check passes bearer token header to make_request"""
        mock_make_request.side_effect = self.make_increment_side_effect({
            "url": "http://example.com", "status": True, "status_code": 200
        })

        config = {
            "config": [{"url": "http://example.com", "bearer_token": "test-token-123", "auth": None, "exit_on_failure": False}],
            "interval": 0.01,
        }

        self.plugin.iterations = 1
        self.plugin.run_health_check(config, self.health_check_queue)

        call_args = mock_make_request.call_args
        self.assertEqual(call_args[0][2]["Authorization"], "Bearer test-token-123")

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_with_auth(self, mock_sleep, mock_make_request):
        """Test run_health_check passes auth tuple to make_request"""
        mock_make_request.side_effect = self.make_increment_side_effect({
            "url": "http://example.com", "status": True, "status_code": 200
        })

        config = {
            "config": [{"url": "http://example.com", "bearer_token": None, "auth": "user,pass", "exit_on_failure": False}],
            "interval": 0.01,
        }

        self.plugin.iterations = 1
        self.plugin.run_health_check(config, self.health_check_queue)

        call_args = mock_make_request.call_args
        self.assertEqual(call_args[0][1], ("user", "pass"))

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_exit_on_failure_not_set_on_success(self, mock_sleep, mock_make_request):
        """Test run_health_check does not set ret_value when request succeeds"""
        mock_make_request.side_effect = self.make_increment_side_effect({
            "url": "http://example.com", "status": True, "status_code": 200
        })

        config = {
            "config": [{"url": "http://example.com", "bearer_token": None, "auth": None, "exit_on_failure": True}],
            "interval": 0.01,
        }

        self.plugin.iterations = 1
        self.plugin.run_health_check(config, self.health_check_queue)

        self.assertEqual(self.plugin.get_return_value(), 0)

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_with_verify_url_false(self, mock_sleep, mock_make_request):
        """Test run_health_check passes verify=False to make_request"""
        mock_make_request.side_effect = self.make_increment_side_effect({
            "url": "https://example.com", "status": True, "status_code": 200
        })

        config = {
            "config": [{"url": "https://example.com", "bearer_token": None, "auth": None, "exit_on_failure": False, "verify_url": False}],
            "interval": 0.01,
        }

        self.plugin.iterations = 1
        self.plugin.run_health_check(config, self.health_check_queue)

        call_args = mock_make_request.call_args
        self.assertEqual(call_args[0][3], False)

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_exception_handling(self, mock_sleep, mock_make_request):
        """Test run_health_check does not raise when make_request throws"""
        def side_effect(*args, **kwargs):
            self.plugin.current_iterations += 1
            raise Exception("Connection error")

        mock_make_request.side_effect = side_effect

        config = {
            "config": [{"url": "http://example.com", "bearer_token": None, "auth": None, "exit_on_failure": False}],
            "interval": 0.01,
        }

        self.plugin.iterations = 1
        self.plugin.run_health_check(config, self.health_check_queue)  # must not raise

    @patch('krkn.health_checks.http_health_check_plugin.HttpHealthCheckPlugin.make_request')
    @patch('time.sleep')
    def test_run_health_check_custom_interval(self, mock_sleep, mock_make_request):
        """Test run_health_check sleeps for the configured interval"""
        mock_make_request.side_effect = self.make_increment_side_effect({
            "url": "http://example.com", "status": True, "status_code": 200
        })

        config = {
            "config": [{"url": "http://example.com", "bearer_token": None, "auth": None, "exit_on_failure": False}],
            "interval": 5,
        }

        self.plugin.iterations = 2
        self.plugin.run_health_check(config, self.health_check_queue)

        mock_sleep.assert_called_with(5)

    def test_make_request_head_method_and_custom_expected_status(self):
        """Test HEAD method and custom expected_status codes in make_request"""
        mock_session = MagicMock()
        mock_response = MagicMock(status_code=204, text="")
        mock_session.request.return_value = mock_response
        self.plugin.http_session = mock_session

        result = self.plugin.make_request(
            "http://example.com/ready",
            method="head",
            expected_status=[200, 204],
            timeout=5,
        )

        self.assertTrue(result["status"])
        self.assertEqual(result["status_code"], 204)
        mock_session.request.assert_called_once_with(
            "HEAD",
            "http://example.com/ready",
            auth=None,
            headers=None,
            verify=True,
            timeout=5,
        )

    def test_make_request_rejects_unsupported_methods_and_invalid_options(self):
        """Test invalid methods (including POST), floats in expected_status, HEAD+body_contains, and bad timeout"""
        self.plugin.http_session = self._make_mock_session()

        for bad_kwargs in [
            {"method": "POST"},
            {"method": "TRACE"},
            {"expected_status": [200.9]},
            {"expected_status": 200.5},
            {"expected_status": True},
            {"expected_status": 999},
            {"method": "HEAD", "body_contains": "ok"},
            {"timeout": 0},
            {"timeout": -1},
            {"timeout": True},
            {"timeout": float("nan")},
        ]:
            with self.subTest(bad_kwargs=bad_kwargs):
                with self.assertRaises(ValueError):
                    self.plugin.make_request("http://example.com", **bad_kwargs)

    def test_make_request_body_contains_pass_and_fail(self):
        """Test response body substring validation preserves real HTTP status code"""
        mock_session = MagicMock()
        mock_session.get.side_effect = [
            MagicMock(status_code=200, text='{"status":"READY"}'),
            MagicMock(status_code=200, text='{"status":"DOWN"}'),
        ]
        self.plugin.http_session = mock_session

        ok_res = self.plugin.make_request("http://example.com", body_contains="READY")
        self.assertTrue(ok_res["status"])
        self.assertEqual(ok_res["status_code"], 200)

        fail_res = self.plugin.make_request("http://example.com", body_contains="READY")
        self.assertFalse(fail_res["status"])
        self.assertEqual(fail_res["status_code"], 200)
        self.assertIn("READY", fail_res["error"])

    def test_run_once_merges_section_and_check_headers_and_preserves_failure(self):
        """Test run_once merges headers + bearer_token and does not overwrite a same-URL failure"""
        mock_session = MagicMock()
        mock_session.get.side_effect = [
            MagicMock(status_code=200, text="DOWN"),
            MagicMock(status_code=200, text="OK"),
        ]
        self.plugin.http_session = mock_session

        result = self.plugin.run_once(
            {
                "timeout": 4,
                "headers": {"Accept": "application/json", "X-Shared": "base", "X-Empty": None},
                "config": [
                    {
                        "url": "http://example.com/health",
                        "headers": {"X-Check": "first"},
                        "bearer_token": "tok-1",
                        "body_contains": "READY",
                    },
                    {
                        "url": "http://example.com/health",
                        "headers": {"X-Check": "second"},
                    },
                ],
            }
        )

        self.assertFalse(result["passed"])
        self.assertEqual(len(result["failures"]), 1)
        self.assertFalse(result["details"]["http://example.com/health"]["passed"])

        first_call = mock_session.get.call_args_list[0]
        self.assertEqual(
            first_call.kwargs["headers"],
            {
                "Accept": "application/json",
                "X-Shared": "base",
                "X-Check": "first",
                "Authorization": "Bearer tok-1",
            },
        )
        self.assertEqual(first_call.kwargs["timeout"], 4)

    @patch('krkn.health_checks.http_health_check_plugin.logging.error')
    @patch('time.sleep')
    def test_run_health_check_records_mid_run_failure_and_recovery(self, mock_sleep, mock_error):
        """Test healthy -> failed (200 DOWN) -> healthy transition logs cause, records failure, and sets ret_value=3"""
        mock_session = MagicMock()
        responses = [
            MagicMock(status_code=200, text="READY"),
            MagicMock(status_code=200, text="DOWN"),
            MagicMock(status_code=200, text="READY"),
        ]

        def get_side_effect(*args, **kwargs):
            self.plugin.current_iterations += 1
            return responses.pop(0)

        mock_session.get.side_effect = get_side_effect
        self.plugin.http_session = mock_session
        self.plugin.iterations = 3

        self.plugin.run_health_check(
            {
                "interval": 0.01,
                "exit_on_failure": True,
                "config": [{"url": "http://example.com", "body_contains": "READY"}],
            },
            self.health_check_queue,
        )

        self.assertEqual(self.plugin.get_return_value(), 3)
        telemetry = self.health_check_queue.get()
        statuses = [entry.status for entry in telemetry]
        self.assertEqual(statuses, [True, False, True])
        mock_error.assert_called_once()
        self.assertIn("did not contain 'READY'", mock_error.call_args.args[0])

    @patch('time.sleep')
    def test_run_health_check_tracks_same_url_checks_independently(self, mock_sleep):
        """Test two checks on the same URL with different methods/conditions track separately"""
        mock_session = MagicMock()
        call_count = [0]

        def request_side_effect(*args, **kwargs):
            return MagicMock(status_code=204, text="")

        def get_side_effect(*args, **kwargs):
            call_count[0] += 1
            self.plugin.current_iterations += 1
            return MagicMock(status_code=200, text="DOWN" if call_count[0] == 1 else "READY")

        mock_session.request.side_effect = request_side_effect
        mock_session.get.side_effect = get_side_effect
        self.plugin.http_session = mock_session
        self.plugin.iterations = 2

        self.plugin.run_health_check(
            {
                "interval": 0.01,
                "only_failures": True,
                "config": [
                    {"url": "http://example.com", "method": "HEAD", "expected_status": 204},
                    {"url": "http://example.com", "method": "GET", "body_contains": "READY"},
                ],
            },
            self.health_check_queue,
        )

        telemetry = self.health_check_queue.get()
        self.assertEqual(len(telemetry), 1)
        self.assertFalse(telemetry[0].status)
        self.assertEqual(telemetry[0].status_code, "200")
        self.assertEqual(mock_session.request.call_count, 2)
        self.assertEqual(mock_session.get.call_count, 2)
        for call in mock_session.request.call_args_list:
            self.assertEqual(call.args[0], "HEAD")

    def test_invalid_config_raises_before_making_requests(self):
        """Test invalid method or timeout fails upfront even when non-blocking"""
        mock_session = self._make_mock_session()
        self.plugin.http_session = mock_session

        for bad_config in [
            {"exit_on_failure": False, "config": [{"url": "http://example.com", "method": "POST"}]},
            {"exit_on_failure": False, "config": [{"url": "http://example.com", "timeout": 0}]},
        ]:
            with self.subTest(bad_config=bad_config):
                self.plugin.set_return_value(0)
                q = queue.Queue()
                with self.assertRaises(ValueError):
                    self.plugin.run_once(bad_config)
                with self.assertRaises(ValueError):
                    self.plugin.run_health_check(bad_config, q)
                self.assertEqual(self.plugin.get_return_value(), 3)
                self.assertEqual(q.get(), [])
                mock_session.get.assert_not_called()
                mock_session.request.assert_not_called()

    @patch('krkn.health_checks.http_health_check_plugin.logging.warning')
    @patch('time.sleep')
    def test_auth_and_bearer_token_warns_and_uses_basic_auth(self, mock_sleep, mock_warning):
        """Test setting both auth and bearer_token warns and preserves Basic auth precedence"""
        mock_session = self._make_mock_session()
        mock_session.get.side_effect = lambda *args, **kwargs: (
            setattr(self.plugin, "current_iterations", self.plugin.current_iterations + 1)
            or MagicMock(status_code=200, text="OK")
        )
        self.plugin.http_session = mock_session

        cfg = {
            "interval": 0.01,
            "config": [
                {
                    "url": "http://example.com/health",
                    "auth": "user,pass",
                    "bearer_token": "ignored-token",
                    "headers": {"Accept": "application/json"},
                }
            ],
        }

        result = self.plugin.run_once(cfg)
        self.assertTrue(result["passed"])
        first_call = mock_session.get.call_args_list[0]
        self.assertEqual(first_call.kwargs["auth"], ("user", "pass"))
        self.assertEqual(first_call.kwargs["headers"], {"Accept": "application/json"})

        self.plugin.current_iterations = 0
        self.plugin.iterations = 1
        self.plugin.run_health_check(cfg, self.health_check_queue)
        self.assertEqual(self.plugin.get_return_value(), 0)
        second_call = mock_session.get.call_args_list[1]
        self.assertEqual(second_call.kwargs["auth"], ("user", "pass"))
        self.assertEqual(second_call.kwargs["headers"], {"Accept": "application/json"})
        self.assertEqual(mock_warning.call_count, 2)
        for call in mock_warning.call_args_list:
            self.assertIn("Basic auth takes precedence", call.args[0])


class TestHttpHealthCheckPluginFactory(unittest.TestCase):
    """Test factory-specific functionality"""

    def test_factory_loads_http_plugin(self):
        """Test that factory loads HTTP health check plugin"""
        factory = HealthCheckFactory()

        # May not be loaded if dependencies missing
        if "http_health_check" not in factory.loaded_plugins:
            self.skipTest("HTTP health check plugin not loaded (missing dependencies)")

        self.assertIn("http_health_check", factory.loaded_plugins)

    def test_factory_creates_http_plugin(self):
        """Test factory creates HTTP plugin instances"""
        factory = HealthCheckFactory()

        if "http_health_check" not in factory.loaded_plugins:
            self.skipTest("HTTP health check plugin not loaded (missing dependencies)")

        plugin = factory.create_plugin("http_health_check", iterations=10)
        self.assertIsNotNone(plugin)
        self.assertEqual(plugin.iterations, 10)
        self.assertEqual(plugin.__class__.__name__, "HttpHealthCheckPlugin")


if __name__ == "__main__":
    unittest.main()

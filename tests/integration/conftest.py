"""
Read more about conftest.py under: https://docs.pytest.org/en/stable/reference/fixtures.html
"""
import logging
import os
import shutil
import time
from typing import Any, Callable

import pytest

from pyload.core import Core

logger = logging.getLogger(__name__)


class RetryingTestClient:
    """
    Wraps a Flask test client to automatically handle 429 (rate limit) responses.

    When a 429 response is received, this client:
    1. Parses X-RateLimit-Reset (unix timestamp) or Retry-After (seconds) header
    2. Mocks time advancement to the reset/wait point
    3. Automatically retries the request
    4. Returns the successful response or raises after max retries exceeded
    """

    MAX_RETRIES = 3

    def __init__(self, test_client, monkeypatch, app=None):
        self.client = test_client
        self.monkeypatch = monkeypatch
        self._mock_time = None
        self._app = app or getattr(test_client, 'application', None)

    @property
    def application(self):
        """Proxy the application attribute from the wrapped test client or stored app."""
        return self._app

    def __getattr__(self, name):
        """Proxy any other attribute access to the wrapped client."""
        return getattr(self.client, name)

    def get(self, *args, **kwargs):
        return self._request_with_retry(self.client.get, *args, **kwargs)

    def post(self, *args, **kwargs):
        return self._request_with_retry(self.client.post, *args, **kwargs)

    def put(self, *args, **kwargs):
        return self._request_with_retry(self.client.put, *args, **kwargs)

    def delete(self, *args, **kwargs):
        return self._request_with_retry(self.client.delete, *args, **kwargs)

    def patch(self, *args, **kwargs):
        return self._request_with_retry(self.client.patch, *args, **kwargs)

    def head(self, *args, **kwargs):
        return self._request_with_retry(self.client.head, *args, **kwargs)

    def options(self, *args, **kwargs):
        return self._request_with_retry(self.client.options, *args, **kwargs)

    def _request_with_retry(
        self,
        request_method: Callable,
        *args,
        **kwargs
    ) -> Any:
        """
        Execute HTTP request with automatic 429 retry logic.

        Args:
            request_method: The test client method (get, post, etc.)
            *args: Positional arguments for the request method
            **kwargs: Keyword arguments for the request method

        Returns:
            Response object from successful request or after max retries

        Raises:
            RuntimeError: If max retries exceeded without successful response
        """
        retry_count = 0
        current_time = time.time()

        while retry_count <= self.MAX_RETRIES:
            # Make the request
            response = request_method(*args, **kwargs)

            # If not rate limited, return response
            if response.status_code != 429:
                return response

            # If we've hit max retries, raise error
            if retry_count >= self.MAX_RETRIES:
                logger.error(
                    f"Rate limit not cleared after {self.MAX_RETRIES} retries for "
                    f"{request_method.__self__.__class__.__name__} request"
                )
                return response

            # Parse rate limit reset information
            wait_seconds = self._parse_rate_limit_headers(response, current_time)

            if wait_seconds <= 0:
                logger.warning(
                    f"Received 429 but could not parse rate limit headers. "
                    f"Headers: {dict(response.headers)}"
                )
                wait_seconds = 1

            # Advance mocked time
            new_time = current_time + wait_seconds
            self._mock_time_to(new_time)
            current_time = new_time

            retry_count += 1
            logger.info(
                f"Rate limit hit (429). Retry {retry_count}/{self.MAX_RETRIES} "
                f"after {wait_seconds}s delay."
            )

        return response

    def _parse_rate_limit_headers(self, response, current_time: float) -> float:
        """
        Parse X-RateLimit-Reset or Retry-After header to determine wait time.

        Args:
            response: Flask response object
            current_time: Current time (from mocked or real time.time())

        Returns:
            Seconds to wait before retry
        """
        headers = response.headers

        # Check Retry-After (seconds)
        if 'Retry-After' in headers:
            try:
                wait_seconds = float(headers['Retry-After'])
                return max(wait_seconds + 1.0, 60.0)
            except (ValueError, TypeError):
                logger.warning(
                    f"Invalid Retry-After header: {headers['Retry-After']}"
                )

        # Check X-RateLimit-Reset (unix timestamp)
        if 'X-RateLimit-Reset' in headers:
            try:
                reset_time = int(headers['X-RateLimit-Reset'])
                wait_seconds = reset_time - current_time
                return max(wait_seconds + 1.0, 60.0)
            except (ValueError, TypeError):
                logger.warning(
                    f"Invalid X-RateLimit-Reset header: {headers['X-RateLimit-Reset']}"
                )

        # Default fallback
        logger.warning("No rate limit headers found in 429 response")
        return 60.0

    def _mock_time_to(self, target_time: float) -> None:
        """
        Patch time.time() to return target_time for test execution.

        Args:
            target_time: Unix timestamp to mock time to
        """
        def mock_time():
            return target_time

        self.monkeypatch.setattr('time.time', mock_time)
        self._mock_time = target_time
        logger.debug(f"Mocked time to {target_time}")


@pytest.fixture(scope="session")
def pyload_core():
    test_dir = os.path.dirname(__file__)
    test_data_dir = os.path.join(test_dir, ".pyload_test_data")
    try:
        # Return to clean state before running tests
        shutil.rmtree(test_data_dir, ignore_errors=True)
    except (FileNotFoundError, PermissionError):
        pass

    core = Core(userdir=test_data_dir, tempdir=f"{test_data_dir}/tmp", storagedir=None, debug=True, reset=None, dry=False, api_spec=False)
    yield core

@pytest.fixture(scope="session")
def api_key(pyload_core):
    return pyload_core.api.generate_apikey("pyload", "pyload")["data"]["key"]

@pytest.fixture(scope="session")
def app(pyload_core):
    app = pyload_core.webserver.app
    app.config.update({
        "TESTING": True,
    })
    yield app

@pytest.fixture(scope="session")
def client(app):
    return app.test_client()

@pytest.fixture
def resilient_client(client, app, monkeypatch):
    """
    Test client wrapper that automatically handles 429 rate limit responses.

    This fixture provides a drop-in replacement for the regular client fixture
    that automatically:
    - Detects 429 (Too Many Requests) responses
    - Parses X-RateLimit-Reset or Retry-After headers
    - Mocks time advancement to the reset/retry point
    - Automatically retries the request

    Usage:
        def test_something(resilient_client, api_key):
            response = resilient_client.get("/api/endpoint", headers={...})
            # If 429 is hit, it's automatically handled and retried
    """
    return RetryingTestClient(client, monkeypatch, app)


@pytest.fixture
def new_resilient_client(app, monkeypatch):
    """Factory fixture to create a new independent resilient client (e.g. for a separate user session)."""
    return lambda: RetryingTestClient(app.test_client(), monkeypatch, app)

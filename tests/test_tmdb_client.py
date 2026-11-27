import time

import pytest

from services.tmdb_service import RateLimiter, TMDBAuthError, TMDBClient, TMDBNotFound


class FakeResponse:
    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.headers = headers or {}
        self.text = str(payload)

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        return self.responses.pop(0)


def make_client(responses, **kwargs):
    session = FakeSession(responses)
    client = TMDBClient(api_key="k", requests_per_second=1000, session=session, **kwargs)
    return client, session


def test_requires_credentials():
    with pytest.raises(TMDBAuthError):
        TMDBClient()


def test_retries_after_429_and_uses_api_key():
    client, session = make_client([FakeResponse(429, headers={"Retry-After": "0.01"}),
                                   FakeResponse(200, {"genres": [{"id": 1, "name": "A"}]})])
    assert client.genres() == [{"id": 1, "name": "A"}]
    assert len(session.calls) == 2
    assert session.calls[0][1]["api_key"] == "k"


def test_not_found_and_auth_errors_are_not_retried():
    client, session = make_client([FakeResponse(404)])
    with pytest.raises(TMDBNotFound):
        client.movie_details(1)
    assert len(session.calls) == 1
    client, _ = make_client([FakeResponse(401)])
    with pytest.raises(TMDBAuthError):
        client.genres()


def test_bearer_token_header():
    session = FakeSession([])
    TMDBClient(read_token="tok", session=session)
    assert session.headers["Authorization"] == "Bearer tok"


def test_rate_limiter_spaces_requests():
    limiter = RateLimiter(requests_per_second=50)
    start = time.monotonic()
    for _ in range(6):
        limiter.wait()
    assert time.monotonic() - start >= 5 / 50 * 0.9

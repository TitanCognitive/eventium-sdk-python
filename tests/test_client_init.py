"""Client construction, configuration resolution and validation."""

from __future__ import annotations

import pytest

import eventium
from eventium import EventiumConfigError
from eventium._base import DEFAULT_BASE_URL, resolve_options


def test_default_base_url_is_production():
    options = resolve_options(api_key="evk_x", environ={})
    assert options.base_url == DEFAULT_BASE_URL == "https://api.eventium.ai"


def test_api_key_is_read_from_environment():
    options = resolve_options(environ={"EVENTIUM_API_KEY": "evk_from_env"})
    assert options.api_key == "evk_from_env"


def test_explicit_api_key_beats_environment():
    options = resolve_options(
        api_key="evk_explicit", environ={"EVENTIUM_API_KEY": "evk_from_env"}
    )
    assert options.api_key == "evk_explicit"


def test_a_bearer_token_in_the_environment_is_REFUSED_not_resolved():
    """Inverted 2026-11-29: this asserted the environment variable RESOLVED.

    It no longer does, and the behaviour change is deliberate. Measured in
    production with invalid credentials only:

        Bearer only  ->  401 "Bearer compatibility has expired.
                              Exchange it through /api/auth/session."

    and the published contract dropped `BearerAuth` entirely. So a resolved
    bearer credential is one that 401s on every call. The stale-environment
    -variable case is the realistic one -- R1X-080 named it by name -- and it
    is why the refusal is at construction rather than at the first request.

    Kept at this location, rather than deleted as superseded by
    test_bearer_credential_is_retired.py, so that nothing re-adds the old
    behaviour here without a test failing.
    """

    import pytest

    import eventium

    with pytest.raises(eventium.EventiumConfigError) as caught:
        resolve_options(environ={"EVENTIUM_BEARER_TOKEN": "jwt-value"})
    assert "Bearer compatibility has expired" in str(caught.value)


def test_base_url_is_read_from_environment_and_trailing_slash_stripped():
    options = resolve_options(
        environ={"EVENTIUM_BASE_URL": "https://api.eventium.test/"}
    )
    assert options.base_url == "https://api.eventium.test"


def test_two_credentials_are_refused():
    with pytest.raises(EventiumConfigError, match="not both"):
        resolve_options(api_key="evk_x", bearer_token="jwt", environ={})


def test_blank_credential_is_treated_as_absent():
    options = resolve_options(api_key="   ", environ={})
    assert options.api_key is None


def test_no_credential_is_allowed_for_public_operations():
    options = resolve_options(environ={})
    assert options.api_key is None and options.bearer_token is None


@pytest.mark.parametrize(
    "bad",
    ["not-a-url", "ftp://api.eventium.ai", "https://", "https://h/x?a=1", "https://h/x#f"],
)
def test_invalid_base_url_is_refused(bad: str):
    with pytest.raises(EventiumConfigError):
        resolve_options(api_key="evk_x", base_url=bad, environ={})


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_base_url_falls_back_to_the_default(blank: str):
    # Deliberate: `os.environ.get("EVENTIUM_BASE_URL", "")` is the common way
    # to read it, and an unset variable should mean the documented default
    # rather than a constructor error.
    assert resolve_options(base_url=blank, environ={}).base_url == DEFAULT_BASE_URL


def test_credential_over_plaintext_http_is_refused():
    with pytest.raises(EventiumConfigError, match="plaintext"):
        resolve_options(api_key="evk_x", base_url="http://api.example.com", environ={})


def test_plaintext_http_is_allowed_for_localhost():
    options = resolve_options(api_key="evk_x", base_url="http://localhost:5000", environ={})
    assert options.base_url == "http://localhost:5000"


def test_plaintext_http_without_a_credential_is_allowed():
    options = resolve_options(base_url="http://api.example.com", environ={})
    assert options.base_url == "http://api.example.com"


def test_credential_in_default_headers_is_refused():
    for header in ("X-Api-Key", "x-api-key", "Authorization"):
        with pytest.raises(EventiumConfigError, match="default_headers"):
            resolve_options(default_headers={header: "secret"}, environ={})


def test_default_headers_are_kept():
    options = resolve_options(default_headers={"X-Tenant": "acme"}, environ={})
    assert options.default_headers == {"X-Tenant": "acme"}


def test_max_retries_and_retry_cannot_both_be_set():
    with pytest.raises(EventiumConfigError, match="not both"):
        resolve_options(max_retries=1, retry=eventium.RetryPolicy(), environ={})


def test_max_retries_overrides_the_default_policy():
    options = resolve_options(max_retries=5, environ={})
    assert options.retry.max_retries == 5


def test_negative_max_retries_is_refused():
    with pytest.raises(EventiumConfigError, match="max_retries"):
        resolve_options(max_retries=-1, environ={})


def test_numeric_timeout_is_expanded_per_phase():
    options = resolve_options(timeout=45, environ={})
    assert options.timeout.read == 45.0
    # A connect phase does not inherit a long read budget: a 45s connect is
    # already a failure, not patience.
    assert options.timeout.connect == 10.0


def test_zero_timeout_is_refused():
    with pytest.raises(EventiumConfigError, match="timeout"):
        resolve_options(timeout=0, environ={})


def test_non_numeric_timeout_is_refused():
    with pytest.raises(EventiumConfigError, match="timeout"):
        resolve_options(timeout="fast", environ={})


def test_timeout_instance_is_passed_through():
    timeout = eventium.Timeout(connect=1.0, read=2.0, write=3.0, pool=4.0)
    assert resolve_options(timeout=timeout, environ={}).timeout is timeout


def test_is_authenticated_reflects_credential_presence():
    with eventium.Eventium(api_key="evk_x") as authed:
        assert authed.is_authenticated is True
    with eventium.Eventium(base_url="https://api.eventium.test") as anon:
        assert anon.is_authenticated is False


def test_client_exposes_the_contract_it_was_built_against():
    assert eventium.contract_version() == "2026-08-11"
    snapshot = eventium.contract_snapshot()
    assert snapshot["openapi"].startswith("3.")
    assert len(snapshot["paths"]) == 37


def test_async_client_closes_cleanly():
    import asyncio

    async def run():
        async with eventium.AsyncEventium(api_key="evk_x") as client:
            assert client.is_authenticated

    asyncio.run(run())


def test_sync_client_is_usable_as_a_context_manager():
    with eventium.Eventium(api_key="evk_x") as client:
        assert client.base_url == "https://api.eventium.ai"

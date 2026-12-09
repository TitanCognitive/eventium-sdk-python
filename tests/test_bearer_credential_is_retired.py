"""`bearer_token` is refused at construction, because the gateway refuses it.

MEASURED IN PRODUCTION, invalid credentials only -- so no key material was
needed, and each arm identifies which branch answered:

    no credential   401  "Missing bearer token or API key"
    X-Api-Key only  401  "Invalid API key"                   <- key branch runs
    Bearer only     401  "Bearer compatibility has expired.
                          Exchange it through /api/auth/session."

`app.py` refuses the header unless `canonical.config.compatibility_active()`,
which is `bearer_compatibility_enabled AND sunset > now` -- date-based, and
past. So the credential 401s whatever its value.

The published contract agrees, which is how this surfaced: refreshing an
8-day-stale pin moved `securitySchemes` from `["ApiKeyAuth", "BearerAuth"]` to
`["ApiKeyAuth"]` and BearerAuth-declaring operations from 1 to 0.

WHY AT CONSTRUCTION. The failure is a configuration mistake, and the stale
environment variable is the realistic case -- `R1X-080` named exactly that:
"an SDK default, a proxy, a stale environment variable". Left alone it is an
opaque 401 on every call with nothing pointing at the cause.
"""

from __future__ import annotations

import pytest

import eventium
from eventium._base import ENV_BEARER_TOKEN, resolve_options


def test_a_bearer_token_is_refused_with_the_gateways_own_remedy():
    with pytest.raises(eventium.EventiumConfigError) as caught:
        resolve_options(bearer_token="anything", environ={})
    message = str(caught.value)
    assert "Bearer compatibility has expired" in message, (
        "quote the gateway's actual message: a developer searching for the "
        "401 they received should land on this error"
    )
    assert "/api/auth/session" in message, "name the remedy, not just the refusal"
    assert "api_key=" in message, "name the alternative that works"
    assert ENV_BEARER_TOKEN in message, (
        "the stale-environment-variable case is the realistic one, so the "
        "error has to say which variable to unset"
    )


def test_the_ENVIRONMENT_path_is_refused_too_not_just_the_argument():
    """The case R1X-080 called out by name.

    A stale `EVENTIUM_BEARER_TOKEN` is how this reaches someone who never
    typed `bearer_token=` anywhere.
    """
    with pytest.raises(eventium.EventiumConfigError):
        resolve_options(environ={ENV_BEARER_TOKEN: "stale-from-the-environment"})


def test_an_api_key_ALONE_still_resolves():
    """The control. Without it, a resolver that refused everything would pass."""
    options = resolve_options(api_key="k-123", environ={})
    assert options.api_key == "k-123"
    assert options.bearer_token is None


def test_BOTH_credentials_still_refuse_with_the_ORIGINAL_reason():
    """The pre-existing guard must keep its own message, not be absorbed.

    Two credentials is a different mistake from one dead credential, and the
    'which one authorised the call' reasoning is still the right explanation
    for it. Ordering matters: this check runs first.
    """
    with pytest.raises(eventium.EventiumConfigError) as caught:
        resolve_options(api_key="k", bearer_token="b", environ={})
    assert "not both" in str(caught.value)
    assert "Bearer compatibility" not in str(caught.value), (
        "the two-credential error must not be replaced by the retirement "
        "message -- they are different mistakes with different fixes"
    )


def test_the_client_refuses_a_bearer_token_at_construction():
    """End-to-end through the public constructor, not just the resolver."""
    with pytest.raises(eventium.EventiumConfigError):
        eventium.Eventium(bearer_token="anything", base_url="https://api.eventium.test")


def test_no_request_path_can_still_emit_an_Authorization_header():
    """The property behind the guard, asserted on the header builder.

    The guard stops construction, but the header assembly is what would
    actually put a dead credential on the wire. Asserting both means removing
    one does not silently re-enable the other.
    """
    from eventium._base import build_headers

    options = resolve_options(api_key="k-123", environ={})
    headers = build_headers(options)
    assert headers["X-Api-Key"] == "k-123"
    assert "Authorization" not in headers


def test_a_credential_in_default_headers_is_still_refused():
    """Unchanged behaviour, pinned because this is the obvious workaround.

    Someone told "bearer_token is refused" may reach for
    `default_headers={"Authorization": ...}`. That was already refused, and it
    must stay refused -- otherwise the retirement is advisory.
    """
    with pytest.raises(eventium.EventiumConfigError):
        resolve_options(
            api_key="k",
            default_headers={"Authorization": "Bearer sneaky"},
            environ={},
        )

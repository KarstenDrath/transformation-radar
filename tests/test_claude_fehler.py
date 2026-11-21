"""Ein leeres Guthaben muss als solches erkannt werden, nicht als „HTTP 400"."""

from __future__ import annotations

import anthropic
import httpx

from scanner.claude import _typisiere_anthropic_fehler  # pyright: ignore[reportPrivateUsage]


def _fehler_400(nachricht: str) -> anthropic.BadRequestError:
    antwort = httpx.Response(
        400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    return anthropic.BadRequestError(
        nachricht,
        response=antwort,
        body={"type": "error", "error": {"type": "invalid_request_error", "message": nachricht}},
    )


def test_leeres_guthaben_ist_billing_fatal() -> None:
    fehler = _typisiere_anthropic_fehler(
        _fehler_400(
            "Your credit balance is too low to access the Anthropic API. "
            "Please go to Plans & Billing to upgrade or purchase credits."
        ),
        None,
    )
    assert fehler is not None
    assert fehler.fehlerklasse == "billing_fatal"
    assert "Guthaben" in str(fehler)


def test_andere_400_bleibt_request_permanent() -> None:
    fehler = _typisiere_anthropic_fehler(_fehler_400("max_tokens: field required"), None)
    assert fehler is not None
    assert fehler.fehlerklasse == "request_permanent"

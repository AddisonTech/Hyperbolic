"""The settings of lane 4's paid runs, in one place (PREREG.md, "Lane 4, design", Model and Spending).

lane4_caller.py has its own copy of the model settings, the input limit and the kinds of failure, since it imports
nothing of the harness. A test checks that they are equal.
"""

from __future__ import annotations

from fractions import Fraction

MODEL_SETTINGS = {"model": "claude-opus-5-6", "inference": {"max_tokens": 2800, "effort": "medium"}}
PRICE_IN, PRICE_OUT = 4, 20  # dollars per million tokens
INPUT_LIMIT = 13_000  # bytes: the prompt text plus the input block, in UTF-8
MAXIMUM = Fraction(INPUT_LIMIT * PRICE_IN + MODEL_SETTINGS["inference"]["max_tokens"] * PRICE_OUT, 1_000_000)
PROMPT_LIMIT = 2_500  # bytes: one full prompt text, in UTF-8. The rest of INPUT_LIMIT is the input block's
FAILURES = (  # every word a caller may give for the kind of failure: the provider's eleven, then the caller's own
    "invalid_request_error", "authentication_error", "billing_error", "permission_error", "not_found_error",
    "conflict_error", "request_too_large", "rate_limit_error", "api_error", "timeout_error", "overloaded_error",
    "no_response_timeout", "connection_failed", "tls_failed", "unreadable_response", "other")
OUTPUT_LIMIT_REACHED = "max_tokens"  # the provider's stop reason for an answer that was cut off there

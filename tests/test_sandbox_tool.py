"""folio_math in local mode, plus one remote smoke test that runs only with SANDBOX_MODE=remote."""

import asyncio
import os
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from agents import RunContextWrapper

from concierge import property_systems
from concierge.sandbox_tool import folio_math
from concierge.session import GuestSession

# Read before any test monkeypatches the environment; config has already loaded .env.
REMOTE_ENABLED = os.environ.get("SANDBOX_MODE") == "remote"

BILL_SPLIT = "bill = 186.40\ntip = bill * 0.20\nprint(round((bill + tip) / 3, 2))"


def ctx() -> RunContextWrapper[GuestSession]:
    guest = GuestSession(
        property_id="harbor_point",
        room="214",
        guest_name="Jordan Lee",
        local_time=datetime(2026, 12, 4, 19, 0, tzinfo=ZoneInfo("America/Los_Angeles")),
        version="v2",
    )
    return RunContextWrapper(context=guest)


def run(python_code: str, question: str = "test") -> dict[str, Any]:
    return asyncio.run(folio_math.__wrapped__(ctx(), question, python_code))


@pytest.fixture
def local_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SANDBOX_MODE", "local")


@pytest.mark.usefixtures("local_mode")
def test_bill_split_three_ways_with_tip() -> None:
    result = run(BILL_SPLIT, "split $186.40 three ways with a 20% tip")
    assert result["stdout"].strip() == "74.56"
    assert result["returncode"] == 0
    assert result["mode"] == "local"
    assert result["duration_s"] >= 0


@pytest.mark.usefixtures("local_mode")
def test_three_night_king_stay_total() -> None:
    # Same numbers the model gets from property_fact("billing").
    billing = property_systems.property_fact("billing", events=[])["fact"]
    rate, fee, tax = billing["room_rates"]["king"], billing["resort_fee_per_night"], billing["tax_rate"]
    fee_taxed = 1 if billing["tax_applies_to_resort_fee"] else 0
    nights = 3
    expected = round((rate * nights + fee * nights * fee_taxed) * (1 + tax) + fee * nights * (1 - fee_taxed), 2)
    # The allow-list has no conditionals, so the flag goes in as a 0/1 multiplier.
    code = (
        f"rate = {rate}\nfee = {fee}\ntax = {tax}\nfee_taxed = {fee_taxed}\nnights = {nights}\n"
        "print(round((rate * nights + fee * nights * fee_taxed) * (1 + tax) + fee * nights * (1 - fee_taxed), 2))"
    )
    assert run(code)["stdout"].strip() == str(expected)


@pytest.mark.usefixtures("local_mode")
@pytest.mark.parametrize(
    "python_code",
    [
        "__import__('os')",
        "open('x')",
        "(1).__class__",
        "[x for x in range(9)]",
        "lambda: 1",
        "9**9**9",
    ],
    ids=["import", "open", "attribute", "comprehension", "lambda", "huge-power"],
)
def test_unsafe_code_rejected(python_code: str) -> None:
    result = run(python_code)
    assert result["status"] == "rejected"
    assert result["reason"]


@pytest.mark.usefixtures("local_mode")
def test_code_over_the_length_limit_is_rejected() -> None:
    # Valid arithmetic, so only the length limit can reject it.
    result = run("print(" + "1+" * 300 + "1)")
    assert result["status"] == "rejected" and "longer than" in result["reason"]


@pytest.mark.usefixtures("local_mode")
def test_division_by_zero_is_an_error_not_a_rejection() -> None:
    assert run("print(1 / 0)") == {"status": "error", "reason": "division by zero"}


@pytest.mark.skipif(not REMOTE_ENABLED, reason="needs SANDBOX_MODE=remote and CoreWeave Sandbox access")
def test_remote_sandbox_runs_code() -> None:
    result = run(BILL_SPLIT)
    assert result["mode"] == "remote"
    assert result["returncode"] == 0
    assert result["stdout"].strip() == "74.56"


@pytest.mark.usefixtures("local_mode")
def test_folio_math_records_an_action_event() -> None:
    context = ctx()
    asyncio.run(folio_math.__wrapped__(context, "split", BILL_SPLIT))
    event = context.context.events[-1]
    assert event["action"] == "folio_math"
    assert event["result"]["stdout"].strip() == "74.56"

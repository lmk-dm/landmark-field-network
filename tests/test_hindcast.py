"""Hindcast validation against public-case reported production."""

from __future__ import annotations

from pathlib import Path

import pytest

from landmark_field_network.examples import build_toy_field
from landmark_field_network.hindcast import (
    load_reported_production_csv,
    load_rrc_production_csv,
    validate_fixed_plan,
)
from landmark_field_network.models import Plan, StartDecision

CASE = Path(__file__).resolve().parents[1] / "cases" / "public_two_pad" / "reported_production.csv"
RRC_CASE = (
    Path(__file__).resolve().parents[1]
    / "cases"
    / "public_two_pad"
    / "reported_production_rrc.csv"
)


def _both_expand_plan() -> Plan:
    return Plan(
        starts=(
            StartDecision("pad_a", 0),
            StartDecision("pad_b", 0),
            StartDecision("comp_expand", 0),
        )
    )


def test_hindcast_public_case_passes() -> None:
    model = build_toy_field()
    reported = load_reported_production_csv(CASE)
    report = validate_fixed_plan(model, _both_expand_plan(), reported, tol=0.01)
    assert report.passed, report.to_dict()


def test_hindcast_rrc_shaped_aggregates_and_passes() -> None:
    model = build_toy_field()
    reported = load_rrc_production_csv(RRC_CASE)
    assert len(reported) == 6
    assert reported[0].oil_bbl == pytest.approx(100.0)
    assert reported[0].gas_mcf == pytest.approx(200.0)
    report = validate_fixed_plan(model, _both_expand_plan(), reported, tol=0.01)
    assert report.passed, report.to_dict()


def test_rrc_rejects_missing_country_state(tmp_path: Path) -> None:
    bad = tmp_path / "bare_state.csv"
    bad.write_text(
        "state,cycle_year,cycle_month,oil_bbl,gas_mcf,water_bbl\n"
        "TX,2026,1,1,1,1\n"
    )
    with pytest.raises(ValueError, match="country and state"):
        load_rrc_production_csv(bad)

"""Open ARIES-job deck emit + reconcile deck_out path."""

from __future__ import annotations

from pathlib import Path

from landmark_field_network.aries_deck import handoff_to_aries_deck_text, write_aries_deck
from landmark_field_network.examples import build_toy_field
from landmark_field_network.export import economics_project_list
from landmark_field_network.models import Plan, StartDecision
from landmark_field_network.network import solve_network
from landmark_field_network.reconcile import reconcile_plan


def _toy_handoff():
    model = build_toy_field()
    plan = Plan(
        starts=(
            StartDecision("pad_a", 0),
            StartDecision("pad_b", 0),
            StartDecision("comp_expand", 0),
        )
    )
    network = solve_network(model, plan)
    return model, plan, network, economics_project_list(model, plan, network, case_id="deck")


def test_aries_deck_contains_projects_and_facilities() -> None:
    _, _, _, handoff = _toy_handoff()
    text = handoff_to_aries_deck_text(handoff)
    assert "FORMAT landmark.aries_job_deck.v1" in text
    assert "BEGIN PROJECT pad_a" in text
    assert "BEGIN FACILITY comp_expand" in text
    assert "OIL_BBL" in text


def test_write_aries_deck_and_reconcile_deck_out(tmp_path: Path) -> None:
    model, plan, network, handoff = _toy_handoff()
    path = tmp_path / "plan.aries_job.txt"
    artifact = write_aries_deck(handoff, path)
    assert artifact.path.is_file()
    assert artifact.n_development == 2
    assert artifact.n_facility == 1

    report = reconcile_plan(
        model, plan, network, case_id="deck_reconcile", deck_out=tmp_path / "recon.deck"
    )
    assert report.deck is not None
    assert report.deck.path.is_file()
    facility_rows = [p for p in report.projects if p.kind == "facility"]
    assert len(facility_rows) == 1
    assert facility_rows[0].npv_fiscal < 0.0
    assert "ARIES-job deck" in report.notes

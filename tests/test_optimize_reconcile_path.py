"""Consumer path: optimize → same-plan fiscal reconcile (capital coefficients)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from landmark_field_network.examples import build_toy_field
from landmark_field_network.export import economics_project_list
from landmark_field_network.master import optimize_portfolio
from landmark_field_network.reconcile import EconomicsUnavailable, post_volume_runs, reconcile_plan


def _econ_reachable() -> bool:
    try:
        post_volume_runs(
            {
                "volumes": [{"oil_bbl": 1000.0, "gas_mcf": 0.0}],
                "prices": {"oil_usd_per_bbl": 70.0, "gas_usd_per_mcf": 0.0},
                "params": {
                    "price_oil_bbl": 70.0,
                    "differential_bbl": 0.0,
                    "gas_ngl_uplift_boe": 0.0,
                    "fixed_loe_mo": 0.0,
                    "variable_loe_boe": 0.0,
                    "severance_tax": 0.0,
                    "ad_valorem_tax": 0.0,
                    "capex": 0.0,
                    "discount_rate": 0.1,
                    "economic_limit_boed": 0.0,
                    "n_months_max": 1,
                },
                "interest": {"wi": 1.0, "royalty": 0.0, "total_orri": 0.0},
                "case_start": "2026-01-01",
            },
            timeout=2.0,
        )
        return True
    except EconomicsUnavailable:
        return False


pytest.importorskip("sqlalchemy")


@pytest.fixture(scope="module")
def require_economics() -> None:
    if not _econ_reachable():
        pytest.skip(
            "ECONOMICS_URL not serving /api/v1/dcf/volume-runs; "
            "start landmark-forecast engines/economics (`econ serve`)"
        )


def test_optimize_plan_reconciles_through_landmark_economics(
    require_economics: None,
) -> None:
    model = build_toy_field()
    opt = optimize_portfolio(model, method="integrated")
    assert opt.plan.starts, "optimizer must select at least one start"
    report = reconcile_plan(model, opt.plan, opt.network, case_id="toy_optimize_reconcile")
    assert report.engine == "landmark_economics"
    assert report.portfolio_npv_fiscal != 0.0
    assert any(p.npv_fiscal != 0.0 for p in report.projects)
    assert "volume-runs" in report.notes


def test_optimize_export_and_reconcile_out_share_one_plan(
    tmp_path: Path, require_economics: None
) -> None:
    model = build_toy_field()
    opt = optimize_portfolio(model, method="integrated")
    handoff = economics_project_list(model, opt.plan, opt.network, case_id="toy_shared")
    handoff_path = tmp_path / "handoff.json"
    handoff.write_json(handoff_path)
    deck_path = tmp_path / "toy_shared.aries_job.txt"
    report = reconcile_plan(
        model,
        opt.plan,
        opt.network,
        case_id="toy_shared",
        deck_out=deck_path,
    )
    reconcile_path = tmp_path / "reconcile.json"
    reconcile_path.write_text(json.dumps(report.to_dict(), indent=2))

    handoff_payload = json.loads(handoff_path.read_text())
    handoff_ids = {
        p.get("project_id") or p.get("id") for p in handoff_payload.get("projects", [])
    }
    handoff_ids |= {
        p.get("project_id") or p.get("id")
        for p in handoff_payload.get("facility_starts", [])
    }
    reconcile_ids = {p["project_id"] for p in report.to_dict()["projects"]}
    plan_ids = {s.project_id for s in opt.plan.starts}
    assert reconcile_ids <= plan_ids
    assert handoff_ids & plan_ids
    assert report.engine == "landmark_economics"
    assert reconcile_path.is_file()
    assert report.deck is not None
    assert deck_path.is_file()
    assert "FORMAT landmark.aries_job_deck.v1" in deck_path.read_text()
    assert "deck" in report.to_dict()

"""Fiscal reconcile through landmark-economics volume-runs (HTTP)."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from landmark_field_network.examples import build_toy_field
from landmark_field_network.models import Plan, StartDecision
from landmark_field_network.network import solve_network
from landmark_field_network.reconcile import (
    EconomicsUnavailable,
    VOLUME_RUNS_PATH,
    economics_url,
    post_volume_runs,
    reconcile_plan,
)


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


@pytest.fixture(scope="module")
def require_economics() -> None:
    if not _econ_reachable():
        pytest.skip(
            f"ECONOMICS_URL={economics_url()} not serving {VOLUME_RUNS_PATH}; "
            "start landmark-forecast engines/economics (`econ serve`)"
        )


def test_reconcile_returns_fiscal_npv(require_economics: None) -> None:
    model = build_toy_field()
    plan = Plan(
        starts=(
            StartDecision("pad_a", 0),
            StartDecision("pad_b", 0),
            StartDecision("comp_expand", 0),
        )
    )
    network = solve_network(model, plan)
    report = reconcile_plan(model, plan, network, case_id="toy_reconcile")
    assert report.engine == "landmark_economics"
    assert len([p for p in report.projects if p.kind == "development"]) == 2
    assert len([p for p in report.projects if p.kind == "facility"]) == 1
    assert report.portfolio_npv_fiscal != 0.0
    assert "volume-runs" in report.notes
    for p in report.projects:
        if p.kind == "development":
            assert "volume-runs" in p.engine


def test_reconcile_fail_closed_when_peer_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECONOMICS_URL", "http://127.0.0.1:1")
    model = build_toy_field()
    plan = Plan(starts=(StartDecision("pad_a", 0),))
    network = solve_network(model, plan)
    with pytest.raises(EconomicsUnavailable, match="unavailable|ECONOMICS_URL|volume-runs"):
        reconcile_plan(model, plan, network, case_id="peer_down")


def test_reconcile_posts_volume_runs_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    posted: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            posted.append({"path": self.path, "body": body})
            payload = json.dumps({"kpi": {"npv": 12345.0, "irr": None, "eur_mboe": 1.0}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("ECONOMICS_URL", f"http://127.0.0.1:{server.server_port}")
        model = build_toy_field()
        plan = Plan(
            starts=(
                StartDecision("pad_a", 0),
                StartDecision("pad_b", 0),
            )
        )
        network = solve_network(model, plan)
        report = reconcile_plan(model, plan, network, case_id="mock_http")
        assert report.portfolio_npv_fiscal != 0.0
        assert all(p["path"] == VOLUME_RUNS_PATH for p in posted)
        assert len(posted) >= 1
        body = posted[0]["body"]
        assert "volumes" in body and body["volumes"][0].keys() >= {"oil_bbl", "gas_mcf"}
        assert body["params"]["severance_tax"] == pytest.approx(0.046)
        assert "run_dcf_from_forecast" not in report.notes
    finally:
        server.shutdown()

"""Fiscal reconcile of a Field Network plan through landmark-economics HTTP.

Field Network's linear netbacks stay provisional. This module maps an
``EconomicsHandoff`` onto ``POST {ECONOMICS_URL}/api/v1/dcf/volume-runs``
(Rust ``landmark-economics-core``) and returns project- and portfolio-level
fiscal NPV. No in-process Python DCF; peer unavailable → raise.

An optional open ARIES-job deck (``aries_deck.write_aries_deck``) is the
binary-adjacent handoff for external ARIES adapters — proprietary ecoline
layouts stay out.
"""

from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from landmark_field_network.aries_deck import AriesDeckArtifact, write_aries_deck
from landmark_field_network.export import EconomicsHandoff, ExportedProject, economics_project_list
from landmark_field_network.models import FieldModel, Plan
from landmark_field_network.network import NetworkResult

DEFAULT_ECONOMICS_URL = "http://127.0.0.1:8091"
VOLUME_RUNS_PATH = "/api/v1/dcf/volume-runs"
ENGINE_LABEL = "landmark-economics:POST /api/v1/dcf/volume-runs"
SEVERANCE_TAX = 0.046


class EconomicsUnavailable(RuntimeError):
    """landmark-economics peer missing, errored, or returned unusable KPI."""


@dataclass(frozen=True)
class ProjectFiscalResult:
    project_id: str
    npv_fiscal: float
    npv_linear_share: float
    capital: float
    engine: str
    kind: str = "development"


@dataclass(frozen=True)
class FiscalReconcileReport:
    case_id: str
    portfolio_npv_linear: float
    portfolio_npv_fiscal: float
    delta: float
    """fiscal − linear (positive means fiscal is higher)."""
    projects: tuple[ProjectFiscalResult, ...]
    engine: str
    notes: str
    deck: AriesDeckArtifact | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "case_id": self.case_id,
            "portfolio_npv_linear": self.portfolio_npv_linear,
            "portfolio_npv_fiscal": self.portfolio_npv_fiscal,
            "delta": self.delta,
            "engine": self.engine,
            "notes": self.notes,
            "projects": [
                {
                    "project_id": p.project_id,
                    "npv_fiscal": p.npv_fiscal,
                    "npv_linear_share": p.npv_linear_share,
                    "capital": p.capital,
                    "engine": p.engine,
                    "kind": p.kind,
                }
                for p in self.projects
            ],
        }
        if self.deck is not None:
            payload["deck"] = self.deck.to_dict()
        return payload


def economics_url() -> str:
    return os.environ.get("ECONOMICS_URL", DEFAULT_ECONOMICS_URL).rstrip("/")


def post_volume_runs(body: dict[str, Any], *, timeout: float = 60.0) -> dict[str, Any]:
    """POST one volume-DCF request. Fail closed — no Python DCF fallback."""
    url = f"{economics_url()}{VOLUME_RUNS_PATH}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise EconomicsUnavailable(f"{url} → HTTP {exc.code}: {detail}") from exc
    except Exception as exc:  # noqa: BLE001
        raise EconomicsUnavailable(f"{url} unavailable: {exc}") from exc
    kpi = payload.get("kpi") if isinstance(payload, dict) else None
    if not isinstance(kpi, dict) or not isinstance(kpi.get("npv"), (int, float)):
        raise EconomicsUnavailable(f"{url} returned no kpi.npv")
    if not math.isfinite(float(kpi["npv"])):
        raise EconomicsUnavailable(f"{url} returned non-finite kpi.npv")
    return payload


def _annualize_discount(per_period: float) -> float:
    """Convert per-period discount to an annual rate assuming monthly periods."""
    if per_period <= -1.0:
        raise ValueError("discount_rate_per_period must be > -1")
    return (1.0 + per_period) ** 12 - 1.0


def _water_fixed_loe_mo(project: ExportedProject) -> float:
    """Map water disposal into volume-runs ``fixed_loe_mo``.

    Rust volume-runs has no water stream. Python ``run_dcf_from_forecast`` applied
    ``wi * water_opex_bbl * water[m]`` each month. Mean monthly disposal cost
    preserves the horizon total under flat LOE (PV timing may differ slightly).
    """
    n = max(len(project.water_bbl), 1)
    total = sum(float(w) * float(project.water_disposal_price) for w in project.water_bbl)
    return total / float(n)


def _volume_runs_body(
    project: ExportedProject,
    *,
    wi: float,
    royalty: float,
    case_start: date,
) -> dict[str, Any]:
    n = max(len(project.oil_bbl), len(project.gas_mcf), 1)
    oil = list(project.oil_bbl) + [0.0] * max(0, n - len(project.oil_bbl))
    gas = list(project.gas_mcf) + [0.0] * max(0, n - len(project.gas_mcf))
    capital = float(sum(project.capital))
    return {
        "volumes": [
            {"oil_bbl": float(o), "gas_mcf": float(g)}
            for o, g in zip(oil[:n], gas[:n], strict=True)
        ],
        "prices": {
            "oil_usd_per_bbl": float(project.oil_price),
            "gas_usd_per_mcf": float(project.gas_price),
        },
        "params": {
            "price_oil_bbl": float(project.oil_price),
            "differential_bbl": 0.0,
            "gas_ngl_uplift_boe": 0.0,
            "fixed_loe_mo": _water_fixed_loe_mo(project),
            "variable_loe_boe": 0.0,
            "severance_tax": SEVERANCE_TAX,
            "ad_valorem_tax": 0.0,
            "capex": capital,
            "discount_rate": _annualize_discount(project.discount_rate_per_period),
            "economic_limit_boed": 0.0,
            "n_months_max": n,
        },
        "interest": {"wi": float(wi), "royalty": float(royalty), "total_orri": 0.0},
        "case_start": case_start.isoformat(),
    }


def _project_fiscal_npv(
    project: ExportedProject,
    *,
    wi: float,
    royalty: float,
    case_start: date,
) -> float:
    payload = post_volume_runs(
        _volume_runs_body(project, wi=wi, royalty=royalty, case_start=case_start)
    )
    return float(payload["kpi"]["npv"])


def _facility_capital_pv(
    handoff: EconomicsHandoff,
    *,
    discount_rate_per_period: float,
) -> tuple[float, list[ProjectFiscalResult]]:
    """Discount facility capital to t=0 and emit fiscal rows (negative NPV)."""
    rows: list[ProjectFiscalResult] = []
    total_pv = 0.0
    r = discount_rate_per_period
    for fac in handoff.facility_starts:
        capital = [float(c) for c in (fac.get("capital") or [])]
        start = int(fac.get("start_period") or 0)
        lead = int(fac.get("lead_time") or 0)
        pv = 0.0
        for i, cap in enumerate(capital):
            t = start + lead + i
            pv += cap / ((1.0 + r) ** t)
        total_pv += pv
        rows.append(
            ProjectFiscalResult(
                project_id=str(fac["project_id"]),
                npv_fiscal=-pv,
                npv_linear_share=0.0,
                capital=float(sum(capital)),
                engine="landmark_field_network.facility_capital_pv",
                kind="facility",
            )
        )
    return total_pv, rows


def reconcile_handoff(
    handoff: EconomicsHandoff,
    *,
    wi: float = 1.0,
    royalty: float = 0.0,
    case_start: date | None = None,
    deck_out: str | Path | None = None,
) -> FiscalReconcileReport:
    """Run landmark-economics volume-runs DCF on each exported development project.

    Facility capital is discounted into the fiscal portfolio total. When
    ``deck_out`` is set, also write the open ARIES-job deck for external engines.
    Raises ``EconomicsUnavailable`` when ``ECONOMICS_URL`` cannot serve a run.
    """
    start = case_start or date(2026, 1, 1)
    rows: list[ProjectFiscalResult] = []
    totals = []
    for p in handoff.projects:
        boe = sum(p.oil_bbl) + sum(p.gas_mcf) / 6.0
        totals.append(max(boe, 0.0))
    boe_sum = sum(totals) or 1.0

    fiscal_sum = 0.0
    discount = (
        handoff.projects[0].discount_rate_per_period if handoff.projects else 0.0
    )
    for p, boe in zip(handoff.projects, totals, strict=True):
        npv = _project_fiscal_npv(p, wi=wi, royalty=royalty, case_start=start)
        fiscal_sum += npv
        discount = p.discount_rate_per_period
        rows.append(
            ProjectFiscalResult(
                project_id=p.project_id,
                npv_fiscal=npv,
                npv_linear_share=handoff.portfolio_npv_linear * (boe / boe_sum),
                capital=float(sum(p.capital)),
                engine=ENGINE_LABEL,
                kind="development",
            )
        )

    facility_pv, facility_rows = _facility_capital_pv(
        handoff, discount_rate_per_period=discount
    )
    fiscal_sum -= facility_pv
    rows.extend(facility_rows)

    deck: AriesDeckArtifact | None = None
    if deck_out is not None:
        deck = write_aries_deck(
            handoff, deck_out, case_start=start, wi=wi, royalty=royalty
        )

    notes = (
        "Development projects reconciled via landmark-economics POST "
        f"{VOLUME_RUNS_PATH} (Rust landmark-economics-core); "
        "facility capital discounted into fiscal portfolio NPV. "
        "Water disposal mapped to fixed_loe_mo (mean monthly). "
        "Open ARIES-job deck is the external-engine handoff "
        "(proprietary ARIES ecolines stay out of this estate)."
    )
    if deck is not None:
        notes += f" Deck written to {deck.path}."

    return FiscalReconcileReport(
        case_id=handoff.case_id,
        portfolio_npv_linear=handoff.portfolio_npv_linear,
        portfolio_npv_fiscal=fiscal_sum,
        delta=fiscal_sum - handoff.portfolio_npv_linear,
        projects=tuple(rows),
        engine="landmark_economics",
        notes=notes,
        deck=deck,
    )


def reconcile_plan(
    model: FieldModel,
    plan: Plan,
    network: NetworkResult,
    *,
    case_id: str = "field-network_plan",
    wi: float = 1.0,
    royalty: float = 0.0,
    case_start: date | None = None,
    deck_out: str | Path | None = None,
) -> FiscalReconcileReport:
    handoff = economics_project_list(model, plan, network, case_id=case_id)
    return reconcile_handoff(
        handoff,
        wi=wi,
        royalty=royalty,
        case_start=case_start,
        deck_out=deck_out,
    )

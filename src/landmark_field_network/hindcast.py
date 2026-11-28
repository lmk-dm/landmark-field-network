"""Hindcast / public-data validation.

Version 1 validates a *fixed* development plan against reported period
production. Two CSV contracts are supported:

* simple: ``period,oil_bbl,gas_mcf,water_bbl``
* RRC-shaped: lease/API + cycle year/month columns aggregated to periods

This module does not scrape the Railroad Commission. Texas RRC site policy
restricts commercial reuse; ship only synthetic RRC-shaped fixtures or operator-
supplied extracts under your own rights clearance.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from landmark_field_network.models import Commodity, FieldModel, Plan
from landmark_field_network.network import solve_network


@dataclass(frozen=True)
class HindcastRow:
    period: int
    oil_bbl: float
    gas_mcf: float
    water_bbl: float


@dataclass(frozen=True)
class HindcastReport:
    n_periods: int
    oil_mape: float
    gas_mape: float
    water_mape: float
    oil_within_tol: bool
    gas_within_tol: bool
    water_within_tol: bool
    tol: float
    notes: str

    @property
    def passed(self) -> bool:
        return self.oil_within_tol and self.gas_within_tol and self.water_within_tol

    def to_dict(self) -> dict:
        return {
            "n_periods": self.n_periods,
            "oil_mape": self.oil_mape,
            "gas_mape": self.gas_mape,
            "water_mape": self.water_mape,
            "oil_within_tol": self.oil_within_tol,
            "gas_within_tol": self.gas_within_tol,
            "water_within_tol": self.water_within_tol,
            "tol": self.tol,
            "passed": self.passed,
            "notes": self.notes,
        }


def load_reported_production_csv(path: str | Path) -> tuple[HindcastRow, ...]:
    """Load CSV with columns: period,oil_bbl,gas_mcf,water_bbl."""
    rows: list[HindcastRow] = []
    with Path(path).open(newline="") as f:
        reader = csv.DictReader(f)
        for raw in reader:
            rows.append(
                HindcastRow(
                    period=int(raw["period"]),
                    oil_bbl=float(raw["oil_bbl"]),
                    gas_mcf=float(raw["gas_mcf"]),
                    water_bbl=float(raw["water_bbl"]),
                )
            )
    rows.sort(key=lambda r: r.period)
    return tuple(rows)


def _lower_map(fieldnames: Sequence[str] | None) -> dict[str, str]:
    return {name.lower(): name for name in (fieldnames or [])}


def _pick(raw: dict[str, str], lower: dict[str, str], *aliases: str) -> str | None:
    for alias in aliases:
        key = lower.get(alias.lower())
        if key is not None and raw.get(key) not in (None, ""):
            return raw[key]
    return None


def load_rrc_production_csv(
    path: str | Path,
    *,
    require_country: str = "US",
    require_state: str = "TX",
) -> tuple[HindcastRow, ...]:
    """Load an RRC-shaped monthly production CSV and aggregate to periods.

    Expected columns (case-insensitive; first match wins):

    * identity: ``api_number`` / ``api`` / ``lease_number`` / ``lease_name``
    * cycle: ``cycle_year``+``cycle_month`` or ``year``+``month`` or ``cycle``
    * volumes: ``oil_bbl``/``oil``, ``gas_mcf``/``gas``, ``water_bbl``/``water``
    * geography: ``country`` (ISO 3166-1) + ``state`` (admin1). Bare state codes
      are rejected — Texas RRC rows must be ``country=US`` and ``state=TX``.

    Rows are summed across leases for each calendar cycle; cycles are ordered
    chronologically and remapped to ``period`` 0..N-1.
    """
    path = Path(path)
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        lower = _lower_map(reader.fieldnames)
        if "country" not in lower or "state" not in lower:
            raise ValueError(
                "RRC-shaped CSV must include country and state columns "
                "(geo-identity: never filter on bare state)"
            )

        buckets: dict[tuple[int, int], list[float]] = {}
        for raw in reader:
            country = (_pick(raw, lower, "country") or "").strip().upper()
            state = (_pick(raw, lower, "state", "admin1") or "").strip().upper()
            if country != require_country.upper() or state != require_state.upper():
                continue

            year_s = _pick(raw, lower, "cycle_year", "year", "yr")
            month_s = _pick(raw, lower, "cycle_month", "month", "mo")
            cycle_s = _pick(raw, lower, "cycle", "prod_cycle")
            if year_s is not None and month_s is not None:
                year, month = int(year_s), int(month_s)
            elif cycle_s is not None:
                # YYYYMM or YYYY-MM
                token = cycle_s.replace("-", "")
                year, month = int(token[:4]), int(token[4:6])
            else:
                raise ValueError(
                    "RRC-shaped CSV needs cycle_year+cycle_month (or cycle YYYYMM)"
                )
            if month < 1 or month > 12:
                raise ValueError(f"invalid cycle month {month} in {path}")

            oil = float(_pick(raw, lower, "oil_bbl", "oil", "oil_prod") or 0.0)
            gas = float(_pick(raw, lower, "gas_mcf", "gas", "gas_prod") or 0.0)
            water = float(_pick(raw, lower, "water_bbl", "water", "water_prod") or 0.0)
            key = (year, month)
            if key not in buckets:
                buckets[key] = [0.0, 0.0, 0.0]
            buckets[key][0] += oil
            buckets[key][1] += gas
            buckets[key][2] += water

    if not buckets:
        raise ValueError(
            f"no rows with country={require_country} state={require_state} in {path}"
        )

    rows: list[HindcastRow] = []
    for period, key in enumerate(sorted(buckets)):
        oil, gas, water = buckets[key]
        rows.append(HindcastRow(period=period, oil_bbl=oil, gas_mcf=gas, water_bbl=water))
    return tuple(rows)


def _mape(actual: list[float], predicted: list[float]) -> float:
    errs = []
    for a, p in zip(actual, predicted, strict=True):
        denom = abs(a) if abs(a) > 1e-9 else 1.0
        errs.append(abs(a - p) / denom)
    return sum(errs) / len(errs) if errs else 0.0


def validate_fixed_plan(
    model: FieldModel,
    plan: Plan,
    reported: Sequence[HindcastRow],
    *,
    tol: float = 0.15,
) -> HindcastReport:
    """Compare network-subproblem totals to reported production.

    ``tol`` is maximum allowed MAPE (e.g. 0.15 = 15%).
    """
    result = solve_network(model, plan)
    n = min(model.n_periods, len(reported))
    oil_a = [reported[t].oil_bbl for t in range(n)]
    gas_a = [reported[t].gas_mcf for t in range(n)]
    water_a = [reported[t].water_bbl for t in range(n)]
    oil_p = [
        sum(result.produced[pad][Commodity.OIL][t] for pad in result.produced)
        for t in range(n)
    ]
    gas_p = [
        sum(result.produced[pad][Commodity.GAS][t] for pad in result.produced)
        for t in range(n)
    ]
    water_p = [
        sum(result.produced[pad][Commodity.WATER][t] for pad in result.produced)
        for t in range(n)
    ]
    oil_m = _mape(oil_a, oil_p)
    gas_m = _mape(gas_a, gas_p)
    water_m = _mape(water_a, water_p)
    return HindcastReport(
        n_periods=n,
        oil_mape=oil_m,
        gas_mape=gas_m,
        water_mape=water_m,
        oil_within_tol=oil_m <= tol,
        gas_within_tol=gas_m <= tol,
        water_within_tol=water_m <= tol,
        tol=tol,
        notes=(
            "Fixed-plan network validation against supplied reported production. "
            "RRC scrape is out of band; use load_rrc_production_csv on a rights-cleared "
            "or synthetic RRC-shaped extract (country+state required)."
        ),
    )

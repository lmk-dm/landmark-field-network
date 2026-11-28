"""Open ARIES-job handoff deck from an EconomicsHandoff.

Estate rule: proprietary ARIES ecoline / side-file layouts stay out of the tree.
This module emits a Landmark ASCII deck that carries the *jobs* ARIES would run
(monthly volumes, capital, prices, ownership) so an external ARIES adapter or
``landmark-economics`` can consume the same plan. Fiscal math remains on
``landmark-economics``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from landmark_field_network.export import EconomicsHandoff, ExportedProject


@dataclass(frozen=True)
class AriesDeckArtifact:
    case_id: str
    path: Path
    n_development: int
    n_facility: int
    format: str = "landmark.aries_job_deck.v1"

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "path": str(self.path),
            "n_development": self.n_development,
            "n_facility": self.n_facility,
            "format": self.format,
        }


def _fmt_series(values: list[float]) -> str:
    return ",".join(f"{v:.6g}" for v in values)


def _project_block(
    project: ExportedProject,
    *,
    case_start: date,
    wi: float,
    royalty: float,
) -> list[str]:
    lines = [
        f"BEGIN PROJECT {project.project_id}",
        f"KIND {project.kind}",
        f"START_PERIOD {project.start_period}",
        f"CASE_START {case_start.isoformat()}",
        f"WI {wi:.6g}",
        f"ROYALTY {royalty:.6g}",
        f"PRICE_OIL {project.oil_price:.6g}",
        f"PRICE_GAS {project.gas_price:.6g}",
        f"PRICE_WATER_DISPOSAL {project.water_disposal_price:.6g}",
        f"DISCOUNT_RATE_PER_PERIOD {project.discount_rate_per_period:.6g}",
        f"CAPITAL {_fmt_series(project.capital)}",
        f"OIL_BBL {_fmt_series(project.oil_bbl)}",
        f"GAS_MCF {_fmt_series(project.gas_mcf)}",
        f"WATER_BBL {_fmt_series(project.water_bbl)}",
        "END PROJECT",
        "",
    ]
    return lines


def handoff_to_aries_deck_text(
    handoff: EconomicsHandoff,
    *,
    case_start: date | None = None,
    wi: float = 1.0,
    royalty: float = 0.0,
) -> str:
    """Serialize an economics handoff to the open ARIES-job deck text."""
    start = case_start or date(2026, 1, 1)
    lines: list[str] = [
        "FORMAT landmark.aries_job_deck.v1",
        f"CASE_ID {handoff.case_id}",
        f"N_PERIODS {handoff.n_periods}",
        f"PORTFOLIO_NPV_LINEAR {handoff.portfolio_npv_linear:.6g}",
        f"CASE_START {start.isoformat()}",
        f"WI {wi:.6g}",
        f"ROYALTY {royalty:.6g}",
        "NOTES Linear Field Network NPV is provisional; fiscal owner is landmark-economics.",
        "",
    ]
    for project in handoff.projects:
        lines.extend(
            _project_block(project, case_start=start, wi=wi, royalty=royalty)
        )
    for fac in handoff.facility_starts:
        lines.append(f"BEGIN FACILITY {fac['project_id']}")
        lines.append(f"KIND {fac.get('kind', 'facility')}")
        lines.append(f"START_PERIOD {fac.get('start_period', 0)}")
        capital = fac.get("capital") or []
        lines.append(f"CAPITAL {_fmt_series([float(c) for c in capital])}")
        adds = fac.get("capacity_adds") or {}
        if adds:
            pairs = " ".join(f"{k}={float(v):.6g}" for k, v in sorted(adds.items()))
            lines.append(f"CAPACITY_ADDS {pairs}")
        lines.append(f"LEAD_TIME {fac.get('lead_time', 0)}")
        lines.append("END FACILITY")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_aries_deck(
    handoff: EconomicsHandoff,
    path: str | Path,
    *,
    case_start: date | None = None,
    wi: float = 1.0,
    royalty: float = 0.0,
) -> AriesDeckArtifact:
    """Write the open ARIES-job deck next to (or instead of) the JSON handoff."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = handoff_to_aries_deck_text(
        handoff, case_start=case_start, wi=wi, royalty=royalty
    )
    out.write_text(text)
    return AriesDeckArtifact(
        case_id=handoff.case_id,
        path=out.resolve(),
        n_development=len(handoff.projects),
        n_facility=len(handoff.facility_starts),
    )

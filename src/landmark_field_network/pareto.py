"""DOE PARETO water-network adapter.

PARETO remains the water-network reference. Field Network maps disposal / recycle
arcs into a PARETO-shaped request, writes operator table CSVs that paste into a
PARETO workbook, and when ``project-pareto`` plus a workbook are supplied, runs
``get_data → create_model → solve_model``. Without the package or workbook,
callers get an explicit error — no silent reimplementation.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from landmark_field_network.models import Commodity, FieldModel


@dataclass(frozen=True)
class ParetoWaterRequest:
    """Minimal Field Network → PARETO handoff (strategic water management shape)."""

    case_id: str
    disposal_nodes: tuple[str, ...]
    recycle_arcs: tuple[str, ...]
    disposal_capacity: Mapping[str, float]
    """node_id → period capacity (Field Network units)."""
    produced_water_forecast: Mapping[str, tuple[float, ...]]
    """pad_node → water by period."""
    notes: str = (
        "Install project-pareto and pass a PARETO workbook into solve_strategic_water(). "
        "Field Network does not reimplement PARETO mathematics."
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "disposal_nodes": list(self.disposal_nodes),
            "recycle_arcs": list(self.recycle_arcs),
            "disposal_capacity": dict(self.disposal_capacity),
            "produced_water_forecast": {
                k: list(v) for k, v in self.produced_water_forecast.items()
            },
            "notes": self.notes,
        }


def available() -> bool:
    try:
        import pareto  # noqa: F401

        return True
    except ImportError:
        return False


def resolve_doe_toy_workbook() -> Path | None:
    """Locate DOE ``strategic_toy_case_study.xlsx`` from an installed project-pareto."""
    if not available():
        return None
    try:
        from importlib import resources

        try:
            # Python 3.11+: Traversable API
            base = resources.files("pareto.case_studies")
            candidate = base.joinpath("strategic_toy_case_study.xlsx")
            with resources.as_file(candidate) as fpath:
                path = Path(fpath)
                return path if path.is_file() else None
        except (AttributeError, TypeError, FileNotFoundError, ModuleNotFoundError):
            with resources.path(  # type: ignore[attr-defined]
                "pareto.case_studies", "strategic_toy_case_study.xlsx"
            ) as fpath:
                path = Path(fpath)
                return path if path.is_file() else None
    except Exception:
        return None


def water_request_from_model(
    model: FieldModel,
    *,
    case_id: str = "field-network_water",
) -> ParetoWaterRequest:
    """Extract disposal capacity and pad water forecasts for PARETO."""
    from landmark_field_network.models import NodeKind, ProjectKind

    disposal_nodes = tuple(
        n.id for n in model.network.nodes if n.kind is NodeKind.DISPOSAL
    )
    disposal_capacity: dict[str, float] = {}
    for arc in model.network.arcs:
        if arc.commodity is Commodity.WATER and arc.target in disposal_nodes:
            disposal_capacity[arc.target] = (
                disposal_capacity.get(arc.target, 0.0) + arc.base_capacity
            )

    recycle_arcs = tuple(
        a.id
        for a in model.network.arcs
        if a.commodity is Commodity.WATER and a.target not in disposal_nodes
    )

    forecasts: dict[str, tuple[float, ...]] = {}
    for p in model.projects:
        if p.kind is ProjectKind.DEVELOPMENT and p.pad_node and p.type_curve:
            forecasts[p.pad_node] = p.type_curve.water

    return ParetoWaterRequest(
        case_id=case_id,
        disposal_nodes=disposal_nodes,
        recycle_arcs=recycle_arcs,
        disposal_capacity=disposal_capacity,
        produced_water_forecast=forecasts,
    )


def write_operator_water_tables(
    request: ParetoWaterRequest,
    out_dir: str | Path,
) -> dict[str, Path]:
    """Write Field Network → PARETO paste tables (CSV) for workbook assembly.

    These are not a full PARETO case study; they carry the pads, disposal sites,
    time index, and produced-water forecast that operators merge into the DOE
    Excel template before ``get_data``.
    """
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    pads_path = root / "ProductionPads.csv"
    with pads_path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pad_id", "case_id"])
        for pad in sorted(request.produced_water_forecast):
            writer.writerow([pad, request.case_id])
    paths["ProductionPads"] = pads_path

    disposal_path = root / "DisposalSites.csv"
    with disposal_path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["disposal_id", "capacity", "case_id"])
        for node in request.disposal_nodes:
            writer.writerow(
                [node, request.disposal_capacity.get(node, 0.0), request.case_id]
            )
    paths["DisposalSites"] = disposal_path

    n_periods = 0
    for series in request.produced_water_forecast.values():
        n_periods = max(n_periods, len(series))
    time_path = root / "TimePeriods.csv"
    with time_path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["period", "case_id"])
        for t in range(n_periods):
            writer.writerow([t, request.case_id])
    paths["TimePeriods"] = time_path

    forecast_path = root / "ProducedWaterForecast.csv"
    with forecast_path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pad_id", "period", "water_bbl", "case_id"])
        for pad, series in sorted(request.produced_water_forecast.items()):
            for t, vol in enumerate(series):
                writer.writerow([pad, t, vol, request.case_id])
    paths["ProducedWaterForecast"] = forecast_path

    recycle_path = root / "RecycleArcs.csv"
    with recycle_path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["arc_id", "case_id"])
        for arc in request.recycle_arcs:
            writer.writerow([arc, request.case_id])
    paths["RecycleArcs"] = recycle_path

    return paths


def solve_strategic_water(
    request: ParetoWaterRequest,
    *,
    workbook: str | Path | None = None,
    tables_out: str | Path | None = None,
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Invoke DOE PARETO strategic water management when installed.

    Requires ``project-pareto`` and a PARETO Excel workbook (operator tables or
    DOE case study). When ``tables_out`` is set, Field Network water tables are
    always written first so the workbook can be assembled offline.
    """
    table_paths: dict[str, Path] | None = None
    if tables_out is not None:
        table_paths = write_operator_water_tables(request, tables_out)

    if not available():
        raise ImportError(
            "project-pareto is not installed. "
            "pip install 'landmark-field-network[pareto]' after publishing the extra, "
            "or pip install project-pareto"
        )
    try:
        from pareto.strategic_water_management.strategic_produced_water_optimization import (  # type: ignore
            create_model,
            solve_model,
        )
        from pareto.utilities.get_data import get_data  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "project-pareto is installed but strategic_produced_water_optimization "
            "or get_data could not be imported; check the PARETO version"
        ) from exc

    if workbook is None:
        return {
            "status": "tables_ready" if table_paths else "workbook_required",
            "message": (
                "PARETO imports resolved. Pass workbook= to run "
                "get_data → create_model → solve_model "
                "(use workbook='doe_toy' for the bundled DOE case study smoke). "
                "Operator water tables are attached when tables_out was set."
            ),
            "request": request.to_dict(),
            "tables": {k: str(v) for k, v in table_paths.items()} if table_paths else {},
            "api": {
                "get_data": getattr(get_data, "__module__", ""),
                "create_model": getattr(create_model, "__module__", ""),
                "solve_model": getattr(solve_model, "__module__", ""),
            },
        }

    reference = False
    if str(workbook) == "doe_toy":
        resolved = resolve_doe_toy_workbook()
        if resolved is None:
            raise FileNotFoundError(
                "workbook='doe_toy' but strategic_toy_case_study.xlsx was not found "
                "in the installed project-pareto package"
            )
        path = resolved
        reference = True
    else:
        path = Path(workbook)
        if not path.is_file():
            raise FileNotFoundError(f"PARETO workbook not found: {path}")

    df_sets, df_parameters = get_data(str(path))
    try:
        from pareto.utilities.enums import (  # type: ignore
            Objectives,
            PipelineCapacity,
            PipelineCost,
            WaterQuality,
        )

        defaults: dict[str, Any] = {
            "objective": Objectives.cost,
            "pipeline_cost": PipelineCost.distance_based,
            "pipeline_capacity": PipelineCapacity.input,
            "node_capacity": True,
            "water_quality": WaterQuality.false,
        }
    except ImportError:
        defaults = {}

    model = create_model(df_sets, df_parameters, default=defaults)
    solve_opts = {
        "deactivate_slacks": True,
        "scale_model": False,
        "scaling_factor": 1000,
        "running_time": 60,
        "gap": 0,
    }
    if options:
        solve_opts.update(dict(options))

    solver_used = "pareto.solve_model"
    try:
        results = solve_model(model=model, options=solve_opts)
    except ModuleNotFoundError as exc:
        # project-pareto's get_solver imports idaes; Landmark keeps HiGHS as the seam.
        if "idaes" not in str(exc).lower():
            raise
        results = _solve_pareto_model_with_highs(model, solve_opts)
        solver_used = "highs_fallback"

    termination = None
    status = None
    try:
        termination = str(results.solver.termination_condition)
        status = str(results.solver.status)
    except Exception:
        termination = str(results)
        status = "unknown"

    return {
        "status": "solved_reference_workbook" if reference else "solved",
        "termination_condition": termination,
        "solver_status": status,
        "solver": solver_used,
        "workbook": str(path.resolve()),
        "reference_workbook": reference,
        "message": (
            "Solved DOE strategic_toy_case_study.xlsx to prove get_data→create_model→"
            "solve wiring. Field Network request tables are separate; merge them "
            "into an operator workbook for a production water solve."
            if reference
            else None
        ),
        "request": request.to_dict(),
        "tables": {k: str(v) for k, v in table_paths.items()} if table_paths else {},
    }


def _solve_pareto_model_with_highs(model: Any, options: Mapping[str, Any]) -> Any:
    """Solve a built PARETO Pyomo model with Landmark HiGHS (no idaes)."""
    from landmark_field_network.solvers import get_highs_solver

    if options.get("deactivate_slacks", True):
        for name in (
            "v_C_Slack",
            "v_S_FracDemand",
            "v_S_Production",
            "v_S_Flowback",
            "v_S_PipelineCapacity",
            "v_S_StorageCapacity",
            "v_S_DisposalCapacity",
            "v_S_TreatmentCapacity",
            "v_S_BeneficialReuseCapacity",
        ):
            var = getattr(model, name, None)
            if var is not None:
                try:
                    var.fix(0)
                except Exception:
                    pass

    running_time = float(options.get("running_time", 60))
    opt = get_highs_solver(time_limit_sec=running_time)
    gap = float(options.get("gap", 0))
    if hasattr(opt, "config"):
        try:
            opt.config.mip_gap = gap
        except Exception:
            pass
    return opt.solve(model, tee=False)

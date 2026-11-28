"""PARETO water adapter."""

from __future__ import annotations

from pathlib import Path

import pytest

from landmark_field_network.examples import build_toy_field
from landmark_field_network.pareto import (
    available,
    resolve_doe_toy_workbook,
    solve_strategic_water,
    water_request_from_model,
    write_operator_water_tables,
)


def test_water_request_extracts_disposal() -> None:
    model = build_toy_field()
    req = water_request_from_model(model, case_id="toy_water")
    assert "swd" in req.disposal_nodes
    assert req.disposal_capacity.get("swd", 0.0) > 0.0
    assert "pad_a" in req.produced_water_forecast


def test_write_operator_water_tables(tmp_path: Path) -> None:
    model = build_toy_field()
    req = water_request_from_model(model, case_id="toy_water")
    paths = write_operator_water_tables(req, tmp_path)
    assert paths["ProductionPads"].is_file()
    assert paths["DisposalSites"].is_file()
    assert paths["ProducedWaterForecast"].is_file()
    text = paths["ProducedWaterForecast"].read_text()
    assert "pad_a" in text
    assert "water_bbl" in text


def test_solve_without_pareto_fails_closed(tmp_path: Path) -> None:
    if available():
        pytest.skip("project-pareto installed in this environment")
    model = build_toy_field()
    req = water_request_from_model(model)
    with pytest.raises(ImportError, match="project-pareto"):
        solve_strategic_water(req, tables_out=tmp_path / "tables")


def test_solve_with_pareto_requires_workbook_or_returns_tables(tmp_path: Path) -> None:
    if not available():
        pytest.skip("project-pareto not installed")
    model = build_toy_field()
    req = water_request_from_model(model)
    result = solve_strategic_water(req, tables_out=tmp_path / "tables")
    assert result["status"] in {"tables_ready", "workbook_required"}
    assert result["tables"]
    assert "create_model" in result["api"]


def test_solve_doe_toy_workbook_smoke() -> None:
    if not available():
        pytest.skip("project-pareto not installed")
    workbook = resolve_doe_toy_workbook()
    if workbook is None:
        pytest.skip("DOE strategic_toy_case_study.xlsx not in installed package")
    model = build_toy_field()
    req = water_request_from_model(model, case_id="doe_toy_smoke")
    result = solve_strategic_water(
        req,
        workbook="doe_toy",
        options={"running_time": 30, "gap": 0.05},
    )
    assert result["status"] == "solved_reference_workbook"
    assert result["reference_workbook"] is True
    assert result["workbook"]

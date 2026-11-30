import json
import subprocess
import sys
from pathlib import Path

from landmark_field_network.examples.reference_capacity import contracts, write_contracts


def test_five_reference_assets_have_admin1_keys(tmp_path):
    rows = contracts()
    assert len(rows) == 5
    by_asset = {row["asset"]: row for row in rows}
    assert by_asset["Bakken"]["admin1_key"] == "US-ND"
    assert by_asset["Permian"]["admin1_key"] == "US-TX"
    assert by_asset["Gulf of Mexico"]["admin1_key"] == "US"
    assert by_asset["Gulf of Mexico"]["state"] == ""
    paths = write_contracts(tmp_path)
    assert len(paths) == 5
    assert (tmp_path / "gulf_of_mexico_capacity.json").is_file()


def test_publish_capacity_cli(tmp_path):
    out = tmp_path / "caps"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "landmark_field_network.cli",
            "publish-capacity",
            "--out",
            str(out),
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        env={**dict(**__import__("os").environ), "PYTHONPATH": "src"},
    )
    payload = json.loads(proc.stdout)
    assert payload["count"] == 5
    assert (out / "gulf_of_mexico_capacity.json").is_file()
    assert (out / "mature_conventional_capacity.json").is_file()


def test_gom_spare_factor_owned_by_field_network(tmp_path):
    rows = contracts(gom_spare_gas_factor=0.6)
    by_asset = {row["asset"]: row for row in rows}
    assert by_asset["Gulf of Mexico"]["spare_gas_mscfd"] == 15_000.0
    assert by_asset["Gulf of Mexico"]["gom_spare_gas_factor"] == 0.6
    assert by_asset["Permian"]["spare_gas_mscfd"] == 100_000.0
    paths = write_contracts(tmp_path, gom_spare_gas_factor=0.6)
    gom = json.loads((tmp_path / "gulf_of_mexico_capacity.json").read_text())
    assert gom["spare_gas_mscfd"] == 15_000.0
    assert any(p.name == "gulf_of_mexico_capacity.json" for p in paths)

    out = tmp_path / "cli"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "landmark_field_network.cli",
            "publish-capacity",
            "--out",
            str(out),
            "--gom-spare-factor",
            "0.6",
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        env={**dict(**__import__("os").environ), "PYTHONPATH": "src"},
    )
    payload = json.loads(proc.stdout)
    assert payload["gom_spare_gas_factor"] == 0.6
    assert payload["gom_spare_gas_mscfd"] == 15_000.0

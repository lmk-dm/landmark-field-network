# Capability map — Field Network

```text
CAPABILITY
network_aware_project_selection

OWNER
landmark-field-network

ACTIVE PATHS
fixed Plan
  → apply_plan (forecast + capacity)
  → solve_network (Pyomo LP, HiGHS)
  → produced / curtailment / shadow_price
  proof: tests/test_network_curtailment.py
  proof: tests/test_shadow_prices.py
FieldModel inventory
  → optimize_portfolio(method=integrated)  # default reference
  → Plan + re-solved network duals
  proof: tests/test_selection_timing.py
FieldModel inventory
  → optimize_portfolio(method=benders)
  → master binaries + network LP cuts
  → same Plan / NetworkResult contracts
  proof: tests/test_benders_parity.py
  proof: tests/test_benders_scaling.py
Plan
  → attribute (standalone, marginal, interaction, Shapley)
  proof: tests/test_attribution.py
20-pad / 5-facility inventory
  → optimize_portfolio(method=integrated)  # certifies NPV (~2.5s)
  → optimize_portfolio(method=benders)     # same NPV; dual gap closed
  → attribute (standalone/marginal) + economics_project_list handoff
  proof: tests/test_operator_scale.py
Benders formal convergence
  → fix_to_earliest_start inventories through 16 pads (master cuts)
  → at ≤32 projects, integrated MILP dual-bound certification if master stalls
  proof: tests/test_operator_scale.py::test_benders_converges_through_16_pads
  proof: tests/test_operator_scale.py::test_benders_converges_at_20_pads
network-hydraulics dump_two_pad_capacity / dump_capacity JSON
  → landmark_field_network.hydraulics_capacity (live cargo dump, else frozen JSON)
  → two_pad_tie_in shared gas capacity (Mcf/period)
  → enumerate_tie_in_plans / tie_in_decision
  → NPV + timing + compressor breakeven
  → verify_schedule_against_hydraulics
  proof: tests/test_hydraulics_capacity.py
  proof: tests/test_two_pad_tie_in.py
  CLI: field-network tie-in
  owner of Mcf figures: network-hydraulics (not Field Network)
EconomicsHandoff
  → reconcile_plan → POST {ECONOMICS_URL}/api/v1/dcf/volume-runs
    (Rust landmark-economics-core; no in-process Python DCF)
  → facility capital PV folded into fiscal portfolio
  → optional write_aries_deck (landmark.aries_job_deck.v1)
  proof: tests/test_reconcile.py
  proof: tests/test_aries_deck.py
  CLI: field-network reconcile [--deck-out …]
optimize → same-plan reconcile (capital coefficients)
  → economics_project_list(opt.plan) + reconcile_plan(opt.plan, opt.network, deck_out=…)
  → default deck path: <reconcile-out stem>.aries_job.txt
  proof: tests/test_optimize_reconcile_path.py
  CLI: field-network optimize --export … --reconcile-out … [--deck-out …]
  consumer: landmark-capital validation/coherence_pipeline.py
NetworkResult shadow prices
  → propose_facility_projects → FieldModel.projects
  proof: tests/test_propose.py
  CLI: field-network propose
fixed Plan + Scenario set
  → evaluate_plan_scenarios (E[NPV], CVaR)
  proof: tests/test_scenarios.py
  CLI: field-network scenarios
reported_production.csv | reported_production_rrc.csv
  → load_reported_production_csv | load_rrc_production_csv
  → validate_fixed_plan
  proof: tests/test_hindcast.py
  CLI: field-network hindcast [--format simple|rrc]
FieldModel water arcs
  → water_request_from_model → write_operator_water_tables
  → solve_strategic_water(workbook=…) → get_data → create_model → solve_model
  → workbook='doe_toy' smokes DOE strategic_toy_case_study.xlsx (API wiring only)
  proof: tests/test_pareto.py
  CLI: field-network pareto [--tables-out …] [--workbook path|doe_toy]

DUPLICATE PATHS
landmark-decision-simulation evaluation/portfolio.py
  → binary knapsack over fixed Alternative EV
  → capital / rig / people caps only
landmark-dsu fieldopt-plan constraints Capacity
  → curtail volumes on a fixed development schedule
  → does not choose projects
landmark-development POST /api/v1/portfolio
  → screening / experience compose
field-architect
  → explicit non-goal: not a facilities network optimizer

TARGET PATH
consumer (development / capital planning)
  → FieldModel contract
  → landmark-field-network owner
  → Plan + AttributionReport
  → landmark-economics / ARIES fiscal reconcile
  → EconomicsHandoff (+ fiscal NPV)
  → landmark-capital AllocationModel (company capital compile)
  → proof: landmark-capital/docs/ESTATE_CAPITAL_PATH.md + validation/coherence_pipeline.py

DELETE AFTER MIGRATION
none yet — no prior Field Network implementation existed

PROOF
pytest in this repo
field-network network|optimize|attribute on toy field

STATUS
MOVED_NOT_WIRED → no: greenfield owner
DUPLICATED meaning with decision-simulation knapsack → NO (different capability)
partial: proprietary Halliburton ARIES binary (open ARIES-job deck + volume-DCF active);
  live PARETO operator workbook (DOE toy smoke + HiGHS fallback without idaes active)
two_pad capacities: CANONICAL via live dump_capacity (frozen JSON fallback)
Reference Energy spare contracts: CANONICAL via publish-capacity / write_contracts
  → landmark-capital data/reference-energy/*_capacity.json
  proof: landmark-capital validation/capacity_contracts_pipeline.py
ARIES-job deck / facility fiscal PV / RRC-shaped hindcast ingest: CANONICAL in this owner
```



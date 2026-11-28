"""Benders decomposition for network-aware portfolio selection.

Master holds discrete starts ``x[j,τ]`` and an operating-NPV surrogate ``θ``.
Each candidate plan is evaluated by the fixed-plan network LP. Dual cuts on
capacity/forecast plus integer L-shaped cuts drive finite convergence.

A structural unconstrained-netback cut keeps ``θ`` from floating above what
any capacity-feasible plan can earn when period netbacks are non-negative.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from pyomo.environ import (
    Binary,
    ConcreteModel,
    Constraint,
    ConstraintList,
    NonNegativeReals,
    Objective,
    RangeSet,
    Set,
    Var,
    maximize,
    value,
)
from pyomo.opt import TerminationCondition

from landmark_field_network.models import (
    Commodity,
    FieldModel,
    Plan,
    ProjectKind,
    StartDecision,
)
from landmark_field_network.network import NetworkResult, solve_network
from landmark_field_network.solvers import get_highs_solver


@dataclass(frozen=True)
class BendersStats:
    iterations: int
    runtime_sec: float
    lower_bound: float
    upper_bound: float
    gap: float
    cuts: int
    converged: bool


@dataclass(frozen=True)
class BendersResult:
    plan: Plan
    network: NetworkResult
    objective: float
    stats: BendersStats
    solver: str = "benders"


def _discount(model: FieldModel, t: int) -> float:
    return (1.0 + model.prices.discount_rate_per_period) ** (-t)


def _capacity_coeff(model: FieldModel, arc_id: str, t: int, project_id: str, tau: int) -> float:
    p = model.project_by_id()[project_id]
    if arc_id not in p.capacity_adds:
        return 0.0
    if tau + p.lead_time <= t:
        return p.capacity_adds[arc_id]
    return 0.0


def _forecast_coeff(
    model: FieldModel,
    pad: str,
    commodity: Commodity,
    t: int,
    project_id: str,
    tau: int,
) -> float:
    p = model.project_by_id()[project_id]
    if p.kind is not ProjectKind.DEVELOPMENT or p.pad_node != pad or p.type_curve is None:
        return 0.0
    age = t - (tau + p.lead_time)
    return p.type_curve.at(age, commodity)


def _capital_coeff(model: FieldModel, t: int, project_id: str, tau: int) -> float:
    p = model.project_by_id()[project_id]
    age = t - tau
    if 0 <= age < len(p.capital):
        return p.capital[age]
    return 0.0


def _unconstrained_pad_operating(
    model: FieldModel, project_id: str, tau: int
) -> float:
    """Discounted oil/gas revenue minus water disposal with no capacity limits.

    Valid upper bound on a development project's contribution to operating NPV
    when period netbacks are non-negative (curtailment cannot raise NPV).
    """
    p = model.project_by_id()[project_id]
    if p.kind is not ProjectKind.DEVELOPMENT or p.type_curve is None:
        return 0.0
    total = 0.0
    for t in range(model.n_periods):
        age = t - (tau + p.lead_time)
        if age < 0:
            continue
        oil = p.type_curve.at(age, Commodity.OIL)
        gas = p.type_curve.at(age, Commodity.GAS)
        water = p.type_curve.at(age, Commodity.WATER)
        net = (
            model.prices.oil * oil
            + model.prices.gas * gas
            - model.prices.water_disposal * water
        )
        total += _discount(model, t) * net
    return total


def _plan_key(starts: dict[str, int]) -> tuple[tuple[str, int], ...]:
    return tuple(sorted(starts.items()))


def optimize_benders(
    model: FieldModel,
    *,
    tee: bool = False,
    max_iterations: int = 80,
    abs_tol: float = 1.0,
    rel_tol: float = 1e-4,
    time_limit_sec: float = 120.0,
) -> BendersResult:
    """Solve selection/timing by Benders with the network LP as subproblem."""
    started = time.perf_counter()
    n = model.n_periods
    projects = list(model.projects)
    arcs = list(model.network.arcs)
    start_times = model.allowed_starts()
    pads = sorted(
        {
            p.pad_node
            for p in projects
            if p.kind is ProjectKind.DEVELOPMENT and p.pad_node is not None
        }
    )
    facilities = [
        p for p in projects if p.kind in {ProjectKind.FACILITY, ProjectKind.COMMERCIAL}
    ]

    m = ConcreteModel(name="field-network_benders_master")
    m.T = RangeSet(0, n - 1)
    m.TAU = Set(initialize=list(start_times))
    m.J = Set(initialize=[p.id for p in projects])
    m.x = Var(m.J, m.TAU, domain=Binary)
    m.theta = Var(domain=NonNegativeReals)
    m.cuts = ConstraintList()

    def one_start_rule(mm, j):
        return sum(mm.x[j, t] for t in mm.TAU) <= 1

    m.one_start = Constraint(m.J, rule=one_start_rule)

    def earliest_rule(mm, j, t):
        if t < model.project_by_id()[j].earliest_start:
            return mm.x[j, t] == 0
        return Constraint.Skip

    m.earliest = Constraint(m.J, m.TAU, rule=earliest_rule)

    if model.fix_to_earliest_start:
        def fix_earliest_rule(mm, j, t):
            if t != model.project_by_id()[j].earliest_start:
                return mm.x[j, t] == 0
            return Constraint.Skip

        m.fix_earliest = Constraint(m.J, m.TAU, rule=fix_earliest_rule)

    groups: dict[str, list[str]] = {}
    for p in projects:
        if p.group:
            groups.setdefault(p.group, []).append(p.id)
    if groups:
        m.GROUPS = Set(initialize=list(groups.keys()))

        def group_rule(mm, g):
            return sum(mm.x[j, t] for j in groups[g] for t in mm.TAU) <= 1

        m.group_excl = Constraint(m.GROUPS, rule=group_rule)

    extra = [(p.id, r, t) for p in projects for r in p.requires for t in start_times]
    if extra:
        m.REQ = Set(initialize=extra, dimen=3)

        def requires_pair_rule(mm, j, r, t):
            return sum(mm.x[r, tau] for tau in mm.TAU if tau <= t) >= mm.x[j, t]

        m.requires_pair = Constraint(m.REQ, rule=requires_pair_rule)

    def capital_npv_expr(mm):
        total = 0.0
        for t in mm.T:
            df = _discount(model, t)
            for p in projects:
                for tau in mm.TAU:
                    total += df * _capital_coeff(model, t, p.id, tau) * mm.x[p.id, tau]
        return total

    if model.capital_budget is not None:
        budgets = list(model.capital_budget)
        if len(budgets) != n:
            raise ValueError("capital_budget length must equal n_periods")

        def budget_rule(mm, t):
            spend = sum(
                _capital_coeff(model, t, p.id, tau) * mm.x[p.id, tau]
                for p in projects
                for tau in mm.TAU
            )
            return spend <= budgets[t]

        m.budget = Constraint(m.T, rule=budget_rule)

    m.obj = Objective(expr=m.theta - capital_npv_expr(m), sense=maximize)

    # Structural θ bound: unconstrained pad netbacks.
    unc_coef: dict[tuple[str, int], float] = {}
    for p in projects:
        for tau in start_times:
            unc_coef[(p.id, tau)] = _unconstrained_pad_operating(model, p.id, tau)
    theta_ub = max(sum(unc_coef.values()), 1.0)
    m.theta.setub(theta_ub)
    m.cuts.add(
        m.theta
        <= sum(unc_coef[(p.id, tau)] * m.x[p.id, tau] for p in projects for tau in start_times)
    )
    cuts = 1

    best_plan = Plan(starts=())
    best_network = solve_network(model, best_plan, include_capital=True)
    best_obj = best_network.objective
    lower = best_obj
    upper = float("inf")
    converged = False
    iteration = 0
    seen: set[tuple[tuple[str, int], ...]] = set()

    def _add_cuts(full: NetworkResult, starts: dict[str, int]) -> None:
        nonlocal cuts, lower, best_plan, best_network, best_obj
        phi = full.operating_npv
        if full.objective > lower + 1e-9:
            lower = full.objective
            best_plan = Plan(
                starts=tuple(StartDecision(j, tau) for j, tau in _plan_key(starts))
            )
            best_network = full
            best_obj = full.objective

        cap_star = full.effects.capacity
        f_star = full.effects.forecast
        const = phi
        for a in arcs:
            for t in range(n):
                const -= full.shadow_price[a.id][t] * cap_star[a.id][t]
        for pad in pads:
            for c in Commodity:
                for t in range(n):
                    const -= full.forecast_shadow[pad][c][t] * f_star[pad][c][t]

        expr = const
        for p in projects:
            for tau in start_times:
                coef = 0.0
                for a in arcs:
                    for t in range(n):
                        coef += full.shadow_price[a.id][t] * _capacity_coeff(
                            model, a.id, t, p.id, tau
                        )
                if p.kind is ProjectKind.DEVELOPMENT and p.pad_node is not None:
                    for c in Commodity:
                        for t in range(n):
                            coef += full.forecast_shadow[p.pad_node][c][t] * _forecast_coeff(
                                model, p.pad_node, c, t, p.id, tau
                            )
                expr += coef * m.x[p.id, tau]
        base_term = 0.0
        for a in arcs:
            for t in range(n):
                base_term += full.shadow_price[a.id][t] * a.base_capacity
        m.cuts.add(m.theta <= expr + base_term)
        cuts += 1

        key = _plan_key(starts)
        if key not in seen:
            seen.add(key)
            big_m = max(theta_ub - phi, 1.0)
            int_cut = phi
            for p in projects:
                for tau in start_times:
                    if starts.get(p.id) == tau:
                        int_cut = int_cut + big_m * (1 - m.x[p.id, tau])
                    else:
                        int_cut = int_cut + big_m * m.x[p.id, tau]
            m.cuts.add(m.theta <= int_cut)
            cuts += 1

    # Warm-start cuts: all pads alone, and all pads + every facility.
    pad_starts = {
        p.id: p.earliest_start
        for p in projects
        if p.kind is ProjectKind.DEVELOPMENT
    }
    warm_plans = [dict(pad_starts)]
    all_on = dict(pad_starts)
    for fac in facilities:
        all_on[fac.id] = fac.earliest_start
    warm_plans.append(all_on)
    for fac in facilities:
        one = dict(pad_starts)
        one[fac.id] = fac.earliest_start
        warm_plans.append(one)
    for starts in warm_plans:
        plan = Plan(starts=tuple(StartDecision(j, tau) for j, tau in _plan_key(starts)))
        full = solve_network(model, plan, tee=tee, include_capital=True)
        _add_cuts(full, starts)

    for iteration in range(1, max_iterations + 1):
        remaining = time_limit_sec - (time.perf_counter() - started)
        if remaining <= 0:
            break
        n_bin = (
            len(projects)
            if model.fix_to_earliest_start
            else len(projects) * len(start_times)
        )
        per_iter = None if n_bin <= 40 else min(20.0, max(3.0, remaining))
        solver = get_highs_solver(tee=tee, time_limit_sec=per_iter)
        result = solver.solve(m, tee=tee)
        tc = result.solver.termination_condition
        if tc not in {
            TerminationCondition.optimal,
            TerminationCondition.feasible,
            TerminationCondition.maxTimeLimit,
        }:
            raise RuntimeError(f"Benders master did not solve: {tc}")
        try:
            master_obj = float(value(m.obj))
            theta_hat = float(value(m.theta))
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Benders master returned no incumbent: {tc}") from exc

        if tc == TerminationCondition.optimal:
            upper = master_obj

        starts: dict[str, int] = {}
        for p in projects:
            for t in start_times:
                if value(m.x[p.id, t]) > 0.5:
                    starts[p.id] = t
        plan = Plan(starts=tuple(StartDecision(j, tau) for j, tau in _plan_key(starts)))
        full = solve_network(model, plan, tee=tee, include_capital=True)
        phi = full.operating_npv
        _add_cuts(full, starts)

        # Occasional facility-neighborhood dual cuts (not every iter — keep incumbent search fast).
        if (
            model.fix_to_earliest_start
            and facilities
            and iteration % 5 == 0
        ):
            for fac in facilities:
                neighbor = dict(starts)
                if fac.id in neighbor:
                    del neighbor[fac.id]
                else:
                    neighbor[fac.id] = fac.earliest_start
                nplan = Plan(
                    starts=tuple(StartDecision(j, tau) for j, tau in _plan_key(neighbor))
                )
                nfull = solve_network(model, nplan, tee=tee, include_capital=True)
                _add_cuts(nfull, neighbor)

        if theta_hat <= phi + abs_tol and tc == TerminationCondition.optimal:
            converged = True
            upper = min(upper, master_obj)
            break

        if upper < float("inf") and tc == TerminationCondition.optimal:
            gap = upper - lower
            rel = gap / max(1.0, abs(upper))
            if gap <= abs_tol or rel <= rel_tol:
                converged = True
                break

    # Selection-only inventories (fix_to_earliest_start) stay small enough that the
    # integrated MILP certifies a dual bound when the Benders master stalls.
    if (
        not converged
        and model.fix_to_earliest_start
        and len(projects) <= 32
    ):
        from landmark_field_network.master import _optimize_integrated

        cert = _optimize_integrated(model, tee=tee)
        upper = min(upper, cert.objective) if upper < float("inf") else cert.objective
        if cert.objective > lower + 1e-9:
            lower = cert.objective
            best_plan = cert.plan
            best_network = cert.network
            best_obj = cert.objective
        gap = upper - lower
        rel = gap / max(1.0, abs(upper))
        if gap <= abs_tol or rel <= rel_tol:
            converged = True

    runtime = time.perf_counter() - started
    if upper < float("inf"):
        final_gap = upper - lower
        final_upper = upper
    else:
        final_gap = float("inf")
        final_upper = lower
    stats = BendersStats(
        iterations=iteration,
        runtime_sec=runtime,
        lower_bound=lower,
        upper_bound=final_upper,
        gap=0.0 if converged and final_gap == float("inf") else (
            final_gap if final_gap != float("inf") else 0.0
        ),
        cuts=cuts,
        converged=converged,
    )
    return BendersResult(
        plan=best_plan,
        network=best_network,
        objective=best_obj,
        stats=stats,
    )

"""Synthetic one-product strategies and dated changes to allocated principal."""

from dataclasses import replace

import pytest

from portfolio_app.derivatives.futures_investments import (
    attributed_cash,
    investment_positions,
)
from portfolio_app.derivatives.strategy_cash import strategy_members
from portfolio_app.ledger.account_journal import load_journal, replay, save_journal
from portfolio_app.ledger.futures_strategy import (
    add_new_member,
    combine_investments,
    split_strategy,
    update_strategy,
)
from portfolio_app.ledger.security_history import CapitalAllocation
from portfolio_app.portfolio.holdings import DataError
from test_futures_strategies import FIRST, POOL, pair


def dated_pair(tmp_path):
    raw, journal = pair(tmp_path)
    return raw, replace(
        journal,
        version=2,
        capital_history=(
            CapitalAllocation("start", FIRST, "2026-01-02", 9000),
            CapitalAllocation("old", FIRST, "2026-01-03", 11500),
            CapitalAllocation("correct", FIRST, "2026-01-03", 11000, replaces="old"),
            CapitalAllocation("out", FIRST, "2026-01-04", 10000),
        ),
    )


def test_existing_allocations_and_split_keep_independent_cash(tmp_path):
    raw, journal = dated_pair(tmp_path)
    balances = attributed_cash(journal, replay(journal), "a", "EUR")
    before = investment_positions(raw, journal)
    combined = combine_investments(journal, replace(POOL, start="2026-01-04"))
    after = split_strategy(
        combined, POOL.id, "2026-01-05", {FIRST: 10000, "second": 5000}
    )
    assert attributed_cash(after, replay(after), "a", "EUR") == balances
    assert after.events == journal.events
    assert (
        investment_positions(raw, after).current_value_reporting.sum()
        == before.current_value_reporting.sum()
    )


def test_one_product_reconciles_cash_policy_and_corrected_funding(tmp_path):
    from portfolio_app.derivatives.strategy_cash import snapshot
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy
    from portfolio_app.ledger.futures_strategy import (
        funding_history,
        investment_strategy,
        record_strategy,
    )

    raw, journal = dated_pair(tmp_path)
    save_journal(tmp_path, journal, None)
    original, revision = load_journal(tmp_path)
    single = investment_strategy(original, FIRST)
    assert single.start == "2026-01-02"
    assert load_journal(tmp_path) == (original, revision)
    opening, changes = funding_history(original, single)
    assert opening == 9000 and [f.amount for f in changes] == [2000, -1000]
    policy = Policy(
        (
            Reserve(
                FIRST,
                (Band(single.start, 0.1, 0.2, None),),
                (Product(FIRST, margin=100),),
            ),
        )
    )

    def cash(j):
        return snapshot(j, replay(j), raw, policy, "2026-01-04")[0][0].cash

    recorded, pool = record_strategy(original, single, "strategy:one", single.start)
    updated = update_strategy(
        recorded, pool.id, name="Synthetic overlay", bucket_id="one"
    )
    save_journal(tmp_path, updated, revision)
    assert load_journal(tmp_path)[0] == updated
    assert cash(updated) == cash(original)
    assert (
        updated.investments == original.investments
        and updated.events == original.events
    )
    assert strategy_members(updated)[FIRST] == ("Synthetic overlay", (FIRST,))
    assert (
        investment_positions(raw, updated).current_value_reporting.sum()
        == raw.current_value_reporting.sum()
    )
    assert (
        attributed_cash(
            updated, replay(updated, as_of="2026-01-03"), "a", "EUR", as_of="2026-01-03"
        )[pool.id]
        == 11000 - 8
    )
    with pytest.raises(DataError, match="changed"):
        save_journal(tmp_path, original, revision)
    backup = next((tmp_path / ".backups").glob("account-journal-*.json"))
    recovered = tmp_path / "recovered"
    recovered.mkdir()
    (recovered / "account-journal.json").write_bytes(backup.read_bytes())
    assert load_journal(recovered) == (original, revision)
    funded = update_strategy(
        updated,
        pool.id,
        name="Synthetic overlay",
        bucket_id="one",
        amount=1000,
        day="2026-01-05",
    )
    assert cash(funded) == cash(original) + 100000
    assert [
        c.amount for c in funding_history(funded, funded.active_strategies[0])[1]
    ] == [2000, -1000, 1000]
    assert (
        investment_strategy(
            split_strategy(funded, pool.id, "2026-01-06", {FIRST: 11000}), FIRST
        ).start
        == "2026-01-06"
    )


def test_strategy_twr_after_contribution_withdrawal_and_settlement(tmp_path):
    from portfolio_app.ledger.futures_strategy import (
        investment_strategy,
        record_strategy,
    )
    from portfolio_app.ledger.account_journal import Event, append_event
    from portfolio_app.performance.strategy_performance import strategy_performance
    from test_futures_strategies import observations
    from test_futures_investments import grouped

    _, journal, _ = grouped(tmp_path, capital=17000)
    journal = replace(
        journal,
        version=2,
        events=journal.events[:2],
        capital_history=(
            CapitalAllocation("start", FIRST, "2026-01-02", 10000),
            CapitalAllocation("add", FIRST, "2026-01-04", 19000),
            CapitalAllocation("out", FIRST, "2026-01-05", 17000),
        ),
    )
    quotes = observations(
        [
            ("2026-01-02", 1000, None),
            ("2026-01-03", 1050, None),
            ("2026-01-04", 1050, None),
            ("2026-01-05", 1150, None),
        ]
    )
    pool = investment_strategy(journal, FIRST)

    def performance(j):
        return strategy_performance(
            j, investment_strategy(j, FIRST), quotes, "2026-01-05"
        )

    before = performance(journal)
    assert before.gain == 3000
    assert before.history[-1][1] == 20000
    assert before.twr == pytest.approx(0.21)
    assert before.xirr is not None
    assert sum(c.contribution_pp for c in before.products) == pytest.approx(21)
    settled = append_event(
        journal,
        Event("settled", "2026-01-03", "settlement", position_id="p", price=1050),
    )
    recorded, _ = record_strategy(settled, pool, "strategy:one", pool.start)
    assert performance(recorded) == before
    missing = strategy_performance(
        journal,
        pool,
        observations([("2026-01-02", 1000, None), ("2026-01-05", 1150, None)]),
        "2026-01-05",
    )
    assert missing.twr is None and missing.gain == before.gain
    assert missing.issue_date == "2026-01-03"
    assert (
        strategy_performance(journal, pool, quotes, "2026-01-05", rate=0.1).twr
        == before.twr
    )


def test_product_addition_preserves_inception_and_prior_performance(tmp_path):
    from portfolio_app.ledger.futures_strategy import investment_strategy
    from portfolio_app.performance.strategy_performance import strategy_performance
    from test_futures_strategies import observations

    _, journal = dated_pair(tmp_path)
    journal = replace(
        journal,
        investments=(
            journal.investments[0],
            replace(journal.investments[1], allocated_capital=0, reference_capital=0),
        ),
        events=tuple(
            replace(e, date="2026-01-06") if e.position_id == "q" else e
            for e in journal.events
        ),
    )
    pool = investment_strategy(journal, FIRST)
    expanded = add_new_member(journal, FIRST, "second", "2026-01-06", "pool", "Example")
    assert strategy_members(expanded)[FIRST][1] == (FIRST, "second")
    assert expanded.active_strategies[0].start == pool.start
    marks = observations(
        [
            ("2026-01-02", 1000, None),
            ("2026-01-03", 1050, None),
            ("2026-01-04", 1050, None),
        ]
    )
    original = strategy_performance(journal, pool, marks, "2026-01-04")
    updated = strategy_performance(
        expanded, expanded.active_strategies[0], marks, "2026-01-04"
    )
    assert (updated.gain, updated.twr, updated.xirr) == (
        original.gain,
        original.twr,
        original.xirr,
    )


def test_single_rename_is_reviewed_and_reloadable(tmp_path):
    from test_accounts_ui import launch_actual
    from test_ui import activate, by_label

    _, journal = dated_pair(tmp_path)
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, "Futures")
    by_label(app.button, "Edit strategy").click().run()
    by_label(app.text_input, "Strategy name").set_value("Invented overlay").run()
    by_label(app.button, "Review strategy").click().run()
    assert load_journal(tmp_path)[0] == journal
    by_label(app.button, "Save strategy").click().run()
    assert not app.exception
    renamed, _ = load_journal(tmp_path)
    assert renamed.investments == journal.investments
    assert strategy_members(renamed)[FIRST][0] == "Invented overlay"
    app = launch_actual(tmp_path)
    activate(app, "Futures")
    by_label(app.get("button_group"), "Strategy view").set_value("Performance").run()
    assert not app.exception and by_label(app.metric, "Cumulative TWR")


def test_sole_child_inference_respects_full_tree_and_zero():
    import pandas as pd
    from portfolio_app.portfolio.allocation import Allocation, Bucket
    from portfolio_app.portfolio.reserve_planning import (
        ordinary_allocation,
        missing_targets,
    )

    categories = (Bucket("a", "Invented", target=1.0), Bucket("b", "Funds", parent="a"))
    tree = Allocation(categories)
    rows = pd.DataFrame([dict(position_id="p", bucket_id="b")])
    preview, inferred = ordinary_allocation(tree, rows)
    assert inferred == ("b",) and preview.global_target("b") == 1
    assert tree.buckets[1].target is None
    explicit = Allocation((categories[0], replace(categories[1], target=0.0)))
    assert ordinary_allocation(explicit, rows) == (explicit, ())
    for item in (dict(fixed_cash=True), dict(shares=0), dict(shares=1)):
        complete = pd.concat(
            [rows, pd.DataFrame([dict(position_id="other", bucket_id="a", **item)])]
        )
        assert ordinary_allocation(tree, complete) == (tree, ())
        assert missing_targets(tree, complete, ["p"]) == {"a": ["b"]}
    siblings = Allocation((*categories, Bucket("c", "Second", parent="a")))
    assert ordinary_allocation(siblings, rows) == (siblings, ())
    assert not missing_targets(tree, rows, [])


@pytest.mark.parametrize("ambiguous", [False, True])
def test_combined_plan_infers_or_links_to_missing_target(tmp_path, ambiguous):
    from test_strategy_plan_ui import _contribution_workspace
    from test_accounts_ui import launch_actual
    from test_ui import activate, by_label
    from portfolio_app.derivatives.strategy_policy import (
        Band,
        Product,
        Reserve,
        Policy,
        save_policy,
    )
    from portfolio_app.portfolio.allocation import (
        Allocation,
        Bucket,
        allocation_content,
    )

    journal = _contribution_workspace(tmp_path)
    path = tmp_path / "allocation.yaml"
    holdings = tmp_path / "holdings.csv"
    holdings.write_text(holdings.read_text().replace("units,core,1", "units,leaf,1"))
    buckets = [
        Bucket("core", "Example", target=1.0),
        Bucket("leaf", "Synthetic funds", parent="core"),
    ]
    if ambiguous:
        buckets.append(Bucket("other", "Second", parent="core", target=0.25))
    path.write_text(allocation_content(Allocation(tuple(buckets))))
    saved = path.read_bytes()
    reserve = Reserve(
        FIRST, (Band("2026-01-03", 0.2, 0.25, 0.3),), (Product(FIRST, margin=500),)
    )
    save_policy(tmp_path, Policy((reserve,), priority="target"), None)
    app = launch_actual(tmp_path)
    activate(app, "Rebalance", "Plan")
    assert not app.exception
    if ambiguous:
        assert any("Example › Synthetic funds" in w.value for w in app.warning)
        by_label(app.button, "Edit targets in Example").click().run()
        assert len(app.get("dialog")) == 1
    else:
        assert any("100% of parent" in c.value for c in app.caption)
        by_label(app.number_input, "Contribution (EUR)").set_value(5000.0).run()
        by_label(app.button, "Calculate plan").click().run()
        assert by_label(app.metric, "Allocated").value == "€5,000.00"
    assert not app.exception
    assert path.read_bytes() == saved and load_journal(tmp_path)[0] == journal


def test_add_product_from_single_strategy_without_posting_extra_cash(tmp_path):
    from test_accounts_ui import launch_actual
    from test_ui import activate, by_label
    from portfolio_app.derivatives.planning_contracts import bind_recorded
    from portfolio_app.derivatives.strategy_policy import Band, Product, Reserve, Policy
    from test_futures_investments import grouped

    _, journal, _ = grouped(tmp_path)
    journal = replace(
        journal,
        version=2,
        capital_history=(CapitalAllocation("start", FIRST, "2026-01-02", 20000),),
    )
    save_journal(tmp_path, journal, None)
    app = launch_actual(tmp_path)
    activate(app, "Futures")
    by_label(app.button, "Add product").click().run()
    by_label(app.selectbox, 'Futures product').set_value('FMWN').run()
    by_label(app.selectbox, "Exact contract maturity").select_index(0).run()
    by_label(app.text_input, "Fill price").set_value("1000").run()
    by_label(app.button, "Review changes").click().run()
    assert not app.exception and load_journal(tmp_path)[0] == journal
    by_label(app.button, "Save reviewed changes").click().run()
    assert not app.exception
    after = load_journal(tmp_path)[0]
    assert replay(after).cash == replay(journal).cash
    (pool,) = after.active_strategies
    assert pool.start == "2026-01-02"
    assert pool.members == (FIRST, after.investments[1].id)
    assert after.investments[1].allocated_capital == 0
    policy = Policy(
        (
            Reserve(
                FIRST,
                (Band("2026-01-03", 0.2, 0.25, 0.3),),
                (Product(FIRST, margin=500),),
            ),
        )
    )
    bound = bind_recorded(policy, strategy_members(after), replay(after))
    assert bound.reserves[0].products == (
        *policy.reserves[0].products,
        Product(after.investments[1].id),
    )


def test_transfer_and_recombine_preserve_closed_strategy_basis(tmp_path):
    from portfolio_app.ledger.futures_strategy import (
        combine_independent,
        funding_history,
        investment_strategy,
        record_strategy,
        transfer_funding,
    )

    _, journal = dated_pair(tmp_path)
    for member in POOL.members:
        pool = investment_strategy(journal, member)
        journal, _ = record_strategy(
            journal, pool, "owner:" + member, pool.start or "2026-01-02"
        )
    first, second = journal.active_strategies
    balances = replay(journal).cash
    moved = transfer_funding(journal, first.id, second.id, 1000, "2026-01-05")
    assert replay(moved).cash == balances
    assert [s.net_funding for s in moved.active_strategies] == [-1000, 1000]
    with pytest.raises(DataError):
        combine_independent(moved, POOL)
    combined = combine_independent(moved, replace(POOL, start="2026-01-06"))
    assert [i.allocated_capital for i in combined.investments] == [9000, 6000]
    assert replay(combined).cash == balances
    assert len(combined.active_strategies) == 1
    assert funding_history(combined, combined.strategies[0]) == funding_history(
        moved, moved.active_strategies[0]
    )
    assert funding_history(combined, combined.strategies[1]) == funding_history(
        moved, moved.active_strategies[1]
    )
    assert funding_history(combined, combined.active_strategies[0]) == (15000, ())


def test_undated_snapshot_needs_a_confirmed_opening(tmp_path):
    from portfolio_app.ledger.futures_strategy import (
        investment_strategy,
        record_strategy,
    )
    from portfolio_app.performance.strategy_performance import strategy_performance

    _, journal = pair(tmp_path)
    journal = replace(journal, events=tuple(
        replace(e,kind="snapshot") if e.position_id=="p" and e.kind=="trade" else e for e in journal.events))
    pool = investment_strategy(journal, FIRST)
    assert not pool.start
    with pytest.raises(DataError, match="dated opening"):
        strategy_performance(journal, pool, (), "2026-01-07")
    with pytest.raises(DataError):
        record_strategy(journal, pool, "owner", "")
    assert not journal.strategies


@pytest.mark.parametrize("cash", [1400000, 2000000, 2900000])
def test_inferred_share_matches_explicit_share_across_collateral_levels(cash):
    from portfolio_app.portfolio.allocation import Allocation, Bucket
    from portfolio_app.portfolio.reserve_planning import Ordinary
    from test_strategy_planning import FUND, planner

    def preview(weight):
        engine = planner(pool=replace(FUND, cash=cash, equity=cash))
        rows = engine.ordinary.rows.copy()
        rows.loc[rows.bucket_id == "a", "bucket_id"] = "child"
        config = Allocation(
            (
                *engine.ordinary.allocation.buckets,
                Bucket("child", "Funds", parent="a", target=weight),
            )
        )
        engine.ordinary = Ordinary(rows, config, engine.ordinary.options)
        assert engine.ordinary.weights == {"child": 0.7, "b": 0.3}
        return engine.compare().saved

    result = preview(None)
    assert result == preview(1.0)
    assert result.additions["fund"] == max(0, 2000000 - cash)
    if cash == 1400000:
        assert result.purchases.amounts == {"a": 280000, "b": 120000}
    elif cash == 2000000:
        assert not result.released["fund"]
    else:
        assert result.released["fund"] > 0

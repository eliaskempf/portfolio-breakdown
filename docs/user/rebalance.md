# Rebalance {#planning}

Under **Rebalance → Targets**, the status shows which targets the plan uses.
For category targets, choose the portfolio or a category with member targets, then **Edit targets**
to change the same split shown in Overview. A flexible category opens its
buy and sell priorities directly. **Edit parent split** opens its shared weight.
**Manage categories** lets you
organize categories and move positions. The target table shows the largest target first,
with blank targets below explicit zeros. Equal targets keep their original order.

When exposure planning is available, **Targets to edit** lets you inspect
the category targets or the **Exposure mix** without changing the active plan. Editing the active set updates the targets used by the
plan. If needed, choose **Enable exposure planning** to create your first exposure mix.
Once both sets are saved, choose **Use exposure targets** or **Use category targets**
(**Use position targets** without categories) beside the active plan. The change takes
effect immediately. **Configure exposure targets** sets the universe and weight
convention for an exposure policy. See [Categories and targets](allocation.md#targets).

Open **Rebalance → Plan** to calculate a plan.
Choose **Invest in → Whole portfolio** or a saved category. Enter a **Contribution**
in the reporting currency and click **Calculate plan**. The Overview shortcut opens
the same planner with the category selected. **Rebalance holdings** offers the
fewest-trades and minimum-new-money objectives inside a category. Legacy portfolios
without categories show the mode selector directly. Source instrument/account rows are the tradable units;
Overview/Exposure filters and ETF display groups do not alter this scope.
A calculated exposure plan stays visible across reruns while its prices, policy and planning inputs still match.

## Plan a contribution with futures

The planner reserves collateral across the whole portfolio before applying
ordinary category weights. For example, with €100,000 equity, a €20,000
reserve and a 70/30 split, ordinary targets are €56,000 and €24,000.
A category with a single ordinary subcategory and no direct holdings or
fixed cash can leave that child's weight blank. The combined plan displays
an assumed 100% within the parent. The saved allocation stays unchanged.
An explicit zero remains zero. For ambiguous splits, use **Edit targets**
beside the affected parent. Excluding purchases cannot turn a sibling
group into a single child.

1. In **Targets → Portfolio leverage**, set the preferred range. An optional **Hard maximum** excludes recommendations above it. If you have saved an **Exposure mix**, choose **Edit exposure mix** to change its multiple. The goal applies to the portfolio. The optimizer adjusts only eligible futures.
2. In **Targets → Futures targets**, choose managed strategies and a sizing mode. Open a row under **Contracts** to edit quantities, margin and fees in settlement currency. **Follow holdings** uses the current quantity until you fill in or accept a target. Clear the target to follow holdings again. **Save contract** applies that contract immediately. **Save futures targets** applies changes to strategy selection and sizing separately.
3. Set dated minimum, target and optional upper percentages under **Collateral**. Use **Targets → Funding** for contribution priority, partial funding and releases. Settings are saved in the private `futures-policy.json`. The journal stays unchanged.
4. Choose **Plan → Whole portfolio → Include futures**. Enter an outside contribution or draw from a tracked cash account in the same currency. An internal draw reduces the account balance and leaves equity unchanged before fees. A category-specific contribution stays in that category.
5. Select **Calculate plan**. When the plan releases collateral, **Released collateral** appears below **Allocated**. Open its help for the amount from each strategy and the total available. **Allocated** combines purchases and collateral additions. **Unallocated** shows the amount left over. Together they equal **Available to allocate**. Fees reduce strategy cash and equity. **View impact** compares leverage and category weights before and after the plan. Check settlement and margin before trading.

### Cash priorities

| Priority | Allocation |
|---|---|
| Off | Keep the ordinary planner by default. A futures preview makes no additions or releases. |
| Minimum first | Cover minimums, then share remaining money across strategy and ordinary purchase gaps. |
| Target first | Cover minimums across strategies, then targets, then ordinary purchases. |
| Proportional | Share the available cash by positive monetary gaps from the first cent. |
| Releases only | Allow eligible excess to fund purchases without adding cash to strategies. |

**Proportional** and **Minimum first** give each flexible category a single budget. The saved buy order guides purchases within that budget. Rank 1 alone is enough. If you leave all buy priorities blank, you can still assign amounts with **Edit purchases**.

**Require minimum** and **Require target** reject a partial share below that threshold. Warnings below the breakdown explain skipped top-ups or trades and where to change the relevant settings. If initial margin is uncovered, the warning shows the shortfall. A lower **Funding order** takes priority when competing thresholds cannot both be met. Equal ranks use the selection order. The initial margin can raise the required reserve above the policy target. Trade rules, eligible positions and purchase limits still apply. Use **Edit purchases** to change amounts with the contract quantities fixed.

### Choose the contract quantities

Planned futures trades appear above **Contribution breakdown** in all three modes.

- **Manual** uses the saved quantities or follows holdings where the target is blank. It still checks quantity limits and group rules. Optimizer settings are retained for the other modes.
- **Advisory** estimates ordinary purchases before reserving cash. When the recommendation differs from the target, **Review futures allocation** opens automatically. Compare contract quantities, leverage, net collateral transfer and purchase budget. Choose **Save as target** or **Keep target**. You can reopen the review from the plan.
- **Dynamic** calculates purchases and leverage for each combination and applies the recommendation directly to the preview. Choose **Use saved target** to revert the preview. **Compare alternatives** opens the same review as Advisory, starting with the allocation in the plan. Compare final leverage and trade counts, then choose **Apply to plan** to preview a choice without saving it. Closing the review without applying or saving leaves the plan unchanged.

**Contribution breakdown** uses the same split editor and row actions with futures included. Editing purchases keeps collateral fixed. On a collateral row, **Edit collateral** sets a temporary contribution and **Skip and redistribute** sets it to zero. The plan recalculates purchase amounts while preserving skipped categories, skipped investments and cash set aside. Other strategies’ transfers, releases and contract quantities stay fixed. A skipped row remains available for editing or undo.

The plan flags any shortfall against minimum collateral or initial margin. These edits affect the preview only. Changing the contribution or applying or saving another futures allocation resets them. Use **Targets → Funding** to change the saved policy.

**Closest leverage** is the usual recommendation. Advisory ranks combinations using estimated purchases. The figures shown include actual planned funding, so the final leverage can differ from the estimate. Two further choices are possible within the leverage range after funding.

- **Fewest trades** minimizes the number of futures positions whose quantities change from current holdings. Changing several contracts of one position counts as one trade. If keeping current holdings meets the leverage range after funding, zero trades can win. The contribution and planned purchases can still change leverage.
- **Lowest collateral** minimizes **Total target collateral**. Each strategy contributes the higher of its target collateral and initial margin. This includes collateral already held. **Collateral transfer** shows the net amount the plan moves into or out of the pools.

Ties follow the usual ranking. An alternative appears only when it improves its objective over the recommendation. Identical choices appear once. If the recommendation matches your saved target, Advisory offers **Compare alternatives** when available and skips the automatic popup.

**Save as target** stores the selected contract quantities. No trades are posted. Applying or saving an allocation resets temporary purchase edits. The choice holds for unchanged inputs. A different contribution, valuation or policy can produce a new recommendation. Check **Contribution breakdown** and **View impact** for the selected allocation’s purchases and portfolio effects. The purchase budget includes amounts left unallocated.

- **Optimizer managed** makes a product adjustable. **Fixed quantity** keeps its target or follows holdings if blank. Use signed limits to allow shorts or require a minimum holding. Leave **Highest quantity** blank for an automatic upper bound based on available funding, initial margin and minimum collateral. Saved caps remain in force until cleared. Quantities are limited to 10,000 per direction. A broad search can still require tighter limits. **Minimum nonzero quantity** is optional. For example, with a lower limit of zero and a minimum nonzero quantity of two, the optimizer may choose zero or two or more contracts.
- Sizing uses the saved exposure universe and multiple when present. Otherwise it uses signed market exposure and the preferred leverage. The denominator is portfolio equity after external contributions and fees. Advisory and Dynamic favor combinations inside the range, even when the saved quantities are already inside it. Within the range they prioritize distance to the preferred multiple, followed by exposure composition, remaining capital gaps, trading activity and product preference.
- The search filters by contract counts, turnover and exposure shares before applying the 20,000 combination limit. It uses leverage bounds to skip changes that cannot improve enough and checks actual improvement after funding. The time limit includes filtering. If the primary search times out, the saved plan remains and no recommendation is shown. Once Advisory verifies the winning allocation, it spends up to one more second within the overall time limit comparing alternatives. If that comparison times out, the verified recommendation remains available and the alternatives are hidden.

### Advanced rules

Under **Futures targets → Advanced rules**, choose **Add rule** or open a saved row to edit it. **Save rule** applies just that rule immediately. Save any new managed strategies first. Cancel or close the dialog to discard the draft. To delete a saved rule, open it and confirm **Delete rule**.

Rules apply to final positions, including fixed quantities. All active rules must be met. Choose **Always** or set a threshold for **Desired futures notional**. The threshold uses the positive gap after estimated ordinary purchases and fixed futures, before rounding to contracts. At equality only **≥** triggers.

- **Minimum contracts** requires a combined count across the selected products. Choose long, short or absolute quantities.
- **Minimum exposure share** requires a long position in the primary product and a minimum percentage of the group's combined long notional. Choose 50% to require at least as much exposure in the primary product as in all the others together. The calculation uses contract prices and multipliers. Include every product that should count towards the total.
- **Contract ratio** compares long contract counts. A ratio of 2 requires at least two primary contracts per other contract. Both quantities can be zero. Short positions do not offset long positions in share or ratio rules.
- **Maximum exposure share** caps the primary product’s share of the selected group’s combined long notional. A 40% cap allows at most 40% in that product. An empty group is allowed.
- **Maximum turnover** caps the number of contracts traded across all managed futures, measured from current holdings. Selling one contract and buying three counts as four. Going from two long to one short counts as three. A cap of zero disallows any change.
- **Minimum improvement** requires a change in contracts to reduce the absolute gap to preferred portfolio leverage by at least the specified percentage points. For a 1.30× target, moving from 1.24× to 1.25× improves the gap by one point. The comparison uses final leverage after the same contribution, including purchases, collateral and fees, against keeping current contracts. Advisory also checks this after funding. If keeping current contracts violates another hard constraint, corrective trades can proceed subject to the other rules, including turnover.

A rule can exclude a combination even if it is closest to the preferred leverage. If none qualifies, review the rule alongside quantity limits and funding.

### Eligible futures products

Open **Contract settings** by selecting a row under **Futures targets → Contracts**. In **Futures → Collateral → Strategy coverage**, a planning-only row opens the same dialog. For a held product, choose **Edit → Contract settings** in its position details. **Remove** is available only for planning-only products and requires confirmation.

Under **Futures targets → Contracts**, choose **Add eligible contract** and select a product. Check the initial margin and quantity limits before saving. For a newly selected strategy, the first contract save also starts managing that strategy. A fresh public IBKR estimate fills the margin field when available for all permitted directions.

A new product starts in the strategy’s category. For a standalone investment, the app uses the category of its active contracts when they agree. If the category is missing or ambiguous, choose one in the form. Under **Advanced settings → Category**, you can assign the contract’s planned market exposure to another category without moving the strategy’s capital. Saved choices stay in place when you edit a product.

**Advanced settings** also contains the maturity, price, fees, quantity management and optimizer preferences. If an automatic maturity or price is unavailable, the form shows the required field directly.

**Next quarterly expiry** follows the earliest standard Eurex listing in March, June, September or December strictly after today. The plan shows the exact date. Choose a specific planning maturity to keep it fixed. Previously saved dates stay fixed until changed.

An empty **Planning price** uses the dated Eurex settlement for that expiry, up to seven days old. A manual price only applies to that expiry. With no usable data, optional unopened products are excluded with a warning. A required quantity needs a verified maturity and price. Manual products always require a date, multiplier and price.

Recording a trade still requires an exact contract. When a new holding uniquely matches an automatic product in the same strategy, the planner uses the holding and retains its rules. During an overlapping roll, choose the adjustable expiry. Planning never rolls a holding or posts trades.

## Plan a contribution by level

Under **Rebalance → Plan**, enter the contribution and select **Calculate plan**.
With category targets active, the planner distributes the contribution through every
funded category as far as the saved targets or buy priorities allow. **Contribution breakdown** keeps top-level categories in their saved order. Within each category, positions and subgroups start in descending order of contribution. Column sorting applies within categories. Every funded branch opens down to the proposed
purchases, even when a nested group has just one. You can expand or collapse each branch. Parent rows are
subtotals. **To assign** shows unused category budgets, including a branch with
missing targets. **Show unfunded** includes categories receiving zero. **View impact**
opens on the category selected for planning, or on the whole portfolio for a portfolio plan. **Share of** changes the preview scope. The table
compares current and planned weights and their signed gaps from target, in
percentage points.

For an unrestricted group of categories with equal percentage-point tolerances,
money first reduces the largest shortfall against the post-contribution targets.
Other categories start sharing when their gaps catch up. **Allocation details** shows
current, target and projected percentages and the reserved budget. The sharing
threshold refers to a total contribution to the selected parent, before rounding
to cents. The amount required to bring the first category exactly to its target
assumes it receives the entire contribution. Limits, manual splits and funding
transfers can change the outcome.

Choose **Skip** on a category row to redistribute its budget among its siblings.
Use **Edit split → Skip and keep as cash** to retain the released amount as cash. Redistribution keeps earlier cash remainders
and sibling budgets in place and applies purchase limits to the released money.
If the remaining siblings have all reached target, unconstrained redistribution
shares the excess to keep their percentage-point overweights as even as possible.
When a sibling budget grows, the planner recalculates its underlying purchases
using that branch's category limits.
The skipped category keeps its holdings and saved target. **Undo last skip**
restores the previous proposal.

On a purchase row, **Skip purchase** redistributes within its category. Money with
no eligible destination stays under **To assign**. **Undo last skip** restores the
previous split. **Edit purchase** opens the split with that position first.

Choose **Edit split** on the branch to set category limits or enter one-time amounts. Applying a change distributes its new budgets through reachable
children and preserves independent reviewed branches. Changing the contribution, funding or underlying valuation replaces the displayed suggestion, including one-time edits and skips. Once a contribution plan is displayed, it stays
visible while you edit **Trade rules**. Closing the panel with changed rules calculates
a fresh suggestion and replaces one-time split edits. Closing it with the original settings keeps the current split.
**Trade rules → Compare complete plans** opens
the complete-tree calculation and trade-count comparison. Saved target and leverage
policies are managed under **Rebalance → Targets**.

Use **Category limits** at a parent to set how many children may receive money and the
minimum contribution to each funded child. Individual category amounts override the
shared minimum. Automatic splits reserve enough for at least one minimum purchase
in each newly funded category. You can still enter a smaller category budget
manually. Individual orders must meet the purchase minimum. If a
partly distributed category has purchases below its minimum, its purchases are provisional.

A reservation can stay open even when the category has no eligible purchase. With a
shared trade limit, distributing the reserved budgets can invest less than calculating
one plan for the whole scope. A category cap uses actual category capital after purchases and funding transfers.

## Invest in a saved category

In Overview, select **Capital allocation**, choose a category, and click
**Invest in this category**. In **Rebalance → Plan**, the same destination is
available under **Invest in**. Enter the **Contribution** and select **Calculate plan**. Purchases use the category’s saved capital targets. A flexible
category has a shared target and uses its saved buy priorities. **Trade rules** holds
purchase limits, eligible positions, tolerances and temporary caps.

**Portfolio impact** shows projected portfolio capital and category weights. With
no tracked cash accounts, the preview assumes an outside contribution. If you
track cash accounts, choose an outside contribution or a named account. A cap
relative to the whole portfolio needs this choice before calculation.

An outside contribution adds the full budget to capital. Buying from a tracked
account reduces its posted balance by the purchases and leaves any unused
budget there. Funding from inside the selected category also changes the
category calculation. A shortfall or missing account valuation appears beside
the funding choice. All balances and trades shown here are previews.

A separately managed future with no member target keeps its funded value in
**Portfolio impact**. The member percentages apply to the holdings covered by the
split. For example, two funds worth €500 and €300 with 60/40 targets receive €40
and €60 from a €100 contribution, including when a separately managed future
holds another €200 of category capital.
When allocating between child categories, each child contributes its full funded
capital to the comparison. The future is managed separately within its own category.

## Choose scope and mode {#modes}

Within-category planning uses that category's post-contribution value. Portfolio
contributions first allocate budgets across categories and then within them.
Required sibling targets include subcategories and directly owned investments
and must be complete and total 100%; unrelated category targets are unnecessary for a within-category plan. Relevant valuations
must be complete. Protected categories and their descendants cannot be sold.

The first two modes are available under **Rebalance holdings**. Legacy whole portfolios also offer **Allocate new money**.

| Mode | Meaning |
| --- | --- |
| Fewest trades (buys and sells) | Reach target ranges without new money, minimizing changed rows before turnover. |
| Minimum new money (no sells) | Find the smallest fully invested contribution reaching all ranges, then minimize trades. |
| Allocate new money | Allocate a specified budget subject to chosen constraints and distribution. |

For selected buys, **Rebalance selected positions** accounts for current holdings
and minimizes squared gaps to exact targets. **Spread by target weights** divides
new money proportionally without accounting for existing holdings. **Optimize
rebalancing** minimizes deviation outside ranges and may concentrate the budget
in one position. These distributions serve different purposes.

## Flexible category targets

Within-category plans can include subcategories and investments side by side.
A flexible category is evaluated by the combined value of its investments;
member drift alone creates no trade. A category using Member targets retains its
explicit internal split. Portfolio contributions still allocate parent budgets
before choosing source-position purchases.

Plans obey eligibility, sale protection, caps, minimum purchases and trade limits.
Among plans meeting the selected mode's objectives equally well, the planner uses
the saved buy or sell priorities. Restrictions can require another member;
**Plan details** identifies that fallback. Priorities express a preference, not an
individual target. Flexible members have blank position targets and gaps in the
full allocation table. Portfolio impact includes categories and direct investments.

Exposure planning also supports mixed categories when its saved policy uses
**Categories and investments within each parent**. It evaluates disjoint investment
targets and combined category targets, so parent totals are not counted again.
Flexible groups have no individual exposure targets. Their buy/sell priorities break
ties only after minimizing exposure gaps and turnover. The exposure planner retains
its own permitted-instrument, funding, fee and futures-collateral constraints.

## Purchase rules and tolerances {#constraints}

Portfolio contribution defaults to 500 in the reporting currency, all positions
eligible, **Allow skipping positions**, and an initial minimum purchase of 25. Changing **Minimum purchase** saves it for
this portfolio and reporting currency, including future sessions. Category and position tolerances each start at ±0.5 percentage points. Legacy
**Allocate new money** uses **New money**, and exposes the distribution controls
below when **Limit buys to selected positions** is enabled. Its selected-position
distribution defaults to **Buy every selected position**.

**Buy every selected position** requires its minimum purchase for each row;
insufficient budgets produce a shortfall. **Allow skipping positions** permits a
subset, still respecting minimum buys. Prefer fewer trades can accept a specified
extra RMS target gap compared with the best plan under the trade limit. That
allowance is separate from target tolerance.

Absolute tolerance is in percentage points; relative tolerance is a percentage
of the target. An invented 10% target with ±0.5 pp or ±5% relative tolerance has
an allowed range of 9.5–10.5%. A zero target has zero relative tolerance.

**Only buy existing positions** forbids buys into zero-quantity rows while keeping
their targets. **Exclude empty positions and redistribute targets** instead
redistributes their targets within each category for the calculation. It does
not change saved targets. In a flexible category, empty positions are excluded
without redistributing their inactive member targets; the category target remains. An empty category retains planned capacity.

Temporary maximum allocations state their denominator: selected category or
whole portfolio, using final value including unallocated contribution. Blank
means no cap. Caps do not rewrite targets or force sales in a buy-only plan.
Conflicts with minimum buys or required purchases produce an explanation.

## Interpret the result {#results}

**Contribution breakdown** shows proposed purchases and open category budgets. In the complete-plan view, **Suggested trades** lists buys and sells. **Portfolio impact** compares sibling category
weights. Plan details includes hold rows, budgets and trade-count comparisons.
Unallocated money remains in the final denominator. Reserved category budgets can
remain partly uninvested because of purchase constraints. The preview does not
create a saved cash holding.

[![Synthetic contribution plan showing a EUR 500 input, three suggested buys, EUR 500 invested and zero unallocated cash.](assets/demo-contribution.png)](assets/demo-contribution.png)

*Synthetic offline example using the complete-plan view: the 500 EUR
budget produces three suggested purchases. Compare Invested contribution with
Unallocated cash, then inspect Portfolio impact and Plan details. Calculation
places no orders and saves no quantity changes. Open the image for detail.*

Deviation outside allowed ranges can be zero even when positions are not exactly
on target. RMS gap measures distance from exact targets. Review both with the
unallocated amount and scope. Infeasible constraints or an unproven optimizer
result produce no plan.

Plans are read-only. They assume fractional quantities and exclude fees, taxes,
spreads and lot-size restrictions. No orders are placed and holdings are not
updated. After executing your own trades, update quantities/costs separately.

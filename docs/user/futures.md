# Futures and leverage {#futures-and-leverage-development}

Record futures trades and account balances in your portfolio workspace. You can
use EUR, USD or GBP for account balances, contract settlement and reporting. No broker connection or order execution is involved.
Futures transactions are entered manually; transaction CSV imports are deferred.

## Add an actual futures position

Open **Positions → Add position → Future**. Choose **New opening trade** or
**Already-open position snapshot**. The product starts blank. Enter the date,
signed whole contracts, price and fees in any order. Positive quantities are
long and negative quantities are short. Search by product code or name,
then choose the exact maturity before review. For a manual contract, supply its
currency, point multiplier and tick. Verify the exact maturity rather than
assuming that a product code identifies one contract. Listed products offer the
actual maturities published by Eurex, with no preselected contract. Rolls offer
only later listed maturities. **Historical / manual maturity…** permits an expired
or otherwise unlisted exact contract; verify that date from your trade records.
If the listing source is unavailable, only the explicit manual option is offered.

For **FTAW** (FTSE All-World Net Total Return in USD, TAWNT01U), check the
execution method on your confirmation. Each point is worth USD 10 per contract.
An outright **Order book** fill moves in steps of 0.5 points (USD 5).
**T7 Trade Entry** allows steps of 0.01 points (USD 0.10). For a roll with
two outright fills, check each leg separately. Settlement prices keep their
reported precision. Older trades retain their recorded terms and can show
**Not recorded** when the execution method is unknown.

Select an account or create one. If its cash already appears in Holdings, choose
**Adopt existing cash**: the account balance replaces that holding's contribution
instead of creating another asset. Otherwise enter cash that is not already
recorded elsewhere. For a **New opening trade**, **Account start** defaults to **Existing balance**, a dated
snapshot that leaves earlier account history unknown. Choose **Newly funded account**
only when funding began from a confirmed zero account balance. Enter **Funding date**
and a positive **Initial contribution** in the account currency; the funding date
must be no later than the trade date. This records zero inception
and the dated contribution separately. The contribution must come from outside
the tracked scope; use **Transfer** for cash moving between included accounts.
Enter cash only, not a broker's account net liquidation value. Use zero when there
is no cash to record in an existing-balance snapshot. An account can subsequently have separate
EUR, USD and GBP balances under **Futures → Cash & financing**.
An **Already-open position snapshot** creates an existing-balance account;
it cannot establish a new account's complete opening trade history. For an account
funded before a later contract snapshot, equity and returns before that snapshot
remain unknown even when the earlier cash balance is known.

For an existing position, enter its **last settled price / clearing basis** and
current cash at the snapshot date. That cash already includes earlier settlements;
do not enter those gains again. Earlier transaction performance remains unknown.
For a new trade, enter the actual fill and any opening fees. Optional category
and index-holdings proxy choices control classification and approximate exposure.
Choose **Review changes**, inspect the proposal, then **Save reviewed changes**.
The record persists in the existing workspace without a sandbox marker.

## Investment capital and contract history

The normal entry form also asks for an **Investment name** and **Initial allocated
capital** in the contract's settlement currency. This declares how much existing
account cash belongs to the investment. It neither creates a deposit nor buys the
contract's notional. Zero is allowed; monetary P&L remains available, while a
percentage return requires positive initial capital. Collateral remains an
independent account reservation and is not added to investment value.

Overview and Positions show one persistent investment row across contract rolls:

```text
investment capital value = allocated principal + recorded cumulative net P&L
recorded net P&L = realized trading P&L + unrealized trading P&L − fees − entered taxes + net attributed interest
reference return = recorded net P&L / fixed initial allocated capital
```

Explicitly attributed interest is included in net P&L. Account-level expenses
without a contract attribution remain outside investment performance. The gain
includes closed contracts and pending payments; posting a settlement or receiving
pending cash changes its location, not the gain. Market exposure remains separate.
For example, an invented €20,000 allocation and €1,000 net gain display as a
€21,000 investment with €1,000 gain and 5% reference return, regardless of how much
of that gain has already settled into cash. If the account also contains €3,000
unallocated cash, that appears separately. Attributed cash is counted only once.

Select the investment in Overview or Positions to open **Position details**,
using the same popup as ordinary holdings. The summary shows capital value, net
P&L and market exposure. Use **Edit** beside the title to change the strategy
name and funding, the investment label or its allocation. **Contract settings**
appears there for a managed product and controls planning quantities, margin
and fees. For products in a shared strategy, edit funding on the strategy
itself. **Trade** contains **Record transaction** and **Roll contracts**.
**Back to position** returns to the selected view.
Closed expiries remain in **Contract history**. The **Contract accounting
and price sources** table includes **Contract terms** in its CSV.
The Eurex date indicates when the catalogue entry was checked. The
app checks the saved source, date and contract terms before showing it.
Manual and unverified specifications stay separate. **Price date** is the
business date of the selected price. **Quote time** and **Retrieved or entered**
can differ. A blank time means that the app lacks that evidence.

The holdings list keeps
its capital-value columns; futures exposure is available in the popup and the
Overview **Market exposure** view. Switching between market exposure and capital
allocation changes the chart and category summary; the positions list always
keeps actual investment values and capital percentages. A roll retains the investment's name,
initial capital and cumulative performance. Separate investments can use the same
account. Each keeps its own capital allocation until you combine investments.

For older investments, **Edit investment allocation** changes the total
allocated principal, excluding gains and losses. Once a strategy is saved,
use **Edit strategy** to record funding changes. **Return on initial capital**
in product details keeps the original capital as its denominator. Use
**Performance** to account for the timing of later funding. Record actual
deposits and withdrawals separately. A negative unallocated balance after
a withdrawal indicates an allocation shortfall to reconcile.

Existing journals retain their original account and contract records without
automatic allocation. Choose **Group an existing contract history as an
investment** to supply a name and capital at the recorded start. Explicitly linked
rolls join the same investment. For an already-open snapshot, its opening cash
already includes earlier settlements; performance before the snapshot stays
unknown. EUR, USD and GBP amounts are converted at current reporting FX. These
investment gains do not reconstruct historical FX gains on allocated capital.

## Manage a futures strategy

Open **Futures → Positions & transactions** and choose a **Futures strategy**.
A single investment already has a strategy. **Edit strategy** lets you change
the strategy name, capital category or funding. Review the change and choose
**Save strategy**. The product label, expiry, clearing basis and contract rules
stay attached to the investment. With a complete trade history, the original
capital and first recorded trade establish the start automatically. This also
works for older investments if the original capital and dated changes reconcile
to the current principal. No additional deposit or journal edit is needed.

When grouping an existing trade history, check the suggested first trade date.
For a snapshot or an uncertain opening, use **Set strategy start** to confirm
the first reliable closing balance. Returns before that close stay unknown.

Use **Add product** for a new trade or position snapshot backed by the same
account and settlement currency. The new investment uses the existing pool
with no additional principal. To permit an optional product for a plan without
recording a position, use **Rebalance → Targets → Futures targets → Contracts**.
One strategy can contain both fixed and optimizer-managed products.

**Performance** calculates gain, cumulative TWR and annualized XIRR from dated
funding and valuations for one or more investments. **Transactions** shows
funding alongside the products' recorded events. A change to an allocation
uses existing account cash. Record an actual deposit or withdrawal separately.

## Share capital across products

Under **Futures → Positions & transactions**, select an independently funded strategy and
choose **Combine investments** to group previously recorded investments. Choose other investments in the same broker
account and settlement currency, a strategy name, its start and a capital
category if available. Use a start at or after the last member allocation.
Review the combined principal and save. This groups existing allocations without
posting cash. If a new product uses cash already assigned to another investment,
choose **Share capital with** on the opening form or enter zero additional
initial capital before grouping.

In **Overview → Positions** and the **Positions** list, the strategy holds the
combined capital value. Use the arrow to see product quantities and gains.
The **Positions** tab also shows exposure. Open the strategy name for its comparison or open a product for its
contracts, transactions and rolls. **Market exposure** retains the products'
own categories. Independent investments at the same broker can stay separate.

**Edit strategy** changes the shared allocation. A positive funding change uses
unallocated account cash. A negative change returns attributed cash to the
account. Record a real deposit or withdrawal separately. This does not change
the broker's margin requirements or release any reserved collateral.

Use **Correct funding** to replace a dated amount, including zero to cancel
an entry. The original amount remains in the journal. **Move capital between
strategies** records paired funding changes within the same account and currency.
Reverse a transfer with a transfer in the opposite direction.

**Separate positions** lets you distribute remaining principal back to the
members. Their individual recorded gains stay with them. Allocations must be
nonnegative and total the strategy principal. If you have withdrawn more than
the original principal from settled profits, restore nonnegative principal
before separating. Find earlier comparisons under **Previous strategies**.

### Compare products

The strategy's headline gain combines the recorded product histories, including
earlier trading before grouping. Open a product row to inspect its investment and use the back button to return.
**Performance** opens on **All**. Choose a period to update gain and TWR
automatically. The dates above the results show the actual closes used. A
preset uses the latest supported close covering the current holdings and
funding. If its opening date lacks a close, it uses the first available one
in the period. Select **Custom** for exact dates. Missing evidence on a date
you choose leaves affected returns unavailable.

**Since first trade** starts with the capital immediately before the opening
trade and includes the first day's gains, losses and fees. A settlement
transfers an existing result to cash and counts once. Under **Custom**, turn
off **Since first trade** to compare two closing balances. Strategies formed
by combining existing investments start at the agreed closing balance.
A single trading day supports gain and TWR.
XIRR requires at least two distinct dates.
The comparison uses dated closing FX in the reporting currency. Switch to
settlement currency to see native figures. FX on shared principal is separate.
**Compare by → Expiry** includes closed contracts active in the period.
Inflows enter at the start of the day and withdrawals leave at the end.
Cumulative TWR links periods between funding changes. Annualized XIRR reflects
the timing of all amounts invested since inception through the selected close. Each product's contribution in percentage
points includes the growth accumulated before each period.

**P&L / target** divides each product's period gain by its average hypothetical
target collateral on active calendar days. Use the target rate effective on each day or an explicit constant
scenario rate. Both use gross held notional. Gaps before the first dated rate
remain unknown in the historical comparison. The calculation uses each day's peak concurrent amount at opening
marks plus execution prices for added units. A linked roll replaces its earlier
leg. Changing the comparison rate leaves balances and actual returns unchanged.
Missing marks can prevent a daily average or TWR even when the period gain is
known. Cross-currency costs or a snapshot introduced after the opening can
limit the comparison. Use recorded closing prices or settlements for the
affected expiries. Today's indicative quote cannot establish a past close.

## Strategy collateral

**Rebalance → Targets → Futures targets → Collateral → Collateral policy history**
lists the minimum, target and upper rates by effective date. Saving an existing
date replaces that version. A later date preserves earlier rates. The dated
target feeds the historical **P&L / target** comparison. Changing it leaves
actual cash, TWR and XIRR unchanged.

**Futures → Collateral → Strategy coverage** groups contracts by managed strategy and account.
**Current holdings** uses open quantities. **After trades** appears when the target differs
and includes estimated trading fees. Each contract row shows its expiry, signed quantities,
change and gross notional in settlement currency. Open a row for the investment and
its contract history. A **Planning only** row opens its sizing assumptions.
Strategies sharing an account draw on the same release capacity in funding order.

**Cash collateral** is the allocated cash after pending debits and open losses.
**Maintenance buffer** subtracts estimated overnight maintenance for the contracts
currently held. Negative values show a shortfall. A missing rate for any open
contract makes the estimate unavailable. The buffer excludes account offsets.
**Releasable** shows how much could be moved out before applying release rules.
**Planned release** uses the saved contract quantities and funding settings.
With **Excess cash → Keep** or funding turned off, it stays at zero even when cash is available.
Open **Funding settings** to change the rule. A different contract allocation in the plan can change the release.

**Account margin** shows pledges and requirements across the account. It opens first when no strategy targets are active.
The minimum, target and upper threshold use absolute contract quantities times
price and multiplier, summed across expiries. Opposite directions add. Pending receipts
and unposted gains remain unavailable. A pledge can count toward coverage
while restricting release. Missing margins can block a recommendation even
when the policy gaps are known.

For example, at 20%, 25% and 30% of €80,000, €14,000 needs €2,000 to reach
minimum and €6,000 to reach target. With €26,000 the excess over the upper
limit is €2,000 and restoring target would release €6,000 before restrictions.
Automatic release requires matching quantities, settled payments and room above
the account floors. The upper trigger is strict. A release shown **After trades**
is conditional. A fully closed strategy requires manual review. Keep cash by
default or enable a release rule under [Rebalance → Targets → Funding](rebalance.md#plan-a-contribution-with-futures).
Combined contributions require matching reporting and settlement currency.
Changing a funding allocation leaves bank cash and pledges unchanged.

## Account history

Recorded opening balances, contracts, trades, rolls, cash movements, income, fees
and taxes determine account history, including closed contracts. There is no
separate account-history confirmation. Earlier activity before an opening
snapshot remains unknown. Missing settlement prices and transaction amounts are
checked separately; downloading prices does not settle cash or change transactions.

## Roll from position details

Open a futures investment and choose **Trade → Roll contracts**. Select the current
contract, roll date and number of contracts. Under **Close the current contract**,
enter its executed closing price. Under **Open the new maturity**, enter the exact
later maturity and its executed opening price. Enter the total roll fees once.
Leave **Closing fees** blank to share the total equally between the two expiries.
Any odd cent goes to the closing leg. If your broker gives separate amounts,
enter the closing charge and the remainder goes to the opening leg.
Contract history and performance also split earlier combined fees from this
roll form when the original group is intact. The original journal stays unchanged.
Separate broker charges and corrected entries keep their recorded attribution.

**Review roll** shows both contract legs and resulting account cash. **Save roll**
records both legs together. The same signed quantity opens in the new maturity;
a partial roll leaves the remaining contracts in the old one. The price difference
between expiries establishes the new basis, not an immediate profit. Investment
identity, capital allocation and cumulative performance are retained. This records
executed transactions; it does not send orders to a broker.

Use **Trade → Record transaction** in the popup for settlements, increases,
reductions, closes, fees and optional manually recorded tax payments. Account-wide cash, financing,
collateral and corrections remain available under **Futures**.

## P&L and settlement history

The headline **Net P&L** remains the investment's cumulative gain across open
and closed contracts, after attributed fees, interest and manually entered taxes.
The gain shown in Overview and Positions uses this same figure. **Return** divides
it by fixed initial allocated capital; it is not a return on contract notional or
current margin. With zero initial capital, gain is available but return is not.

The **Details** tab expands on the figures beneath Net P&L.

- **Unrealized P&L**: entry-to-current-mark trading P&L for quantities still held,
  including their daily settlements. Recording a settlement does not reset it.
- **Realized P&L**: entry-to-exit trading P&L for closed quantities, matched FIFO.
  Partial closes realize only the closed lots. Final settlement closes all lots.
  A roll realizes the old contract and starts the new one at its execution price.

Both figures exclude costs. **Details** shows their net fees, interest and
entered-tax adjustment to reconcile to Net P&L. These are performance labels, not
tax calculations. Daily cash settlement is a separate accounting dimension:
settlement and later receipt of pending cash never add to total gain a second time.
Reporting amounts use current FX; snapshots measure from the recorded snapshot
basis, with earlier performance unknown.

Choose **Settlements** to see every effective daily/final settlement across the
investment's contract history: date, expiry, signed quantity at settlement, price,
**Settlement P&L**, currency and cash status. Expand **Posting details** for the
value date, actual posting date, source and notes.
Corrections update this effective view while the original journal facts remain
preserved. Closing trades contribute to realized P&L but are not daily settlements.
Available daily settlement prices automatically create dated settlement entries
for eligible recorded positions. Their source and automatic origin remain visible
in **Posting details**. Other valuation marks do not create settlement transactions.

### Automatic history archive and comparisons

While the normal app is open, eligible contracts collect available daily settlement
history in the background. Startup fills missing dates within the previous 31
calendar days; a daily refresh rechecks the most recent week for source revisions.
Collection begins checking today at the published settlement reference time
(17:30 Europe/Berlin for the curated products). This is not a promised publication
time: the source must actually publish the requested daily settlement. Pending
publication retries every 15 minutes during the first two hours, then hourly for
recent dates; older gaps retry daily. History checks distinguish awaiting
publication, unavailable history and failed requests. Active contracts and recently closed or
rolled legs are eligible. Weekends and final-settlement dates are excluded;
source holidays or unavailable historical records remain visible gaps. Accepted
daily prices can update dated valuation immediately. Cash posting waits until
the business date has ended in Europe/Berlin, without another 24-hour delay.
Eligible archived prices are also applied at startup. The journal dates cash to
the settlement business date, after that day’s recorded trades, and updates the
clearing basis once. The same ledger
calculation updates investment P&L and value without counting the cash gain twice.
No fees, taxes or final-settlement transactions are inferred.

Saved observations survive cache clearing and closing or rolling the position.
Existing exact-contract settlement caches migrate into the archive. Source
revisions preserve the accepted price and both versions; they never rewrite
existing transactions. Manually corrected or voided settlement dates are not
recreated. Snapshot dates and periods already covered by a later cash balance or
reconciliation are skipped to avoid duplicating included gains. The notification bell
flags source changes, recorded-price differences and unavailable downloads.

Open **Settlements → History checks** in position details, or **Futures → Settlement
history** for all contract histories. **Check source history** compares any selected
period of up to 31 days against newly retrieved observations. The table compares
archived, retrieved and recorded prices. **Use retrieved price in archive** accepts
a source revision into the archive only; correcting an account transaction remains
a separate reviewed action. Observation versions retain source and retrieval time.
Free historical coverage is incomplete, so unavailable dates still require verified
manual records. Collection does not run while the app is closed.

### Retrieve missed daily settlements

Open the investment’s **Settlements → Retrieve settlements**. Select the exact
contract and a range of up to 31 calendar days ending before today, then retrieve.
The app uses free Eurex prices and displays each weekday as available, unavailable,
already recorded or ineligible. Weekend dates are skipped; missing weekdays are
not assumed to be exchange holidays. Availability varies by contract and date;
this is not a complete long-term historical archive.

Select available dates to record, inspect each day’s quantity and settlement P&L,
then choose **Review settlements → Save settlements** if they have not already
been applied automatically. Existing entries are skipped. This manual backfill
posts selected daily settlements after that day’s recorded trades, with cash
posted on the business date. For different cash value
dates, use **Record transaction** instead. Final/expiry-day settlements stay manual.

Backfill uses historical quantities, including partial closes and contract rolls,
and skips existing daily/final settlements. An opening snapshot already includes
its clearing date and earlier settlements; those dates cannot be posted again.
Gaps before a later opening cash balance, or on/before a cash reconciliation,
require manual reconciliation because the recorded cash may already include them.
The original journal entries and sources remain preserved.

To reconstruct a trade opened last week, record its actual opening date and fill,
with account cash from that date before the trade’s fees and later settlements.
Then retrieve and review the missing days. If using today’s cash and clearing
basis instead, record an **Already-open position snapshot**; earlier performance
cannot be recovered merely by downloading past market prices.

## Cash, settlement and exposure

The account journal distinguishes wealth from contractual exposure:

```text
open-contract unsettled P&L = sum of signed lot quantities × multiplier × (mark − clearing basis)
signed futures exposure = signed open contracts × multiplier × mark
net equity = ordinary assets + account cash + unsettled claims − explicit loans
```

Amounts are recorded in their native currencies and translated for reporting.
Futures notional is never added to wealth or deducted as a purchase price.
Changing reporting currency does not rewrite native transactions. Foreign cash,
claims and debt can change reporting value with FX; FX does not create a gain
on the full futures notional by itself. Missing valuations or FX remain unknown.

Under **Futures → Positions & transactions**, record settlements, signed increases
or reductions, full closes, rolls, final settlement, fees and optional tax
payments/withholding. Reductions match recorded lots FIFO for application P&L
attribution; this is not tax-lot accounting. A roll closes one expiry and opens
another. Its price gap establishes the new clearing basis rather than generating
an immediate gain or loss. Closing a contract retains the account's cash.

A settlement posting moves the price change since the clearing basis into cash
and resets that basis. A later mark therefore adds only the subsequent unsettled
change. When the cash value date is later, the journal retains a receivable or
payable until **Receive pending cash** records its payment. Transfers can also
remain in transit. Passing the value date alone does not post a receipt.

Fees and manually entered taxes reduce wealth once, either through cash or an
outstanding payable. Tax records are optional amounts entered by the user: the
app does not calculate taxes, infer a jurisdiction or give tax advice. Recorded
transactions can be reversed while retaining their original facts; dependent
entries may need correction first.

Under **Positions & transactions → Recorded transactions**, filter by account,
investment/contract, action or date. The journal shows readable names, applicable
amounts, quantities, prices and correction status. A dated claim is distinct from
a received cash payment. Internal identifiers and source details are under
**Entry provenance**.

Select a transaction row (or focus it and press **Enter**). Choose **Correct entry** to edit prefilled facts, compare
the original and replacement, and choose **Review correction → Save correction**.
The replacement cancels the original's accounting effect and supplies corrected
facts in one revision-checked write; both records remain in history. Changed
inputs or a concurrently updated journal require another review. **Cancel
correction** discards the draft. **Back to transactions** returns to the filtered journal. **Reverse only** explicitly removes an entry's
effect without a replacement. Invalid dependent histories block saving and show
later entries to review. Linked rolls and collateral entries direct you to their
source workflows rather than allowing partial edits.

For example, with invented values: €20,000 cash, two contracts at 1,000 points,
€10 per point and €8 fees leave €19,992 cash. A mark of 1,010 creates €200
unsettled P&L, so equity is €20,192. Posting that settlement leaves €20,192 cash
and zero unsettled P&L at 1,010. Reserving €4,000 as collateral does not change
any of those wealth totals.

## Marks and free data

While the normal app is open, held curated contracts refresh from the free,
15-minute-delayed quote service behind Eurex's public product pages. Refreshes
run every five minutes during the weekday trading window and hourly outside it.
The same schedule applies when the feed supplies a price without trade volume.
Connection failures and invalid responses trigger retries after 5, 15 and then
60 minutes. Quote failure notifications cover open contracts only.
**Refresh prices** retries now.
Collection does not run while the app is closed.

A timestamped exact-contract price changes unsettled P&L, investment capital
value and signed exposure. A valuation update never posts cash or changes the clearing basis.
When the corresponding daily settlement posts, settled and unsettled amounts
change location without creating a second gain. A newer market quote remains
selected when an earlier settlement arrives late.

The lookup covers selected Eurex equity index futures, including MSCI World,
DAX, EURO STOXX 50, FTSE 100 and [STOXX Europe 600 (FXXP)](https://www.eurex.com/ex-en/markets/idx/stx/stoxx-europe-600/products/STOXX-Europe-600-Index-Futures-41978).
The catalog uses product specifications and the [Eurex MSCI workbook](https://www.eurex.com/resource/blob/140534/c11ebe28386d05c6ac9a32ed7521d3d1/data/msci-specs-vendor-codes.xlsx).
Chart references and trading schedules have separate coverage. Each request verifies the product, monthly series,
canonical expiry, currency and multiplier. MSCI quote-feed maturity labels use a
different date from the statistics listing; the adapter verifies their unique
monthly series without altering the recorded contract expiry. It never substitutes
an index, ETF, daily contract or nearby maturity.

The app treats a delayed price as a trade only when both the latest trade and
the session have positive volume. Otherwise it can use a validated price as an
estimate for that exact maturity.

- **Provisional settlement** means both price and timestamp match the contract
  feed’s settlement fields. A trade after the settlement reference time takes
  precedence even if the feed published the provisional price later.
- **Indicative** means the feed supplied a timestamped price without verified
  volume or a matching settlement. A newer trade supersedes it.

The official daily settlement replaces estimates for that business date, even
when the confirmed price differs. A verified trade after the reference time
still determines current value. Only confirmed settlements enter the automatic
settlement archive and posting process. Existing transactions stay intact.
The feed can lag or be unavailable. The app retains the original timestamps.

Routine delayed quotes show no age label; their source time and delay remain in
the value/P&L help. Settlement and market-closed details use a small **ⓘ** beside
the position name; click it or use the keyboard to see the date and market status.
Technical source details remain in the position view. Other affected
values retain **Stale**, **Manual**, **Recorded**, **Revised**, or **No price** labels. Conflicting prices at the
same quote time retain the first observation and show **Revised** until a newer
quote or manual mark resolves valuation. Quotes become stale after 30 minutes
of scheduled trading time: closed overnight hours, weekends and published exchange
holidays do not age a recent closing quote. While the market is closed, the latest
available trade from its latest completed session uses compact **Market closed**
details instead of a stale warning, even if the last trade preceded the close by
more than 30 minutes. Its timestamp remains available; it is not presented as an
official closing price. Quotes from an earlier session, conflicting prices and
failed refreshes retain their qualifications. The trading-age rule resumes at reopening.
The latest session's official settlement shows **Market closed** in its details
until trading reopens. Manual marks and execution-price fallbacks keep their labels.

The exemption uses the curated Eurex product schedules and published 2026–2030
common holidays (FTSE 100-specific closures are verified for 2026 only). Currency
payment holidays are not exchange closures. Unknown schedules and expiry days
fall back to the strict wall-clock rule. See the
[Eurex calendar](https://www.eurex.com/ex-en/trade/trading-calendar/holiday-regulations).
Date-only marks and recorded prices always disclose their business date.
Gains stay green and losses stay red even when a futures price is dated.
Check the valuation label for price freshness. Portfolio and category summaries
indicate affected futures. Closed contract legs
do not make an open investment stale. Expand a row's freshness label, or open its
help, for source time, retrieval time, declared delay and any refresh failure.
Downloading the same observation again never makes its price time newer.
Freshness labels update in place as time passes. Background
checks leave the selected view and open position dialog intact. New prices and
settlements update portfolio amounts after the dialog closes; its displayed
observation continues to age while it is open. Source failures and recovery
update in Notifications without refreshing the page.

**Futures → Marks & FX** keeps manual marks and FX separate from transactions.
Fetch an exact-contract settlement or save a dated manual mark and source.
**Save mark only** changes valuation; it does not post settlement cash. A verified
newer automatic quote may supersede a manual mark, while an ambiguous same-day
comparison keeps the valid manual mark. Manual records remain preserved.

Automatic quote history and collection status are private workspace files,
separate from manual observations, settlement archives and account transactions.
Failures retain earlier observations. Source revisions preserve history and never
silently correct account postings. Free settlement history is incomplete; verified
manual records remain available for gaps and unsupported contracts.

## Market history in position details

**Chart** is the default view in the futures popup. It uses the same
chart, period controls, background loading, cache and retry behavior as ordinary
holdings. This shows market context, separate from your recorded settlements,
contract valuation and personal P&L.

The curated references are:

| Contract | Chart reference | Convention / units |
| --- | --- | --- |
| FDAX, FDXM, FDXS | DAX (`^GDAXI`) | Gross total return; index points, EUR index |
| FESX | EURO STOXX 50 (`^STOXX50E`) | Price return; index points, EUR index |
| FTUK | FTSE 100 (`^FTSE`) | Price return; index points, GBP index |
| FMWN | MSCI World ETF proxy (`EUNL.DE`) | ETF closing price in EUR |
| FMWO | MSCI World ETF proxy (`IWDA.L`) | ETF closing price in USD |
| FMWB | MSCI World ETF proxy (`SWDA.L`) | ETF closing price in GBP |

World contracts use the [iShares Core MSCI World UCITS ETF](https://www.ishares.com/uk/individual/en/products/251882/ishares-msci-world-ucits-etf-acc-fund)
via Yahoo Finance. Exchange prices can diverge from index levels because of
fees, trading hours and tracking differences. The chart supports native and
reporting currencies with historical FX conversion. This comparison has no
effect on settlements, alerts, risk or strategy performance.

The other index charts retain native index points and display their currency
and return convention.

If an index refresh fails, the chart warns you and identifies the last saved
date when available. Strategy performance
uses the recorded contract prices, settlements and funding independently.

Automatic mapping requires a recognized Eurex product, matching currency and
return convention. A custom or unmatched contract has no inferred reference.
For these contracts, **Chart reference** lets you choose a comparison for
the current session. The subtitle labels it **Unverified comparison**.
This selection does not change the saved contract, look-through proxy, risk inputs
or account records. Rolls of the same
product share a reference. **Contract market** appears above the chart when
there are multiple markets. Use the help icon beside the index name to see
the source, retrieval time, available coverage and what the chart measures.

Charts do not represent futures prices, carry, contract quantities, leverage,
roll costs or personal returns. Unavailable history stays unavailable; stale
cached history is labelled and can be retried. Unexpected source currencies
withhold the reference chart rather than relabelling prices.

## Margin accounts and collateral

For an account without a futures position, open **Positions → More actions →
Accounts & futures**, then **Cash & financing → Create account**. This opens the
same account workflow without requiring a placeholder contract.
It offers the same **Existing balance** and **Newly funded account** choices.
The latter requires a **Funding date** no later than the balance date and a
positive external **Initial contribution**; a snapshot alone does not prove zero
before inception.

Open a cash, loan or pending-cash row in Overview or Positions to see its account
in **Futures → Cash & financing**. The account opens with its balances and no
transaction selected. Use **Cash action** to record a change or **Back** to
return to the originating view. **Positions → More actions → Accounts & futures** also opens
this workspace once an account exists.

**Cash & financing** records opening balances, reconciliations, deposits,
withdrawals, transfers, actual currency-conversion legs, existing loans,
borrowing, repayment and interest. A reconciliation records the difference needed
to reach the entered balance on its selected date; later cash movements remain
intact. It is not classified as a futures gain. Negative
cash is a signed cash balance, not an automatically duplicated loan. Record a
separate loan only when it is a separate obligation. Borrowing increases cash and
debt equally; principal repayment decreases both. Interest is a separate expense.
Ordinary security purchases and sales do not acquire transaction bookkeeping
through this account workflow.

New deposits and withdrawals are explicit cash flows, so they do not prevent
retrieval of earlier missing settlements. Older untyped cash adjustments retain
their original records and are conservatively treated as reconciliations when
checking settlement eligibility.

### Contract estimates

Open **Futures → Collateral → Contract margins** for all open positions, or
**Contract history** inside one product. The table shows initial and maintenance
estimates per contract and for the absolute number held, in settlement currency.
The app matches the [IBKR overnight table](https://www.interactivebrokers.ie/en/trading/margin-futures-fops.php?ex=eu&hm=eu&pm=0&rgt=0&rsk=1&rst=040404040404040104)
by exchange, trading class, currency and direction after checking the product
specification. The public rates apply to a product across its maturities.
A dash means no verified estimate. The totals ignore offsets across positions.

The first live view requests the public table in the background without sending
holdings. Views share a snapshot for an hour. **Refresh margins** requests a new
one. The timestamp shows retrieval time. A failed refresh or a snapshot older
than 24 hours marks the display stale and disables copying into the planner.
An offline workspace can show a supplied snapshot.

In **Rebalance → Targets → Futures targets**, open a contract and choose
**Use initial margin**. Where both directions are relevant, **Use higher initial margin**
takes the larger estimate. You can edit the amount before saving. Later refreshes
leave the saved planning assumption alone. Maintenance is a separate comparison.

### Recorded account requirements

To read whole-account figures from IBKR, sign in to the local
[Client Portal Gateway](https://www.interactivebrokers.com/docs/web-api/v1/endpoints/introduction)
on HTTPS port 5000. Use a certificate trusted for localhost. If needed, set
`IBKR_GATEWAY_CA` to a PEM file for your issuing authority before launching the app.
Under **Collateral → Account margin**, choose the destination account, then
**Collateral action → Import IBKR margin → Load IBKR accounts**. Select the source
account, fetch the summary and check the timestamp and currency. Review and save
to replace a single compatible account total. Resolve conflicting requirements
before importing. Only the amounts, currency, date and source timestamp are saved
with the local account. The app never asks for broker credentials or submits orders.
You can also use **Record margin requirement** to enter totals manually.

Under **Collateral → Account margin**, link an existing security holding to its owning account,
reserve shares/units or native cash, and enter a haircut. Security reservations
retain fractional quantities and cannot exceed the units owned. Their eligibility
uses current valuation after the haircut. The security itself remains an ordinary
asset counted once; a reservation is not another holding or an expense.

Enter dated initial and maintenance requirements in their currencies. Coverage
compares the explicitly pledged assets with those entered requirements; it is
not broker buying power or a prediction of a margin call. Foreign collateral can
support declared coverage after conversion and haircut, but does not automatically
supply settlement-currency cash. Pending transfers and payments are displayed
separately. Missing valuation/FX withholds unsupported coverage totals.

**Adopt existing liability** moves a legacy EUR liability into the account
journal as existing debt, with no cash deposit. Its original settings remain
preserved and are excluded from duplicate portfolio totals. Adopt remaining
legacy liabilities before switching their workspace to non-EUR reporting.

## Exposure, risk and planning

The ordinary planner uses saved capital targets. The combined futures preview
applies these weights after deducting the desired reserve. Exposure targets specify their
basis, category composition and overall multiple. Futures contribute signed
notional; gross exposure is calculated before long/short netting. An explicitly
linked ETF can approximate underlying index holdings, with unresolved weights
kept visible rather than renormalized away. Category filters do not replace the
whole-portfolio net-equity denominator for portfolio impact.
Risk analytics additionally shows standalone subset beta and volatility using
the selected investment's funded capital. Ordinary selected holdings normalize
their covered net values; futures use selected backing capital with unsettled
claims counted once. A bare contract without backing capital still has a
portfolio beta contribution, but no standalone capital-based risk estimate.

Documented fund factors describe approximate current leveraged/inverse ETF
exposure. They create neither shareholder debt nor additional wealth. Risk uses
the fund's own return history without applying its embedded leverage again.
Futures risk uses a compatible native-currency history and translates native
variation; cash and claims retain their separate FX risk. Available proxy coverage
is narrower than contract-entry coverage. Incomplete compatible history excludes
that position and shows a labelled estimate for covered holdings with the same
whole-portfolio net-equity denominator. Exclusions are shown beside the estimate;
another index is never silently substituted. Missing positions can increase or
decrease actual risk, so this is not a complete portfolio-risk estimate.

The account-only exposure planner requires permitted positions, integer limits, categories,
initial-margin assumptions and fees. Funding is checked separately by account and
currency. Unsettled losses and pending debits reserve cash; unposted gains and
pending receipts are unavailable. Recorded account totals remain a fixed
requirement floor; other open positions in a planned account need their own
declared margin coverage. The planner shows remaining gaps or infeasibility and does not
transfer funds, convert currencies, borrow or execute trades. Funded holdings
continue to use the capital planner.

## Studies in the normal workspace

With an open investment, **Futures → Studies** starts on **Collateral stress test**.
Choose an investment or shared strategy and change **Market move**. Try a 10% drop,
then adjust **Extra cash** to see how much it takes to close a projected shortfall.
Each open maturity moves by the same percentage. A short position gains when
the price falls. Both cash figures assume a single settlement, using current
marks for the baseline and shocked marks for the scenario. Pending debits reduce
cash. Pending receipts stay excluded. Only the scenario includes extra cash.

The minimum and target use the saved percentages and shocked gross notional.
Estimated maintenance holds today's overnight rates constant and needs a rate
for every open maturity. A negative buffer is a scenario shortfall. Account
offsets, collateral haircuts and forced liquidation are outside this calculation.

For a simulated path, historical replay or comparison of funding policies, choose
**Advanced studies**. This opens directly if there is no open investment.
Select **Try example** for an editable synthetic comparison. Choose **Run study**
to compare no transfers with a delayed bank top-up on the same simulated paths.
Change **Bank reserve** or edit **Funding policies** to try another trigger,
target or delay. Resetting the example restores the invented inputs.

For your own scenario, select a strategy or investment and check **Study position**.
The study models **one contract maturity** at a time. With one open maturity,
broker cash starts at the strategy's attributed cash after settling open P&L at
the displayed mark and deducting pending debits. With several open maturities,
the table shows all holdings and the strategy cash is for reference only. Enter
the amount you want to test for the selected contract. Other positions, account
margin offsets and account-wide pledges are excluded.

The recorded quantity, mark and available margin inputs appear alongside the
editable scenario. Position margin totals are divided by the absolute number
of contracts. Otherwise a matching overnight estimate for the held direction
can supply both margins, or the plan can supply initial margin alone. Check
the date and direction before using those values. Fill in missing assumptions
and review any saved overrides. Use **Manual contract** for a separate experiment.

Bank reserves start at zero. The suggested top-up uses the saved minimum and
target percentages of the selected holding's gross notional when available.
Otherwise it restores starting broker cash when the balance falls below 90%
of that amount. These are editable scenario rules. Clearing the Transfers checkbox
keeps the row as a comparison without transfers. **Cash, collateral and currency**
contains other currencies, FX, haircuts, noncash collateral and interest rates.
Keep each asset in just one place. Running a study never changes holdings or
account transactions.

**Liquidation** shows the share of paths with a forced close. **Opening failed**
shows the share of paths where entry requirements prevented opening. **Worst shortfall**
is the largest single cash deposit needed to satisfy both margin and settlement
cash at an opening, maintenance or roll check, converted at that observation's FX.
The largest unfunded transfer is separate under **Policy components**.
Ending wealth includes bank cash, broker cash, transfers in transit and dedicated
noncash collateral. Switch policies under **Sample path** to inspect the same
first path. **Path accounting details** lists the individual checks below the chart.

Choose **Study mode**, then **Run study**. The mode determines
which dates, assumptions and historical inputs are shown. Monte Carlo studies
use growth, volatility and a path count. Rolling Monte Carlo also needs a roll
calendar. **Historical settlements** uses observed contract prices and recorded
rolls. **Historical proxy reconstruction** and **Funding policy cohorts** share
identified proxy levels and dated FX. Cohort window, spacing and the optional
volatility filter appear in **Funding policy cohorts**.

Switching modes retains your drafts. To keep an alternative separate, choose
**New scenario** and enter a unique name. **Save study settings** keeps those
inputs for your next session. If an older scenario contains historical prices saved
while in a Monte Carlo mode, check their source before choosing **Use previously
saved observations** in the intended historical mode. Changing assumptions used
by a result requires another run. Policy components and path accounting appear
below the comparison. In the legacy sandbox, reserve and candidate controls sit
beside funding study results. A retained result is marked stale when its inputs change.

Historical modes require dated observations and identified sources. Free proxy
and dated FX downloads are available, but downloading an ETF does not establish
that it matches a contract's underlying index, currency or price/net/gross-return
convention. An incompatible proxy cannot silently substitute for the index.
Effective carry is an explicit reconstruction assumption, not a second cash
financing charge applied to observed futures prices.

The proxy loader requests rates for the contract and listing currencies and
any currencies used by cash, collateral or payments. It leaves unused FX
columns blank. If you activate another currency, load the history again or
enter its rate for every price date. Missing rates are never carried forward.
The **Price and FX inputs** note and the exported tables identify the imported
sources used for that run. Refreshing the draft leaves an existing comparison
attached to its original sources. Editing a rate removes its imported credit.
Changing prices or dates requires a new price source and another identity check.

Funding policies use finite reserves, ordered source currencies, target amounts
or maintenance buffers, optional notional scaling, resets, transfer delays and
re-entry. Conversion occurs at dispatch; converted funds acquire the destination
currency's FX exposure while in transit. The maintenance/liquidity check precedes
transfer arrival, so an arrival cannot retroactively prevent a close. The
normal-workspace model closes strictly below maintenance, or beyond the explicitly
allowed settlement-currency debit. Equality with maintenance alone does not close
the position. Foreign collateral does not automatically pay variation margin.
Endpoint positions close without re-entry; losses and deficits are not clipped
to zero. Optional excess withdrawals use the declared delay and costs.

Forward FX uses the supplied constant rates; no stochastic FX calibration is
implied. Historical funding cohorts translate observation dates to the scenario
start and rebase historical FX movements to opening FX. Credit/debit rates and
optional dated overrides remain explicit assumptions. Free bank-rate references
can populate bank yield; they do not determine broker financing charges.

Policy comparisons use matching paths and opening reserves, with event tables
and reconciliation of market P&L, FX, interest, costs and entered payments.
Cash/index benchmarks use the same starting reporting capital; the index stays
long and invested after futures exit. Those benchmarks exclude the futures fee
and manual-tax schedule. Settlement-only paths do not manufacture a total-return
index benchmark. Overlapping historical cohorts are dependent observations,
not independent forecast probabilities. These are close-to-close scenarios,
not intraday liquidation or broker-account reconstructions.

Save named study settings explicitly. Calculation results remain session data;
changing inputs invalidates the displayed result. Data provenance, proxy
qualifications and uncovered periods remain part of interpreting a study.

## Legacy EUR sandbox

Earlier FMWN experiments remain separate from actual accounts. Their saved
simulations are not automatically promoted into executed trades. To create an
independent legacy sandbox, stop the source portfolio and choose a new destination:

```sh
uv run portfolio-app --data-dir /path/to/portfolio --fork-futures /path/to/new-sandbox
```

The source is preserved; the copy contains a simulated FMWN position. Existing
sandboxes open with `--data-dir`. Review dated prices, funding and assumptions.
The legacy views retain **Funding policies**, **Stress & history** and
**Investment outcomes**, with the saved mock editor separate from study inputs.
In **Funding policies** and **Stress & history → Funding replay**, choose the
**Baseline policy** beside the amount. **Broker cash target** sets the total desired broker balance.
**Loss buffer above maintenance** adds the amount to current maintenance margin.
Initial margin and opening costs can require a higher opening balance.

For an instantaneous shock, choose **Stress & history → Price scenarios**.
Move the slider to change the futures price. **Global market** also exposes the
assumed sensitivities of the funded holdings and the future. Choose **Save mock
position** to retain beta or position edits. **Mock position** lets you check the contracts, entry price and current mark used in the scenario.
Beside the results, **Scenario values** shows other moves, **Starting portfolio**
shows the valuation before the shock, and **Collateral assumptions** sets the
starting cash, margin multiplier and price-scaling rule. These three inputs also
apply to the other sandbox studies. **Save collateral assumptions** persists
them for the next session. Recorded debt stays fixed during the shock.

The legacy funded-strategy formula remains reference capital plus net funding
plus closed/current contract P&L less fees. Reference capital stays fixed;
funding changes wealth rather than gain. Daily MTM shows observed settlements for
the current contract at constant quantity and cannot reconstruct all historical
fills or cash postings. Legacy comparisons retain their EUR proxy, quarterly roll
and ECB/manual-financing conventions. Their funding studies retain the historical
maintenance-before-receipt ordering and do not become actual account history.

Legacy sandbox integration remains EUR-only. When actual journal accounts are
present, the sandbox stays a separate simulation rather than an extra actual
portfolio position. Keep its simulation capital out of the real account journal.

All account records, observations, legacy settings and study settings are private
workspace data. See [Storage, privacy and recovery](storage.md) for backup and
revision protection.

# Release and upgrade notes {#releases}

## Multiple portfolios, transaction history and futures planning in 0.5.0 {#version-050}

- **[Manage portfolios](storage.md#portfolios)** from the header. Create an empty portfolio or duplicate one to try a different plan. Rename, archive or delete portfolios from **Actions**. Save edits before switching. All tabs in the same running app share the active portfolio.
- **[Transactions](positions.md#transaction-history)** lets you enter several historical trades with **Save and add another**, then review them together. A trade after a confirmed holding date normally updates the holding directly. Choose **Record as existing history** when the trade is already reflected in your balance. For a spreadsheet, use **Import → Transaction CSV**. Existing saved purchase batches remain available.
- **Review against portfolio** now compares the full holding’s quantity, remaining cost basis and average unit cost across CSV, PDF and manual entry. Check estimate notes and expand **Purchased units only** for a separate breakdown when the quantities differ.
- In **[Vorabpauschale](taxes.md)**, check the detected distribution policy for the selected year and preview edits before saving. Changing one input leaves other detected values automatic.
- **[Futures strategies](futures.md#strategy-collateral)** can share collateral. [Plan a contribution](rebalance.md#plan-a-contribution-with-futures) across ordinary purchases and futures, compare allocations by trade count or collateral, and adjust individual top-ups. Eligible products can follow the next quarterly expiry. Existing fixed maturities stay fixed.
- **[Market exposure](exposure.md#futures-and-exposure-measures)** can use an ETF’s holdings to show the constituents of a supported index future, including FMEU, even if you do not own the ETF. **[Advanced studies](futures.md#studies-in-the-normal-workspace)** lets you compare funding policies using an example or a single maturity from a holding.

### Upgrade from 0.4.2 {#upgrade-050}

Save edits and [export a backup](storage.md#backup) before updating. For Windows Setup, choose **App menu → About & updates**. For portable, Ubuntu and macOS installations, follow the [platform update steps](install.md#update). The original portfolio stays in its current folder. Back up each new portfolio separately.

Combining futures investments upgrades the account journal to version 8. Splitting a strategy keeps that version. Saving leverage or futures settings can also add fields that 0.4.2 cannot read. To return to 0.4.2, restore the complete pre-upgrade backup into a separate folder.

## Select transactions before review in 0.4.2 {#version-042}

- **App menu** now lists commands directly. Open it with Enter, move between commands with the arrow keys and press Escape to return to the menu button.
- After mapping a [transaction CSV](import.md#transactions), select individual transactions or use **Include by holding**. Linked rows share a checkbox. **Review against portfolio** opens a separate pop-up. Choose **Edit selection** to return to your checked rows, then reopen the review and choose **Apply import** to save.
- Clear a similar transaction to skip it for this import. If it repeats the same trade, choose **Remember as duplicate** before applying. Bulk selection skips remembered duplicates until you choose **Undo duplicate decision**.
- [PDF and manually entered histories](positions.md#transaction-history) use the same before-and-after comparison as CSV imports, inside the existing holding window. Compare quantity, remaining purchase cost and average buy-in. A note below the table names holdings with estimated purchase prices and gives the dates when known.
- If you change which holding a transaction maps to, review and confirm any replacement balances again.

### Upgrade from 0.4.1 {#upgrade-042}

Save open edits and [back up your workspace](storage.md#backup). In a Windows Setup installation of 0.4.1, choose **App menu → Help → Check for updates**. In 0.4.2, the update check moves to **App menu → About & updates**. For portable, Ubuntu and macOS installations, follow the [platform update steps](install.md#update). Reopen your existing workspace after updating.

## Review imports by holding in 0.4.1 {#version-041}

- After mapping a transaction CSV, choose **Review against portfolio**. One table shows how each holding's quantity, remaining purchase cost and average buy-in would change. Rewards count toward the quantity. Average buy-in covers only purchased units. [Review a transaction CSV](import.md#transactions).
- All affected holdings start selected. Clear a holding or open **Choose transactions** to defer individual entries. Linked transactions stay together, and the projected balances update before you choose **Apply import**. You can return to the mapping without losing your selection. To import deferred entries later, upload the original file again.
- When reviewing a holding's transaction history, the comparison appears first. Adding a starting balance returns you to that comparison with your transaction selection intact. When replacing balances from a snapshot, choose **Save replacement balances** beside the differences you reviewed. [Transaction history](positions.md#transaction-history) · [Replacement balances](positions.md#balances).
- In Allocation, **Flatten groups** sits beside the table, and the summary cards stay in place when you open a category or go back. When you edit a moving-average rule, **Save changes** appears with the final settings above the chart.

### Upgrade from 0.4.0 {#upgrade-041}

Save open edits and [back up your workspace](storage.md#backup). On a Windows Setup installation, choose **App menu → Help → Check for updates**. For portable, Ubuntu and macOS installations, follow the [platform update steps](install.md#update). Reopen your existing workspace after updating.

## German interface and regional formats in 0.4.0 {#version-040}

Choose **Deutsch** in the welcome dialog or under **App menu → Preferences → Language**. English is the default. The [getting started guide](getting-started.md#language-and-regional-formats) explains how to keep your current number and date formats or switch to German formats. The app remembers both choices across restarts. Offline help opens in the selected language.

You can reopen the same portfolio in either language. Switching languages preserves your holdings, transactions, category names, import rules and export formats.

### Upgrade from 0.3.2 {#upgrade-040}

Save open edits and [back up your workspace](storage.md#backup). On Windows Setup installations, open **App menu → Help → Check for updates**. For portable, Ubuntu and macOS installations, follow the [platform update steps](install.md#update). Reopen your existing workspace after the update.

## Contribution planning and stock attribution in 0.3.2 {#version-032}

- In **Rebalance → Plan**, enter a contribution for the whole portfolio or a saved
  category. Expand **Contribution breakdown** to see how much each funded category
  receives and which purchases it proposes. Edit or skip an individual purchase,
  redistribute a category’s budget, or keep the money as cash. **View impact** shows
  how the proposal changes weights and gaps from target, including when a tracked
  cash account funds the purchases. See [contribution planning](rebalance.md#plan-a-contribution-by-level).
- In **Exposure → Assets**, open a stock’s **Details** to estimate how much it
  contributed through direct shares and through ETFs. The view shows which sources
  and dates support each estimate, including when the available history covers
  only part of the holding period. Switching between **Contribution** and **Sources**
  keeps keyboard focus in the dialog. Press Escape to return to the stock’s row.
  See [stock contribution](exposure.md#estimate-a-stocks-contribution-to-wealth).
- In **Positions → Import → Statement PDFs**, select a ready statement to inspect
  its transaction before saving the batch. See [import and review](import.md).
- In a position’s details, switching from **History** to **Transactions** keeps the
  transaction list open even if the price chart refreshes during the switch.
  Newly downloaded prices update the chart inside the open dialog.
- In a cash account statement, pressing Enter on a corrected deposit opens its
  transaction details even during a background refresh.
- Acknowledging a monitoring alert during a background update now silences that
  episode and keeps the rule enabled.

### Upgrade from 0.3.1 {#upgrade-032}

Save open edits and [back up your workspace](storage.md#backup). On a Windows
Setup installation, choose **App menu → Help → Check for updates**, then
**Download update** and **Exit and update**. For other installations, follow the
[platform update steps](install.md#update). Reopen the same workspace and check
your saved targets in **Rebalance → Targets**.

## Position entry, exposure and planning in 0.3.1 {#version-031}

- **Positions** shows the exchange and trading currency when choosing a listing
  and can suggest a price source. When correcting a trade, the editor identifies
  the holding and account and keeps your entries if validation fails. See [Positions](positions.md).
- **Overview** opens on Allocation by default. Allocation and Performance charts
  have a fullscreen control. **Rebalance → Invest in a category** previews how
  an investment from outside the portfolio or from a tracked cash account would
  change the selected category. See [category investment planning](rebalance.md#invest-in-a-saved-category).
- **Overview → Allocation** can show a subcategory’s investments in its parent
  chart. Select an investment to open its subcategory, then select it again to
  open the holding. Choose which subcategories expand in **Rebalance → Targets
  → Manage categories → Edit categories**. See [allocation charts](allocation.md#overview).
- **Exposure → Assets → Filters → Companies only** shows direct shares and
  holdings through funds together. Search for a company and inspect the positions
  contributing to its total. See [Exposure and ETFs](exposure.md).
- **Rebalance → Targets** shows which targets the plan uses. A blocked plan can
  open the split that needs repair. Under **Taxes**, choose **Review inputs**
  on a fund/account row to inspect the evidence behind that estimate. See
  [Rebalance](rebalance.md) and [Vorabpauschale estimates](taxes.md).

### Upgrade from 0.3.0 {#upgrade-031}

Save any open edits, then [back up your workspace](storage.md#backup). If you installed v0.3.0 with Windows Setup, **App menu → Help → Check
for updates** offers **Download update**. Once the download is verified, choose
**Exit and update** to open Setup. For portable installs, Ubuntu or macOS,
follow the [platform update steps](install.md#update). Reopen the same workspace
and check the version, holdings and targets.

## Version 0.3.0 {#version-030}

### Portfolio workflows and performance

- **Overview → Performance → View holdings on a date** opens a read-only breakdown of dated positions and cash with historical values, recorded gain and time-weighted return. Coverage distinguishes missing ownership evidence from a missing quote. See [past portfolio views](performance.md#past-portfolio).
- **Explore demo** opens on Allocation. Its Performance view includes 30 months of invented transactions and a savings account alongside the existing ETFs, gold and crypto. The [guided tour](getting-started.md#tour) uses an isolated offline example.
- The **App menu** groups Preferences, Workspace and Help. Edit allocation targets beside their category, add or import positions from the list, and correct dated prices from the affected return. Flexible allocation groups direct holdings under a combined target with separate buy and sell priorities. See [allocation](allocation.md#overview).
- Record [cash accounts](positions.md#cash-accounts), [physical assets](positions.md#physical-assets) and taxes paid on a sale. Cash statements distinguish contributions, transfers, fees and posted interest. [Monitoring](monitoring.md) can compare two moving averages.
- Overview and Exposure share unchanged inputs. Long performance charts reuse dated valuations, and historical price corrections reuse validated observations. Changes to the underlying records or prices still update the affected results.

### Upgrade from 0.2.1 {#upgrade-030}

Make a complete [workspace backup](storage.md#backup), stop v0.2.1, and
download v0.3.0 from the release page. On Windows, run Setup over the existing
installation. On other platforms follow the [update instructions](install.md#update).
Verify the version and selected workspace, then open Overview, Positions and any
saved account or transaction history. Current-holdings portfolios remain usable
with their existing records.

An upgrade preserves active History and dated purchase costs, including saved
exchange rates, when releases round the same CSV quantity or acquisition price
differently. Opening the workspace preserves the original CSV and journal.
For positions with applied History, the journal supplies the current balance
in both Portfolio and Monitoring. **Apply history** accepts the balance shown
in the review. Older CSV-owned purchase records can only distinguish values
at the precision originally saved.

Starting with v0.3.0, the Windows Setup installation can download and verify a
later installer from **App menu → Help**. Portable Windows, Linux and macOS
users can open the release page from the update notification. Keep the old
application and backup for rollback. Restore the backup into a separate
directory so later edits can be recovered. For older installations, also review
the [v0.2.0 history precautions](#upgrade-020).

## Version 0.2.1 {#version-021}

Version 0.2.1 adds Vorabpauschale estimates and reorganizes the Python source into
responsibility-based packages. Existing holdings, transaction history, allocation,
exposure and rebalancing behavior remain available through the same launch commands.

### Vorabpauschale estimates

**Taxes → Vorabpauschale** estimates annual fund amounts and associated tax for
calculation years 2018–2026. Select accounts and funds, inspect missing evidence,
and review fund inputs when automatic observations are insufficient. Completed
years use year-end ownership; the current year is an explicitly labelled forecast.

The calculator reuses applied ownership history and exact-share-class income
policies across supported years. It keeps market observations, manual assumptions
and confirmed facts distinguishable. Optional settings cover partial exemption,
available allowance and church tax. Missing inputs remain visible, and totals
are marked partial when selected funds cannot be calculated. Results do not
create transactions or reproduce a bank's tax statement. See
[Vorabpauschale estimates](taxes.md) for supported inputs, forecast assumptions,
limitations and calculation sources.

### Source organization

Python modules now live in subpackages for portfolio calculations, exposure,
fund providers, ledgers, performance, taxes, interfaces and runtime services.
Installed commands and retained executable entrypoints remain unchanged. Internal
Python import paths have changed; contributors should use the
[complete move map and feature-transfer procedure](package-layout.md), including
its special handling for edits to retained launch adapters.

### Upgrade from 0.2.0 {#upgrade-021}

Stop the old app, make a complete [workspace backup](storage.md#backup), then
follow the [platform update instructions](install.md#update). Verify that the
new application reports version 0.2.1 and check the selected workspace before
retiring the previous installation. The package restructure does not move or
rewrite private portfolio data, and the calculator does not alter the journal.

Reviewed tax inputs and settings are stored privately in `tax-inputs.json`;
downloaded observations use `.cache/tax/`. Include them in complete workspace
backups. Opening Taxes does not establish that missing ownership or distributions
were zero. Review incomplete results and any assumptions before relying on an
estimate. If upgrading from 0.1.0, also follow the
[history and account upgrade precautions](#upgrade-020).

For rollback, retain the old application and restore the complete pre-upgrade
backup into a separate directory. Keep the newer workspace intact so that later
changes and tax inputs are not lost.

## Version 0.2.0 {#version-020}

Version 0.2.0 extends current-holdings analysis with optional transaction history,
personal performance, monitoring, and manually recorded futures and accounts.
Existing holdings remain usable without adding transactions. The application
continues to run locally; it does not connect to brokerage accounts, execute
orders or calculate taxes.

### Transaction history and balances

[CSV, supported PDF statements and manual transactions](import.md#transactions)
use the same retained evidence and review workflow. Save evidence without
changing balances, or review the reconstructed holdings and explicitly apply
them. Each affected holding must be reviewed before the final combined apply.
Applied history becomes authoritative for that holding's quantity and cost;
reapplying it does not add the trades to the old balance again.
New imports can choose a category independently of instrument type, including
holdings already fully sold. Existing categories and targets remain intact.

Exact reimports preserve existing decisions. Similar legitimate trades remain
available for review, while changed source records require correction review.
Edits and removals retain their original evidence, including changes affecting
multiple assets. An opening snapshot establishes a boundary; it does not invent
earlier transactions or prove an earlier zero balance. Review the stated starting
point before applying an export that begins after you already owned assets.

Closed positions retain their transactions, categories, targets and supported
gains. **App menu → Preferences → Show sold positions** reveals them in the relevant
lists. Hiding them does not erase history or redistribute targets. A zero-unit
holding needs no current price to establish its zero current value.

### Personal value, gains and returns

[Performance](performance.md#personal-history) uses dated holdings, external cash flows,
prices and FX where available. The measures answer different questions:

| Measure | Meaning |
| --- | --- |
| Remaining acquisition cost and unrealized gain | Cost still attached to the holding, and current value less that supported cost |
| Realized gain, income and total known gain | Supported historical components; a known subtotal does not imply complete lifetime results |
| Period gain | Ending market value less opening market value and net external contributions |
| Time-weighted return (TWR) | Linked investment returns using supported flow boundaries; ordinary calculations use the documented daily convention |
| Annualized money-weighted return (XIRR) | A uniquely verified annualized rate using dated external cash flows and endpoint values |

Allocation's percentage gain uses full-history TWR, not a silently shortened
chart period. Overview remembers the chosen view per portfolio across refreshes
and restarts. Current value and supported monetary gains can remain available
when a percentage return is unavailable.

Internal movements cancel only within the selected scope. Included-cash purchases,
transfers between included accounts and futures settlements do not create an
extra external contribution. Fees count once. Futures notional, margin and
allocated principal are distinct from account equity.

Missing amounts, FX, prices or unsupported prehistory stay unknown. Explicitly
supported empty inception and complete liquidation are valid; a snapshot alone
does not establish them. TWR requires its flow-boundary evidence. XIRR is withheld
when no unique, numerically reliable result is established, including unsupported
complex schedules; it is not guaranteed for every ledger. See the
[calculation requirements](performance.md#personal-history) for timing, scope and limits.

Historical prices retain source and as-of dates. Documented exchange closures may
use the preceding supported close with provenance; missing scheduled closes are
not silently filled. Reviewed alternative listings and proxies remain disclosed
and do not change the held listing or reconstruct missing trades.
**Quote provenance** preserves or accepts explicitly supplied source, listing,
calendar and timezone details for manual historical corrections. Original
observations remain retained, and downloads cannot overwrite the manual value.

### Futures, accounts and monitoring

[Futures and leverage](futures.md) supports actual positions, account cash and
financing in EUR, USD and GBP, exact-contract settlement evidence and recorded
corrections. Settlements relocate profit or loss into cash; they do not create
it twice. Account bindings preserve ownership and prevent double counting cash
already included in holdings. Hypothetical studies remain separate from actual
transactions, and legacy futures simulations are not automatically adopted.
New account setup distinguishes an existing-balance snapshot from a newly funded
account with explicit zero inception and a dated external contribution. Internal
funding between included accounts uses a transfer instead.
Futures transaction CSV import remains unsupported; enter those events manually.

[Monitoring](monitoring.md) stores rules, observations and alert state locally.
Historical risk estimates and hypothetical funding studies remain distinct from
personal realized performance and do not forecast future returns.

### Upgrade from 0.1.0 {#upgrade-020}

1. Record the active workspace shown in **App menu → Workspace**.
   A remembered restore selection can differ from the original `--data-dir`.
   Create and download a [complete workspace backup](storage.md#backup), retain
   the old application, and stop it before installing the update.
2. Follow the [platform update instructions](install.md#update). Keep portable
   application files separate from portfolio data and use the same active
   workspace. No checkout-local data is moved automatically.
3. Verify the application reports version 0.2.0. Check holdings, reporting
   currency, categories, targets, ETF data and any saved history before retiring
   the old installation. Keep the pre-upgrade backup unchanged.
4. Add history only when wanted. Opening a legacy workspace does not convert
   purchase batches or apply an inferred ledger. Review balances before applying
   transactions; existing cost-entry records are not a complete trading history.

Securities-history saves use account journal version 5; this version reads
journal versions 1–5. Other documents have their own schema versions. App-managed
saves retain document backups, and interrupted combined holdings/history
publication has recovery safeguards. These safeguards do not replace a complete
backup or make concurrent external editing safe. Close external editors while
the app saves or captures a backup.

For rollback, stop the new app, restore the **complete pre-upgrade backup into a
new workspace**, and open that copy with the matching older application. A newer
journal may be unreadable by an older app. Do not overwrite your current workspace,
copy only an older journal over newer holdings, or assume uninstalling reverses
data changes. Changes made after the backup remain in the newer workspace and
will not appear in the restored copy. See
[history compatibility](storage.md#transaction-history-compatibility) and the recovery options
for remembered workspace selection.

Backups include history, observations, source evidence and closed positions along
with holdings and settings. For history-managed rows, `holdings.csv` retains the
source snapshot; it is not a standalone export of the latest projected balances.
Keep the entire workspace and its unencrypted backups private.

### Installer limitations

Acceptance applies to each published artifact, not to these notes alone. Ubuntu's
native package retains its experimental package/menu identity. The Apple Silicon
macOS installer remains experimental, with ad-hoc signing, no Developer ID
signature or notarization, and unverified personal-Mac download/approval behavior.
See [installation](install.md#packaged) and the published artifact's acceptance
information. Bundled help identifies the exact app source and is available
offline; it is not replaced by a newer development guide.

# Source development

This page is for contributors working in a source checkout. Installed-app users
can use their shortcut and the in-app controls; Python and uv are not needed.
Start with [source installation](install.md#source) before running these commands.

## Interface design

Use [Designing portfolio workflows](workflow-design.md) for menu ownership, button placement and availability, task language, financial context, accessibility and the UI review checklist.

The main interface prioritizes quantitative results, exploration and actions.
Labels, grouping and consistent controls should make the view understandable
without introductory paragraphs or repeated explanations.

- Keep routine fields and actions visible. Use progressive disclosure for
  advanced settings. Show dependent fields when they apply, or offer a named
  action that opens a focused editor. Keep active overrides visible.
- Use dropdown selectors for values such as broker and category, and flat
  command menus for actions such as those in **App menu**. Prefer these when
  listing every choice would clutter the form.
- Replace controls that [hide whole sections or open an unexpected view](workflow-design.md#dropdowns-and-expandable-sections)
  in the area you change. Keep or add one only with a compelling usability
  reason. Ordinary selectors and command menus need no exception.
- Keep visible prose minimal. Prefer concise labels and short, contextual status
  text. Use contextual help for definitions and the user guide for methodology,
  assumptions, provenance and extended explanations.
  Treat prose as a removal signal during UI review: ordinary screens contain
  results, controls, short labels and actionable errors, not explanatory sentences.
  Put necessary explanations behind an explicit help action. Do not add paragraphs,
  repeated instructions, workflow narration or reassurance below controls or tables.
- Preserve essential meaning in the main view: selected scope, units, the metric's
  basis and whether a result is approximate, partial or unavailable. Explanations
  may be disclosed on demand; material limitations must remain discoverable from
  a visible status beside the affected result.
- Use compact, local indicators for routine partial coverage, excluded holdings
  and cached data. Reserve prominent warning banners for blocking problems or
  situations requiring timely action. Match color and visual prominence to the
  importance of the state; ordinary analytical limitations should not dominate
  the page.
- Put secondary figures near their primary metric. Consolidate repeated status
  messages and avoid stacks of captions above or below a result. Keep controls
  aligned with the section they affect and use space to communicate hierarchy.
- Preserve established styling and shared components. Improve density, placement
  and consistency before adding decorative elements, new panels or new navigation.
  The shared app theme in `settings.py` applies to both the launcher and direct
  Streamlit entrypoints. `render_app` repairs missing launch theme settings before
  drawing widgets, preserving the user's light/dark choice. Preview launches must
  retain the same blue accent; verify it in the browser, including after reload.
- Import review must identify the affected statement, show the specific unresolved
  source rows locally, and offer a decision for that statement. Do not ask users
  to certify a batch with a blanket checkbox or infer a problem from an absent
  tax/fee row. Routine fully reconciled statements should not need manual approval.
- Keep help and status details accessible by keyboard and touch, with meaningful
  labels. Color and hover alone must not carry essential information.

Apply these principles across the application, including new features and error
states. They govern presentation without weakening calculation or coverage rules.

Apply `chart_hover` at each Plotly rendering boundary. Curves share a vertical
date/value guide and formatted tooltips across the plot area; category and
allocation charts retain their meaningful category tooltips. Preserve explicit
units, missing values and purpose-built hover content. Pointer movement must not
trigger Streamlit reruns. Overview history's value/capital boxes follow the hovered
observations and include their dates. The inline gain switches from selected-period
gain to total known gain during hover. Any range covering the full holding history
uses the shared total known gain calculation, just like All. Personal and price
histories use currency symbols consistently in summaries, axes and tooltips.
Leaving restores the latest value and period gain. Clicking the gain badge toggles between amount and cumulative TWR; its metric name and period
appear only in a concise tooltip. Observed investment returns and price changes use ▲/▼ in metrics, tables and chart tooltips.
Target gaps (pp), monetary gains, thresholds and model assumptions use numeric signs. Zero and unavailable returns have no direction triangle. TWR defaults to the documented daily flow convention; no remaining-cost denominator is substituted. Exact event TWR remains explicit.
Annualized money-weighted return always uses full recorded history, independently
of the chart range or pointer. Keep one summary row below the view tabs.
The allocation measure switch belongs above the allocation table, aligned with
its left edge and the top of the chart. Performance keeps category comparison
visible and leaves detailed category and position lists to their existing views.

### View changes and progressive disclosure

Related views share card widths, minimum heights and alignment. Follow the
[form layout convention](workflow-design.md#form-layout) for dialogs. Keep
the top edge, width and navigation stable within a task. Let the bottom edge
follow the content up to the viewport limit. Scroll only the body beyond that
limit. Test the outer bounds throughout transitions, including loading states.
Replace the outgoing content before doing expensive work for the next view. Do not
calculate a complete history merely to
choose an already-selected tab, or repeat calculations during the same render.
Reuse chart results only while journal facts, observation revisions, scope, currency,
period and calendar date remain unchanged. Within and across chart ranges, share dated ledger
states and previously calculated hover results without relaxing coverage checks.
Keep this context session-local and expire it when workspace, journal, observations,
reporting currency or calendar date changes. Fixed position headlines request only
full-history summary results; they do not generate chart points. The Overview
history chart, current-gain summary and category comparison share one calculation
context for the same journal and observation snapshot. Current quotes remain
separate from dated historical valuations. Recorded cost and cash components may
be reused between transaction/fee dates; daily prices and reporting FX still
resolve at the requested date. A new observation revision creates a new context,
including when it arrives in a background fragment. Account
history derives securities cash postings once per journal snapshot and reuses
account states between cash/account event dates. A settlement value date alone
does not release a pending receipt; explicit receipt events remain authoritative.
Background data refreshes must remain local to the affected result. Dialog polling
fragments must stop writing when their captured position or view is no longer
selected; a stale timer must not draw into a replacement view. Status pollers
use the runtime's fragment timer through `status_fragment`. A callback requests
the next interval while work is pending. Returning to its default interval or
stopping the timer leaves widget events available for user interactions. Verify actual
transitions with delayed synthetic data: settled screenshots alone miss old
controls and charts briefly appearing during a switch.

Streamlit 1.66.1 can replace a finished script runner while its final UI messages
are still queued for delivery. When the next request redraws a different fragment,
the previous view can stay blank. `interface/shared/fragment_handoff.py` allows
the session to deliver that pending output in order. Its regression tests exercise
the runtime's message queues when updating the Streamlit dependency.

Streamlit streams updates at numeric element paths and retires unused elements
at the end of a rerun. Optional messages or controls must not shift the paths of
later content. Reserve fixed sibling sections with
`interface.shared.render_sections.render_sections` before rendering conditional
content. Keep the section names and order constant across loading, success,
empty, error and retry states; keep each widget's existing key. For example:

```python
sections = render_sections(prefix, 'fields', 'preview', 'actions')
with sections['fields']:
    render_fields()
with sections['preview']:
    if preview:
        render_preview(preview)
with sections['actions']:
    render_actions()
```

Allocate sections inside their owning fragment. Do not let a timer append into
containers created by its caller. A keyed container created conditionally does
not reserve a stable sibling path. Avoid global stale-element hiding or clearing
whole screens on every tick: unchanged fields, focus and charts must survive
background updates. Transition tests must observe visible element counts during
delayed renders, in both directions, and check focus, drafts and chart identity
where applicable; assertions made only after rendering settles miss duplicates.

The app also checks streamed updates before the browser paints. When a newly
rendered element matches a stale copy in the same view, the app hides the old
copy for that update. It matches widget keys or the type and text of ordinary
controls and messages. Focused elements and unkeyed charts or custom components
retain Streamlit's normal rendering. The fixed sections above also preserve the
layout and identity of these elements.

An explicit retry rebuilds the owning dialog's download state and polling timer;
successful completion must update the chart without changing its period or
leaving the view. Idle polling checks the observation-file identity before
parsing it again, while externally saved corrections still invalidate results.

Position opening and clean dismissal rerun only the dialog host. Creating or
discarding an unsaved editor draft refreshes the parent toolbar once so its
resume action matches the retained draft. Child workflows
share a local refresh boundary, including evidence saves, reconciliation, market
evidence repairs and balance review. Persisted changes refresh current
position values locally and refresh the parent page once after dismissal. Pending
evidence alone does not repeat portfolio valuation. Streamlit 1.65 or newer is
required for the keyed host callbacks; the runtime adapter is isolated in
`dialog_runtime.py` and covered by browser lifecycle tests. Transaction list, import, edit and reconciliation screens use distinct keyed containers so their action rows are replaced together. Never leave list actions alongside review/apply controls. Evidence saves retain revision guards and leave balances unchanged until
explicitly applied. Position detail tabs always use History, Key metrics,
Transactions and Details. Without recorded history evidence, History shows the
price chart directly. Otherwise it contains a Holdings / Price selector, defaulting
to Holdings when useful holdings history exists and Price otherwise. Remember an
explicit choice per position for the session, separately from the editor draft;
clear these preferences when switching workspaces. Switching history type keeps
the dialog and selector stable and replaces only the result beneath them.
Position details keep one shared summary row above the chart selector: Position
value with supported personal gain, Invested capital, and Annualized return · all history.
These figures retain their current/all-history basis across tabs, chart types,
periods and pointer movement. Dated value, capital, total gain and TWR remain in
chart tooltips; position charts do not rewrite headline cards. Return on cost and
unrealized gain are listed in Details. Without applied history, capital uses the
recorded acquisition cost and gain is explicitly unrealized only; annualized
return remains unavailable. Applied history supplies the authoritative balance;
missing evidence limits only the metrics that depend on it.

Missing-data interfaces must identify the affected result and provide a relevant
action. Do not expose a combined list of every metric's requirements as mandatory
setup. Keep ordinary gaps subtle. Retrieve supported market data automatically;
manual repair forms should preselect the position, date and currencies when known.
Internal identities and fingerprints are storage details, not user-facing labels.
Never display transaction references, transaction IDs or hash-based IDs in normal
product UI: tables, selectors, labels, tooltips, notifications and errors must use
readable names and transaction facts instead. If internal identifiers are needed
for debugging, expose them only inside an explicitly opened internal diagnostics
view, never in the normal import or transaction-review workflow.
Show overwrite confirmation only when a value will actually be replaced.

For securities and unit-based physical assets, use the same security book for
opening inventory and purchases. Only a confirmed first purchase starts at zero
before the trade. A confirmed holding starts with the actual end-of-day units. Default
to a direct save for trades after a confirmed holding date or an applied opening
balance, even when the opening was created automatically. Undated holdings and
positions with unapplied changes default to review. Show the resulting quantity
before saving. A secondary action
switches the preview while preserving inputs. Existing summary holdings use a
dated starting snapshot, retaining unknown costs and prior-history limitations.
For an undated holding, block the direct trade and explain that the current
quantity might already include it. A separate opening balance step applies only the existing holding. Require a day before the trade, retain the trade
draft and preview it again before the user saves it. Review pending opening
entries with the trade.
Trades overlapping a saved boundary require review. Pending evidence is never implicitly applied
by a new trade. Keep revision checks, duplicate acknowledgment, ordering checks,
linked-cash validation and recoverable position/journal publication on this path.
The normal buy/sell form must not require a separate history activation step.
For historical buys and sales, **Save and add another** saves pending evidence
and opens a fresh entry for the same holding, side and currency. Keep previous
review selections and the linked account. Offer a shortcut to review the saved
entries without submitting an extra trade.

CSV, PDF and manual history reviews show all affected holdings in one before-and-after
table. Place quantity warnings immediately beneath that table, before other controls.
Keep the read-only transaction breakdown collapsed below the comparison and
warnings. Use the proposed history for each holding, counting linked events
once. Measure net units from the latest included opening or checkpoint to
the reviewed result. Keep an excluded opening warning visible when starting
at zero. Put inclusion choices on the selection screen. Show possible duplicates and linked
cash changes during review. Use one **Apply import** or **Apply history** action for
the displayed balances. Revalidate the comparison before saving.
Applying makes the selected ledger authoritative for the resulting holdings,
including when it replaces a different current balance. There is no separate
history-completeness confirmation, expiry date, or incomplete-apply mode.
Return CSV imports to Positions without opening an arbitrary holding.
Missing amounts, prices, FX, starting balances and unresolved transactions remain
metric-specific limitations. Do not infer evidence before a starting snapshot or
claim that applied records prove the absence of omitted real-world transactions.
Legacy completeness records remain readable but do not gate results. Market-data
correction stays separate from transaction reconciliation.

### Security balances and compatibility

Use `read_snapshot` for the original CSV cells and document revision. Use
`effective_holdings` with the matching journal for valuation, exposure, targets,
exports and performance. Each active book replaces one position by stable key.
Keep metadata and original cost evidence in the CSV. Replay all selected events
together, including transfer destinations, before projecting remaining costs.

`ledger.holding_commands` prepares confirmed openings and later checkpoints.
The existing journal format stores each opening's source, original cost components
and review. A user-confirmed checkpoint has a known closing date without an
invented observation timestamp. An imported checkpoint without observation
evidence retains its coverage limit. A new review can replace an opening with
earlier trades, retaining the original record. Check both document revisions
under the workspace lock. Publish frozen keys, journal and any affected category
document through `publish_account_documents`. Reads never initiate conversion.

## Interface languages

English is the default for a fresh installation. The welcome screen and app preferences offer **English** and **Deutsch** in ordinary launches. The language and the number/date format are separate choices. The confirmation shows both formats using the same amount and date. Both preferences live in the application state directory under `presentation/`. Windows Setup also offers English and German. Run `uv run portfolio-app --offline-demo` to exercise either language with invented holdings. Set `PORTFOLIO_LOCALIZATION_REVIEW=1` only when testing unfinished catalog entries.

Call `tr()` where application copy reaches the screen. Use named placeholders for values and gettext plurals for counts. Keep widget keys, option values, table keys and routing identifiers stable. Use a display formatter for fixed choices. Render user-supplied names, notes, taxonomy paths, instrument identifiers and provider evidence verbatim. Editors, clipboard parsers, file schemas, exports and calculation modules retain their existing conventions. Apply regional formatting to typed values at the final read-only display boundary.

| English source | German interface |
| --- | --- |
| Breakdown, ETF breakdown | Breakdown, ETF breakdown |
| Cash account | Bankkonto |
| Exposure / Market exposure | Exposure / Marktexposure |
| Portfolio equity (net equity of the whole portfolio) | Netto Portfoliowert |
| Return rate / monetary gain or loss | Rendite / Gewinn/Verlust |

Maintain the German gettext catalog under `src/portfolio_app/locales/de/LC_MESSAGES/`. Keep drafts marked `fuzzy` until the complete message has been checked in its screen context. Source and translation must preserve placeholders, units, product names, keyboard hints and the distinction between cash balances, funded value and market exposure.

Streamlit selectboxes return choices by visible text. When a control combines a built-in action with user-supplied names, use `control_labels()` so each choice has a unique label and a stable internal ID. A category named **Ohne Zuordnung** is a valid category. Selecting the built-in unassigned option must save an empty category ID in either language.

The native dataframe CSV download uses the underlying column names and cell values. Keep those stable and apply translated column titles and regional cell formatting through display settings. Test the actual grid download in all four language and format combinations, including when a separate export button is present.

Run `uv run python -m portfolio_app.localization_audit --details` to locate unresolved catalog entries and direct widget text. Use `--release` for a failing exit status while issues remain. Add `PORTFOLIO_PSEUDO_LOCALE=1` to a review launch to exercise expanded labels. Review dynamic messages, dialogs, tables, charts, native window controls and help in a running app. Check sorting, search, clipping, accessibility labels and user-entered names that coincide with translated words. Exercise the same synthetic save, import and export under each language and format combination. A new locale also needs finance-language review, version-matched offline help and installed-platform verification before release.

To add another language, register its code and native name with `InterfaceLanguage` in `localization.LANGUAGES` and supply `locales/<code>/LC_MESSAGES/portfolio.po`. Use a catalog with the target language’s plural rules. The optional `suggested_region` offers an existing format to the user. Omit it to keep their current format without a prompt. Set `guide_directory` to the translated manual’s path relative to the documentation root. Add the exact public catalog path to the Git privacy allowlist after reviewing its contents. Add a version-matched manual, package the catalog, and run the audit with `--language <code>`. Exercise a clean start, a switch in each direction and the same synthetic workspace under each format before making that language selectable in a release.

## Architecture and verification

See the [package ownership and complete module move map](package-layout.md) for
source navigation and the procedure for transferring active flat-layout work.

Business logic is independent of Streamlit:

```text
holdings → reporting-currency valuation → normalized exposures → optional ETF expansion → classifications
         → hierarchical aggregation → charts and tables
```

Position filters run after valuation and before exposure normalization. The
exposure table retains asset IDs and source-position metadata through ETF
expansion. Provider parsing and refresh code are separate from the generic ETF
transformation and aggregation engine. All chart types share the same aggregation engine.
`exposure_analysis.py` owns source selection and normalized ETF expansion without
Streamlit; the UI supplies selections and renders the resulting tables.
`currencies.py` shares quote-subunit normalization across spot and historical prices.

`application.py` selects price/FX services, checks leverage eligibility and prepares
valuation diagnostics without Streamlit. `input_cache.py` returns named
`PortfolioInputs` and copies cached inputs before handing them to calculations.
`ui.py` owns workspace recovery, widget interactions, explicit refresh requests
and lazy view dispatch. Optional fundamentals and risk remain in
`analytics_service.py`; opening an unrelated view must not fetch them.

Actual accounts join the same pipeline at the reporting-currency valuation
boundary. `account_journal.py` replays native Decimal cash, explicit loans, futures
lots and pending claims. `actual_portfolio.py` projects these into valued rows,
replacing adopted cash holdings and retaining position/account provenance.
`portfolio_exposure.py` then uses separate capital and signed-exposure measures;
provider parsing and journal persistence do not belong in the aggregation engine.

`monitoring.py` owns indicator and account-rule calculations; `monitoring_market.py`
normalizes provider observations, `monitoring_service.py` schedules checks while
a session is open, and `monitoring_store.py` persists rule revisions and alert
episodes under the workspace lock. Monitoring does not change holdings or orders.
`tour_monitoring.py` creates its example only after verifying the active tour-owned
synthetic directory; it reuses the normal alert explanation and acknowledgment UI.

### Calculation contracts

Account history advances the canonical replay engine through dated checkpoints,
retaining at most 128 in its local timeline. Movement prefixes share an append-only
log without changing earlier states. A dated query and complete-journal validation
remain distinct: final adoption checks run only when requesting the complete
state, and validation failures remain failures on retry. Explicit zero inception
uses a validated zero-opening source marker; snapshots never imply unknown
prehistory was empty.
A later opening balance in another currency preserves the confirmed inception
and its first-day contributions. Closing valuations still require cash coverage
for the account on the requested date.

Long XIRR schedules can certify uniqueness by enclosing a sign-changing root and
all proper discounted cash-flow prefixes with directed decimal intervals. A
uniform prefix sign implies the quotient after removing that root has uniformly
signed coefficients, hence no other positive roots. Otherwise the solver isolates
stationary points after exponential differentiation at a coefficient sign boundary.
Work and depth limits produce a separate computational diagnostic; accepted rates
still require residual and conditioning checks against the original full schedule.

CSV and PDF readers normalize evidence into the ordinary securities history.
Transaction commands, corrections, removals, reconciliation and calculation
eligibility depend on economic facts, never the entry source. Linked exchanges,
transfers and asset fees are reviewed and applied together. Source references
and replacement chains remain immutable provenance; identical reimports cannot
undo a later edit or removal. Similar cross-source trades require explicit review.

The small public CSV uses dates and stable references. File order supplies the
initial same-day order, which can be overridden with `order` and edited in the
normal transaction form. No execution timestamp is invented. Legacy CSV v1/v2
receipts and journal v1–v4 remain readable. Journal v5 supports independently
identified corrections of imported events and transaction estimate qualifiers;
simple CSV receipts store sparse normalized facts. Loading older records does
not rewrite them or invalidate existing review fingerprints.

New-position identities are staged until application. `history_publication.py`
protects the holdings/journal pair with a durable private recovery intent and
revision guards under the workspace lock. Interrupted publications roll back
before the next workspace access; unexpected third-party edits stop recovery.
Evidence-only saves leave portfolio balances unchanged.

There is one history calculation path: forward holdings, daily TWR and annualized
XIRR. Supplied estimates qualify dependent results rather than blocking them.
Unknown amounts, missing prices/FX and incomplete transaction coverage remain
separate limitations. Acquisition-cost estimates alone do not qualify percentage
returns that do not depend on those costs. Legacy `asset-performance.json` files
are preserved as inert private artifacts and do not control views or calculations.

- `gain_accounting.py` supplies shared current and historical known-gain results.
  Security-only and account-only cash flows cancel across their common boundary;
  account equity includes actual futures once, not their display allocation again.
  Result coverage and valuation provenance are separate from amounts. Historical
  acquisition capital and return-opening market value are distinct. Summary-only
  and snapshot fallbacks remain explicit, and missing return evidence never
  shortens All. Historical renderers consume calculated gains/TWR in customdata;
  browser code formats them but does not reconstruct financial calculations.

- Saved positions retain their instrument ID and stable position ID. A
  contribution has an analytical asset ID plus its source position/instrument
  identity; company grouping must not overwrite the original security identity.
- `exposures.project_contributions` accepts an explicitly aligned measure and
  copies source dimensions. Current value, target fractions and performance
  amounts can use the same transformation without pretending to be the same
  financial measure. Reserved calculation columns are rejected as custom CSV
  metadata. New calculated fields must extend that reservation.
- `constituents.py` interprets normalized constituent facts. Each consumer owns
  its coverage policy: an equity fund's residual can be equity exposure while
  remaining unresolved company exposure. Futures proxy coverage also retains
  its stricter treatment of unidentified and non-equity weights.
- Actual contract facts use `derivative_types.py`; `account_journal.py` owns
  signed lot arithmetic, FIFO reductions, settlements and native postings.
  Settled P&L is already cash; only unsettled P&L and pending claims add derivative
  wealth. Notional is exposure, never wealth. Security collateral is a quantity
  reservation against an existing holding, not another asset.
- `account_observations.py` and `derivative_market.py` keep dated marks and free
  exact-contract observations separate from cash postings. `account_margin.py`
  evaluates entered requirements and haircuts without inferring broker rules.
  `eurex_quotes.py` isolates the anonymous public quote protocol and exact monthly
  contract validation. `futures_quotes.py` retains automatic observations and
  refresh status separately from manual marks and the journal;
  `futures_valuation.py` selects absolute prices and derives local freshness.
  Quote timestamps and retrieval timestamps must remain distinct. Settlement
  reference time orders valuations; it is not a fabricated quote/publication time.
  Daily cash eligibility uses Europe/Berlin business dates, independent of whether
  the archive changed since the last worker run.
  `account_planning.py` previews integer trades without changing account facts.
- `FuturePosition` and `future_projections.py` retain the legacy EUR sandbox's
  funded-strategy arithmetic and named capital, exposure and risk adapters.
  Legacy simulation value must not enter actual account projections.
- `generalized_studies.py` consumes copied scenario inputs, native price paths
  and explicit FX, margin, rate and transfer assumptions. Its results never write
  the account journal. `study_market.py` validates history identity, currency and
  return convention before a proxy can drive a reconstruction.
- Missing amounts are not zero. Callers retain completeness information when
  projecting known contributions. `prepare_market_analysis` returns separate
  known-value chart nodes and completeness-preserving table nodes. Composition
  percentages use selected exposure; portfolio impact uses whole-portfolio equity.

Preparation results own their output frames; frozen result containers do not make
pandas frames deeply immutable. Treat inputs as borrowed, copy before mutation,
and verify conservation, source provenance and input nonmutation when changing
these boundaries. `company_analysis.py` prepares company grouping and coverage;
renderers consume the prepared results.

### Session lifetimes

`state_lifecycle.py` is the single catalog of feature-owned navigation,
workspace, currency and tour policies. Add an ordinary widget input to its
feature's declaration, with the correct mount boundary. Inputs may survive lazy
unmounts and are restored once on remount so the browser receives the retained
value. Remount bookkeeping is consumed only after view dispatch, preserving it
across early-return dialogs. Buttons, upload handles and editor patches must not
be reassigned as ordinary input state. Imports and persistent editors keep their specialized
adapters. Registered ordinary import review controls also use the Positions/Import
remount boundary so a delayed navigation request cannot leave their browser value
at its default while the backend retains the reviewed choice. The holdings uploader
discards stale widget handles on that return while retaining the draft file bytes;
explicitly removing an uploaded file still clears its retained selection.
Calculation fingerprints stay with the calculators that understand
their assumptions.

Currency changes clear monetary drafts and prior monetary plans while retaining
scope and percentage preferences. Workspace changes clear owned drafts/results;
workspace-keyed analytics preferences remain isolated by their keys. Tour capture
copies only declared restorable state. Exercise real navigation as well as pure
transition tests, including date controls and nested lazy views.

Document writes retain their workspace locking, revision checks and backup
policies. Commands validating multiple documents must hold the workspace lock
from validation through publication. Cache and document writers deliberately
retain different failure/recovery policies; sharing serialization mechanics must
not erase those differences. `atomic_file.staged_text` only creates and cleans up
a same-directory text stage, optionally flushing and syncing its content. Callers
choose serialization, locks, backups and revision checks, then explicitly replace
the destination. Document writers sync before backing up and rechecking revisions;
cache writers preserve their own validation and failure fallback. ETF snapshot
publication still writes the manifest last; it is a separate multi-file protocol.

`money.py` formats scalar amounts with explicit currency and no Streamlit state.
`currency_display.py` supplies session reporting units and numeric formats for
native grids. Actual account entries retain EUR/USD/GBP units; projections perform
explicit conversion before display. Only legacy fixed-EUR sandbox views use
`money.euros`; formatting never converts amounts. Missing values remain missing. Shared list
columns retain numeric sorting and their browser formatter. `charts.chart_config`
provides compact allocation controls and explicit zoom/pan/reset controls for
scenario studies; each chart receives independent configuration containers.

```bash
uv run pytest
uv run portfolio-app --demo --server.headless=true
```

Table editors stay attached to their cells while scrolling. While editing,
Tab saves and opens the next editable field; Shift+Tab moves back. Escape cancels
the current edit. Enter edits a selected cell or toggles a selected checkbox.

Optional browser regressions exercise these interactions in an isolated,
synthetic Streamlit app. Install Chromium with
`uv run --with playwright playwright install chromium`, then run
`uv run --with playwright pytest tests/test_grid_browser.py`.

Tests use generated synthetic fixtures, injected prices, FX, search responses,
and clocks, with no live network required.
Importer coverage uses independently authored positioned-cell and text-stream
PDF layouts in `tests/consors_audit_fixtures.py`, alongside the original fixtures.
Expected quantities, charges, FIFO costs and proceeds are explicit constants,
not calculated by parser helpers. Public format references inform labels and
layout only; all fixture identities, dates and financial values are invented.
Equivalent layout variants must preserve event economics, while unsupported
or ambiguous fields must remain blocked even when totals happen to balance.
The importer audit tests also cover retained evidence versus activation,
revision/duplicate guards, page/row provenance and masked-output sentinels.

They cover valuation, persistent cache fallback, parent/child conservation,
multi-path classifications, filtering, denominators, targets, ETF residuals,
company exposure merging, snapshot refresh failure recovery, position saves,
backups, stale-edit rejection, legacy purchase recovery and historical cost entry,
listing search, minimum-trade and minimum-cash rebalancing, trade-count tradeoffs,
empty-position redistribution, Git privacy guards, and Streamlit controls. The server health
endpoint is `/_stcore/health`.

Independent target overrides on analytical-taxonomy nodes, ordinary-security
tax reporting and automatic broker transaction imports remain
unsupported. The account journal records actual futures settlements
and closes; an opening snapshot does not reconstruct pre-snapshot gains.
Strategic category targets, instrument price history and historical risk analysis
are supported.


## Shared list presentation

`src/portfolio_app/interface/shared/list_ui.py` defines the shared read-only list component,
column formatting, taxonomy badges, sorting, row actions and scrolling policy.
Overview allocations/performance, position lists, Exposure assets and source
contributions, ETF constituent lists, and Suggested trades use it. Keep
presentation changes here instead of copying table CSS or row-selection controls
into individual pages.
Use `ListColumn` for column labels, numeric precision and signed values.

Lists grow with the page by default. Exposure enables the shared
`BOUNDED_LIST_HEIGHT` only when ETF breakdown is enabled; ETF constituent details
also use that limit. Narrow screens retain horizontal scrolling. Editable
spreadsheet forms and analytical diagnostic tables retain their native grid
controls. Search within a displayed list does not recalculate allocation weights.

Exposure's main list shows how many source positions contribute to each asset.
Opening an asset shows each direct or ETF position's reporting-currency
contribution and its
percentage of that asset's exposure, with separate account positions preserved.
Missing source valuations leave contribution percentages unavailable.

## Parallel development

Use a separate Git worktree and branch for each coding session, with one session
responsible for integrating shared UI changes. Run each demo on a different port
and use generated synthetic data. Personal data and the private handoff remain
outside Git. In a source checkout, use `docs/release-plan.md` for the reusable
release procedure, `docs/release-checklist.md` for acceptance criteria, and these
behavior/reference guides for product context. Tests and demos must not read
private working data.
Run `uv run pytest` after integration. Browser checks are optional locally:
`uv run --with playwright pytest tests/test_ux_browser.py tests/test_dashboard_browser.py`.
Set `PORTFOLIO_TEST_CHROMIUM` to an available Chromium binary if needed.

## Analytics development notes

These implementation notes are also published with the guide. See the task
guides for application usage and formulas, and [contributor instructions](https://github.com/eliaskempf/portfolio-breakdown/blob/main/AGENTS.md) for privacy and
development requirements. These notes contain no working portfolio data.

### Current product state

- Navigation follows the UI refactor: Overview, Exposure, Positions, Rebalance.
- Overview → Analytics shares the existing category selection, including its
  descendants. Accounts can be narrowed in Risk settings. Exposure filters and position
  search do not change this scope.
- Historical risk comes first. Calculate risk loads the estimates; subsequent
  refreshes are explicit. Benchmark and history window are in Risk settings.
- Risk shows beta, annualized volatility, benchmark correlation, per-holding
  beta and volatility contributions, and data coverage. The expandable correlation
  matrix uses display names without appended identifiers, a purple–teal diverging
  scale fixed at −1 to +1, a nearby color bar, and a larger responsive plot.
- Valuation and income follow risk. Direct-stock P/E excludes ETFs and
  nonpositive ratios. Fund fees and cash distribution yields do include eligible
  ETFs. Concentration and underlying company exposure are separate views of risk.
- Positions has Holdings, Valuation, Yield & fund fees, and Risk views. Optional
  columns are under Columns or, in the Risk view, Risk settings. Selecting a row opens its existing
  details dialog; Key metrics contains fundamentals, definitions, provenance,
  and a private fund-fee editor. Holdings does not request analytics data.
- Preserve the refactor's shared table interactions, short names, search, sort,
  keyboard access, row details, and separate pencil editing when extending views.

### Calculation contracts

- Snapshot weights use current reporting-currency market values and combine repeated instrument
  IDs across accounts. Buy-in performance belongs to Overview → Performance.
- P/E is the inverse of value-weighted earnings yield among covered profitable
  direct equities. It is not an arithmetic average, and fund-reported P/E is not
  blended into it. Coverage is essential to interpreting this subset statistic.
- Fees are current fund values × annual fee rates. They are already reflected
  in prices and must not be deducted from gains a second time. Public fee metadata
  is matched by exact share class, not an ETF look-through proxy.
- Cash yield is a trailing distribution estimate, not a forecast or actual
  dividends received. Verified accumulating share classes have zero cash yield.
- Risk uses adjusted market-price histories, converted with historical FX to
  the reporting currency. The latest available price within each completed Friday-ending week is
  used. Empty weeks are not filled, and returns do not bridge missing endpoints.
- The default benchmark uses adjusted prices of the MSCI ACWI ETF (`IUSQ.DE`).
  Custom benchmarks retain their selected ticker. The shared history selector
  supports reviewed alternative listings for equities with insufficient history.
  Windows are 1, 3, or 5 years, default 3. All included holdings and the benchmark share the same
  sample of at least 52 weekly returns. Provider-supplied betas are not used.
- Portfolio weekly return is the sum of holding weekly returns × today's
  weights. Beta is covariance with the benchmark / benchmark variance.
  Annualized covariance is weekly covariance × 52. Contributions to volatility
  sum to portfolio volatility; negative contributions are possible.
- This is a hypothetical constant-weight allocation, not the user's historical
  return series. It requires no transaction history and does not use buy-in prices.
- Cash in the reporting currency has zero FX returns. In ordinary asset analysis,
  manual/unlisted positions without supported history are excluded, covered
  weights are renormalized, and partial coverage is shown. Missing valuations
  prevent claiming whole-portfolio coverage. Integrated account leverage shows a
  labelled covered-holdings estimate with exclusions and fixed whole-portfolio
  net-equity weights; missing histories do not suppress otherwise usable metrics.
  Missing/nonpositive net equity or an insufficient common sample still prevents
  an estimate. Reviewed same-share equity history fallbacks are currency-converted
  independently and disclosed; valuation tickers and futures proxies stay separate.
- ETFs use their own adjusted price histories for risk, not constituent expansion.
  Category/account subsets show standalone beta and volatility on selected
  capital, with portfolio beta contribution secondary. Ordinary subsets normalize
  covered net funded values; derivative subsets require positive, fully valued
  selected backing capital. Count unsettled claims once before adding risk-only
  FX rows; never use margin or bare-contract gains as capital. A missing subset
  base does not suppress an otherwise supported portfolio beta contribution.
  The benchmark remains selected even for non-equity categories. Subset and
  contribution metrics use the same sample, which can differ across categories.
- Ordinary holdings use asset-normalized beta.
  [Actual-account leverage](futures.md) uses a separate net-equity denominator
  in EUR, USD and GBP. Asset-normalized beta must not be presented as levered equity beta;
  legacy sandbox risk remains EUR-only.
- Actual futures risk uses signed notional with compatible contract-currency
  histories and converts native changes at dated FX. It must not apply the FX
  return on the whole futures notional. Foreign cash, claims and debt carry their
  own FX risk. A documented leveraged ETF factor changes current exposure; risk
  still uses that fund's own price returns without multiplying leverage twice.

### Code map

| Module | Responsibility |
| --- | --- |
| `fundamentals.py` | Metric definitions, provider normalization, dated public fees, private overrides |
| `analytics_cache.py` | Atomic optional-analytics cache, expiry, failed-request cooldown |
| `analytics.py` | Pure snapshot aggregation and concentration |
| `risk_data.py` | Adjusted price histories and historical reporting-currency conversion |
| `risk.py` | Pure common-sample weekly risk calculations |
| `analytics_service.py` | Provider/cache orchestration for fundamentals and risk, independent of Streamlit |
| `company_analysis.py` | Pure company grouping and exposure preparation, plus workspace mapping loading |
| `analytics_ui.py` | Shared formatting, sources, benchmark settings |
| `portfolio_analytics_ui.py` | Overview analytics presentation |
| `position_metrics_ui.py` | Position metric presets, details, fee maintenance |
| `charts.py` → `correlation_chart` | Correlation matrix rendering |
| `position_list.py`, `position_detail.py`, `strategic_ui.py` | Integration with the existing UX |

Keep analytics outside the holdings → valuation → optional ETF expansion →
normalized exposures → classifications → aggregation pipeline. Reuse the valued
positions already prepared by the app instead of fetching valuations again.
Company concentration reuses the existing company mapping and ETF exposure logic.

Analytics caches are private and separate from the ordinary price/chart caches.
Their normal lifetime is 24 hours; failed requests have a 15-minute cooldown.
Failures can retain visibly stale data. Explicit refresh retries immediately.
Fee overrides are private `fund-fees.json` data. Do not commit overrides, caches,
test screenshots, diagnostics, or real portfolio examples. Only explicitly
reviewed synthetic guide images may enter the public documentation.

### Potential extensions and decisions to make first

These are ideas, not promises or already implemented features.

1. **Compare categories side by side.** Show beta, volatility, value share, and
   coverage for sibling categories. Decide whether all categories must share a
   single common sample; independently estimated betas are less comparable.
   Distinguish category beta from its contribution to whole-portfolio beta.
2. **Current versus proposed allocation.** Preview hypothetical target weights
   with beta, volatility, concentration, and coverage. Reuse a single historical
   sample and covariance matrix for both scenarios. Decide how this connects to
   Rebalance and how infeasible targets or missing histories are displayed.
3. **Beta stability.** Add rolling beta or comparisons across windows, confidence
   intervals, and benchmark explanatory power. A point estimate alone should not
   imply a stable forecast. Do not confuse beta with total volatility.
4. **Joint funded-asset and futures planning.** The app already
   provides actual-account futures plans alongside the capital planner. Joint
   routing between funded holdings and derivatives would need explicit funding,
   transfer and financing assumptions. A leveraged ETF's advertised daily
   multiple is neither a guaranteed multiyear return multiple nor its beta against
   an arbitrary benchmark.
5. **Downside scenarios.** Separate simple beta-based shocks from historical
   constant-weight scenarios. Neither reconstructs personal performance or sets
   a worst-case loss bound. Define treatment of missing assets and costs first.
6. **Fund valuation coverage.** Keep fund-reported P/E separate for now. Combining
   direct stocks and look-through fund earnings requires compatible earnings,
   dates, loss treatment, and coverage; do not silently average unlike ratios.
7. **Metric loading UX.** Risk currently needs Calculate risk; fundamentals load
   when Analytics is selected. Decide whether to load risk automatically, retain
   results across scope changes, or add progress/background loading. Preserve
   clear freshness and partial-data reporting and avoid repeated network requests.
8. **Benchmark presets and persistence.** Currently a ticker field and a shared
   benchmark per analytics view. Category-specific defaults, saved preferences,
   or named presets would require explicit scope and persistence choices.
9. **Large heatmaps.** Consider top-N selection, ordering/clustering, and duplicate
   display-name disambiguation without reintroducing noisy ticker suffixes.
   Numeric axis coordinates already preserve distinct cells for duplicate names.

### Validation and resuming work

Use `uv run pytest`. Focused analytics tests are `tests/test_analytics.py`,
`tests/test_risk.py`, and `tests/test_analytics_ui.py`. Browser coverage is in
`tests/test_analytics_browser.py`, with shared synthetic fixtures from
`tests/test_ux_browser.py`. Tests must never read the working portfolio or require
live market-data access. Browser-test screenshots remain in temporary directories;
the separate guide-image capture/review procedure is in
`docs/documentation-maintenance.md` in the source checkout.

Run checks against the exact intended source commit. Previous test counts and
another checkout's running preview do not establish that the current app works.
Use a separate linked worktree per task and preserve other sessions' changes.

For a separate preview:

```bash
uv run portfolio-app --data-dir /path/to/synthetic-workspace --server.port 8502 --server.runOnSave true
```

Use a generated synthetic workspace explicitly when launching from a
worktree. Restart that preview if imported modules remain stale; do not restart another session's app. Check the
port before assuming which version a browser tab displays.

### Browser acceptance

Use synthetic workspaces and preserve observable value, persistence and lifecycle
assertions. Streamlit's idle script marker can still describe the previous render
while a widget update is queued. Commit dependent text edits one at a time and
await the corresponding request and successful render before editing the next
field. A received protocol message alone does not establish that React has painted.
Wait for finite layout animations before targeting controls inside expanders;
infinite decorative animations must not block readiness.

Use `browser_runtime.browser_session()` and `start_server()` for synthetic browser
tests. The session pool reuses Chromium processes while closing every context
between tests and recycling each process after eight uses to bound retained trace
storage; workspaces, ports and Streamlit processes remain test-owned.
Use `browser_support.open_app()` to install the protocol observer before navigation,
then await the initial connection, acknowledged rerun and settled render. Use
`select_tab()` for ordinary fixture navigation. Keep intentional race tests explicit.
Pure protocol state-machine cases belong in `test_browser_protocol.py` so they run
without launching a browser.

Set `PORTFOLIO_BROWSER_EVIDENCE` to an external or ignored directory to retain
setup, call and teardown failures. Evidence is staged before resources close and
discarded for passing tests. It includes synthetic server logs, Playwright traces,
screenshots, HTML and bounded protocol lifecycle events. Never use this harness
against a personal workspace. See `docs/release-plan.md` in the source checkout
for selected node IDs, explicit repetitions and packaged-stage commands.

Capture failure evidence while the browser and page are still alive. Inspect the
first failure before retrying; additional clicks, longer timeouts or removed
assertions do not establish a correct interaction. Candidate builds run the source
application smoke before the full suite so basic workflow failures surface early.


## Before committing

Keep the pre-commit hook enabled, run `uv run portfolio-check-private --staged`,
and inspect the staged diff. Never commit private holdings or portfolio exports.

Background market, monitoring and settlement collection continues while a position
dialog is open. Defer automatic full-page refreshes until it closes; chart-history
completion renders inside its local fragment. User-requested saves still revalidate
revisions and refresh portfolio balances.

Settlement polling compares selected valuation inputs and journal changes rather
than cache modification times. Starting collection, downloading the same quote,
and crossing a wall-clock minute do not rerun the application. Source-check
notices update within Notifications. Freshness regions age the displayed snapshot
without rereading prices or recalculating holdings/history: metrics, position rows
and category-comparison qualification stay current while navigation and editors
remain mounted. The list component patches freshness metadata in place to retain
focus, sorting, scroll and expanded details. Material data changes still revalue
the portfolio together, deferred while a position dialog is open.

### Optional transaction history

`security_history.py` owns fractional Decimal holdings, FIFO cost components,
opening boundaries and retained evidence. `history_commands.py` coordinates
reviewed activation with workspace locks and revision guards. Activated holdings
are materialized before valuation; their CSV source balances are not independently
updated. Securities cash postings are generated into account replay and are never
stored as duplicate account events. Futures arithmetic remains in its existing
replay branches. Incomplete cash amounts carry an explicit unknown-balance mask.

FIFO lot partitions must conserve component shares, original costs and supplied
converted costs. Calculate the disposed portion once and derive its remainder;
do not independently scale both sides with a rounded ratio. Quantity validation
remains exact, including when a derived lot is reloaded at another Decimal precision.

`history_observations.py` stores dated observations and retains legacy scope reviews. `personal_performance.py` computes equity, external flows, money-weighted
returns and daily/exact time-weighted returns without Streamlit or network calls.
`personal_market.py` supplies provider observations with explicit adjustment
semantics. `history_ui.py` renders the optional workflows. Keep source-position
history separate from present-day ETF constituent expansion and hypothetical risk
backtests. Applying history establishes the ledger used for the resulting position;
new market data never changes its transactions.

History charts share a `HistoryCalculation` for one journal and observation
revision. `SecurityTimeline` advances the canonical FIFO replay once and retains
dated snapshots for out-of-order range queries. Separately dated charges must
keep their own cash dates; failed advances must preserve earlier snapshots.
Reuse selected events and cash flows across price-only dates, while retaining
exact interval starts for account-opening flows. Immutable observation files are
parsed once per exact byte version in a bounded cache. Financial evidence,
coverage checks and unknown amounts must remain identical to fresh calculations.
Category comparisons request TWR without computing unused annualized returns.
XIRR may reverse its discount polynomial to shorten derivative isolation, but
must still isolate all positive roots and verify the returned rate against the
original cash-flow schedule.

Performance checks must include a fresh browser session after a server restart,
as well as interval switches. A warm session cache does not establish acceptable
initial-load performance. Use synthetic ledgers for repeatable regression checks;
read-only inspection of a running portfolio must emit only timing metadata.


### Packaged performance benchmark

The **Packaged performance benchmark** Actions workflow exercises WebView2 on
Windows, Qt WebEngine on Ubuntu and WKWebView on macOS. It also drives Chromium
against each packaged server. The benchmark builds a disposable binary from the
release PyInstaller spec with an additional measurement hook. Only the benchmark
build contains the synthetic provider and timing probes.

The app leaves garbage collection to Python by default. Set Streamlit's
`runner.postScriptGC` to `true` to force a full collection after each rerun.
Explicit configuration files, environment options and command-line flags take
precedence over the app default.

The collection experiment compares the shipped default with forced collection
in the same binary. Automatic garbage collection stays active in both trials.
Each process makes five visits to the **Companies only** ranking under
**Exposure → Assets → Filters** and 80 Overview switches. Results include click-to-paint and settled times,
chart digests, collection counts and five samples of server resident memory.
Memory samples come from the Streamlit server PID after cleanup. Compare resident
memory within each OS because working-set accounting differs by platform.

Each runner compares two modes of the same binary. The navigation experiment
keeps persistent history and background refresh active in both modes. Its
reference runs the whole application when switching views. The candidate
renders the mounted Overview panel using the validated portfolio snapshot.
The job checks for repeated valuations and journal serialization on warm
switches and records their call counts per interaction. Workspace edits,
global controls, expired or changed quotes, and completed background updates
use ordinary application loading. The next panel interaction after one minute
also revalidates time-sensitive inputs. Idle navigation schedules no timer.

In the history experiment the reference bypasses
persisted history and background chart calculation. The candidate uses both.
Each pair starts with a new synthetic portfolio, then completely exits and
reopens the same workspace. Each process measures the first Allocation to
Performance switch, a range change with a download held open, and five repeat
switches. The second pair reverses the mode order. A cold launch here means
an empty application cache and a fresh process. The operating system can still
have executable or filesystem pages in memory.

Select the input portfolio with the workflow's profile input or the driver's
`--profile` option. All profiles use two years of invented EUR prices and 25
monthly buys per position. The small control has 12 positions and no ETFs.
The ETF-heavy profile has 24 direct equities and 24 held ETFs, with eight
snapshots each of 50, 500 and 1,500 constituents. The 16,400 constituent rows
include shared companies, direct/indirect overlap and eight partial snapshots.
The mixed-history navigation benchmark also opens Performance while purchase-date
FX is pending. All 48 positions have purchases on the same 25 USD dates and six
positions lack closes on 22 days. The driver releases the synthetic rates after
the first chart settles. It measures cold paint, background publication and idle
fades, verifies every purchase cost, and compares the rendered series before
and after publication. A separate cold visit adds four cash accounts and 2,920
daily deposits to the 48 securities. It checks every painted portfolio value
against the fixture's prices, shares and cash balance, then changes the range
to three months and back. The benchmark also counts how often a holding's
capital is recalculated between its purchases.

The ten-year navigation trial uses 24 equities, 24 ETFs, 5,856 purchases
staggered across each month, and four cash accounts with monthly deposits. It
opens Performance from Allocation, selects 3M, then All, and returns to 1Y.
The report records chart paint and settled times, checks every daily balance
including the unknown balance before the first cash opening, and counts
portfolio and single-member valuations during each range change. Historical closes
span EUR, USD and GBP with changing direct and inverse rates. The benchmark
checks the converted balances and bounds FX lookups by the currencies valued.
Of the purchases, 156 have estimated payments. The benchmark checks that the
gain summary retains its estimate qualification and counts how often the
calculation checks which positions those purchases affect.

The mixed-history profile uses the same holdings and prices. Some overlapping
constituents have only fund-local identifiers and company names. It also includes
4,000 archived monitoring observations and 24 invented provider sectors. After
the timed asset visits, the benchmark opens Themes & sectors twice, records the
first painted chart and settled frame, and compares every label and value.
It also measures the first and repeat opens of asset source details. It compares
the displayed sources across binaries and checks that opening and closing the
read-only dialog causes zero additional candidate portfolio valuations. The Exposure benchmark branch
uses mixed-history on push. It also runs a separate native pair with the
multi-account profile. That profile holds each of the 24 ETFs in four invented
accounts alongside 24 direct shares. Its 120 positions have 3,000 purchases and
87,720 price observations. Each listing has the same price history across its
accounts. This additional pair opens Assets once, enables **Companies only**
twice from Filters, then
repeats the Themes & sectors comparison with the same four-account scope. It
checks the source disclosure for all 65,624 ownership contributions and compares
every displayed sector label and value across binaries. It repeats the sector
visit with **Show tickers** enabled, checks that the Assets table gained a Ticker
column, and verifies that every sector amount matches the default view. After
restoring the default, it switches the grouping to Account and Investment. It times the painted charts
and populated tables, checks their row counts, and compares all four account
amounts and the 30 largest investment contributions across binaries. It then visits
Positions, Rebalance and Overview twice. Each visit records the first populated
frame, settled frame and journal read count. The comparison checks all 120
displayed position rows, the planning controls and the allocation chart data.

The `checklist` experiment measures Positions → History once after launch and
twice after returning to Holdings. One purchase in every fourth position has
unconfirmed fees. The other positions exercise complete return calculations.
Timing starts when the History control is clicked in the settled Positions view.
The renderer records the first frame containing all expected rows and the
settled frame. The comparison checks row identities, every cell and diagnostic
tooltip across visits and binaries, and counts checklist calculations. Pushes
to the exposure benchmark branch include a paired installed run on the
mixed-history portfolio. Select `checklist` in the workflow to run additional
pairs in both the installed renderer and Chromium.

The `market-chart` experiment opens a position's USD closing-price chart in
EUR after starting the app with saved prices and FX rates. It visits 1Y, 5Y
and Max ranges and repeats both longer ranges. Max contains 7,560 trading
days. Three dates lack FX observations. The renderer checks each omission,
every displayed date and converted close, and periods with different UTC
offsets. Each action times the first animation frame with a visible EUR chart
for the selected range and the frame where the app settles. It also counts
price and FX file opens and times conversions. Fresh saved prices must work
offline, and revisiting an unchanged range reuses both saved series.
Exposure benchmark branch pushes run the installed comparison. The workflow
also accepts `market-chart` with a listed-equity profile for both surfaces.

The `risk` experiment with the `mixed-history` profile uses 96 equities and
24 ETFs, including two distinct listings with the same long display name.
The first Calculate action should request the one missing adjusted history.
Expanding and collapsing the 120 × 120 matrix should reuse the calculation and
avoid a portfolio valuation. Each sample records request and calculation counts,
click-to-chart time, settled time and encoded label size. The candidate has a
label budget of 1 KiB per instrument, independent of the numeric matrix. The
driver compares all three displayed estimates and every correlation across
actions and binaries. Select this experiment to run it on both renderers.
The `risk-cold` and `risk-stale` mixed-history comparisons use 48 listings.
The `risk-cold` experiment starts with every adjusted history missing, including
the benchmark. It measures first chart paint, settling and peak simultaneous
provider requests, and verifies one acquisition per listing. Both binaries must
produce the same risk metrics and correlation matrix.
The `risk-stale` experiment dates every saved history and holds back a provider
correction until the candidate displays the cached matrix. It compares the
completed matrix and all three risk metrics with a synchronous reference.

Mixed-history navigation also exercises two background providers together on each
renderer. With Performance already open and a history download held pending,
the ETF worker receives an identical snapshot or a provider failure. The driver
checks the unread badge, then releases unchanged historical prices. It samples
the mounted chart for fades and replacements, counts portfolio valuations while
idle, and compares the financial series with the ordinary navigation run. These
results appear in the navigation artifact under `background_checks`. A third
case refreshes two equity quotes and a portfolio FX rate in
stages. It checks that Overview navigation and range changes reuse the complete
cached valuation, that switching through Positions preserves the same visible
total, and that releasing the last quote publishes the corrected total. It also
reads the on-disk quotes and FX rate before and after completion to verify what
a new application process would load.
Another case opens Notifications during a pending ETF check. It checks that the
failure appears inside the panel, its unread count clears, and the chart and
valuation stay in place while the panel opens, updates and closes.

The Exposure experiment builds both the pre-change reference and the current
application on each runner. With the ETF-heavy profile it times Overview to
the first populated Exposure table and two return visits, then opens a source
preview locally. It compares row counts and sampled row and preview contents
between binaries. Pushes to the Exposure benchmark branch also run the Overview
navigation experiment with the same installed candidate and portfolio profile.
Each platform artifact includes the Exposure results at its root and the Overview
results under `navigation/`. The Exposure results include first-table and settled-view
times. To run locally, pass `--experiment exposure --profile etf-heavy` and
`--reference` with the reference executable built with the same driver.

The history and navigation job summaries show median and nearest-rank p95 interaction times.
The JSON artifact retains every sample, including the click-to-first-drawn-chart
and settled-view measurements, server calculation time and time from driver
dispatch to the first server chart enqueue. The renderer times its own frames.
Server work is counted between ordered event-log boundaries for each action.
The driver and server use the host monotonic clock for the enqueue measurement.
Chart paint is sampled at an animation frame with a populated Plotly trace.
Launch time includes readiness polling and browser startup in browser mode.
Where the native shell exposes its animation completion, the artifact also
records the interval to usable Allocation. Compare within a platform and run.
Use the manual workflow’s pair count for longer runs before treating timing
differences as a release threshold.
The deterministic checks fail on a changed series digest, a miss on a primed
chart, an unexpected fade on unchanged data, or loss of the last complete chart
while background work waits for a slot or calculates a replacement.
The download stays blocked until the first chart and range change have been
measured. Refresh completion timings include status polling. The changed-data
trial deliberately delays the worker to verify interaction behavior, so use
this trial for correctness and compare first-click and repeat-click times for
latency.

For a local run, sync the locked window, release and browser dependencies and
install Playwright Chromium. From the project root, build the disposable bundle
and pass its native executable to the driver. On Linux, provide an X11 session
or use Xvfb. The output directory must be new.

```sh
uv run python tools/perf_benchmark/build.py dist/performance
uv run python tools/perf_benchmark/run.py dist/performance/portfolio-window/portfolio-window dist/performance-results
```

The chart and summary snapshots in a workspace's private `.cache/history-views`
directory are disposable. Their identity includes the ledger fingerprint,
observation revision, scope, period, currency, day, requested metrics and model
version. Bump the model schema when a calculation or coverage convention changes.
Only historical results belong here. Current quotes and today's gain fallback
continue to use their own current evidence.

## History playground

Create a separate, persistent example with invented holdings, buys, a sale, a
distribution, fees and cash contributions and withdrawals. `--market-prices`
downloads actual Yahoo Finance closing prices; omit it for deterministic invented
prices in offline tests. Invented trade dates use observed market sessions. This reads no user portfolio and refuses to overwrite a nonempty
directory:

```bash
uv run python -m portfolio_app.demo_history /tmp/portfolio-history-demo --market-prices
uv run streamlit run src/portfolio_app/ui.py --server.port=8527 -- --data-dir /tmp/portfolio-history-demo --demo --ignore-workspace-selection --skip-intro
```

This direct Streamlit launch uses the prepared history directory; the normal
`portfolio-app --demo` launcher creates its own fresh demonstration data.
Choose a free port and keep the playground separate from other sessions.
Restarting this command retains edits; generating another example requires a new,
empty directory.

Open **Overview → Performance** for total
value, opening capital plus net contributions, investment gain, annualized
money-weighted return across all recorded history. Positions with useful history
open directly on the **History** tab. Like other portfolios, the playground opens
on **Allocation** until you choose another Overview view. Both history views use
periods ending today.
**Edit transaction** opens the individual transaction form.

The demo includes exact flow-boundary observations for the portfolio and the
fee-free money-market holding. The equity holding has a money-weighted return;
daily TWR includes its recorded fees; exact event TWR additionally needs supported
event boundaries. Applying edited financial history recalculates affected results.

### Transaction CSV boundary

`transaction_csv.py` parses textual CSV facts and retains original evidence without
market access. `csv_transaction_imports.py` prepares a pure batch reconstruction;
`transaction_import_commands.py` revalidates revisions under the workspace lock
and publishes positions and history together with recoverable publication. The interface
renders the same preview that the save command recomputes.

Journal version 5 retains import provenance, correction lineage and void records.
Version 6 keeps explicitly declined CSV source variants in `kept_imports`. Each
kept receipt points to the previously saved source receipt. Only the original
`transaction_imports` collection supplies transaction authority and pending
coverage. Reuploads use normalized facts for both collections. When a user reconsiders
a kept variant, its earlier comparison remains in `kept_imports` and the accepted
receipt joins the current correction lineage in `transaction_imports`.
Older journals retain their semantics and remain readable. New position identities
and listing connections remain staged until application; publication recovers as
one holdings/history pair, never partially applied swap or transfer legs. Derived cash postings remain
unpersisted, and custody identity is separate from cash ownership.

Security replay owns non-cash swaps, in-kind income and asset fees alongside
existing FIFO history. Lot splits multiply before dividing to avoid avoidable
intermediate rounding; imported lot ordering retains execution time and explicit
ties. Monetary gain components distinguish analytical swap proceeds from purchase
payments and sale cash receipts. Scope calculations cancel internal movements
before requesting cross-boundary monetary evidence.

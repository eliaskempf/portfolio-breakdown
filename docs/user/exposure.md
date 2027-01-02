# Exposure and ETFs {#look-through}

Use **Search exposure** in **Assets** to find a name, ticker or ISIN. Expand an asset row to see how much comes from each holding. Search keeps the selected portfolio denominator. A fund with a saved breakdown also shows its constituents under **Position details → Details → ETF breakdown**.

## Read direct and indirect exposure {#filters}

In **Exposure**, Assets combines direct holdings and fund-derived exposure.
**Break down ETFs** starts enabled; supported funds start selected. Use
**ETF sources → Individual ETFs** to keep a specific fund whole. For a long
list, search by fund name or ISIN. Searching leaves your choices intact.
Unsupported, missing or disabled breakdowns remain whole instruments. Expansion
never creates owned positions or changes quantities and strategic categories.

Each constituent contribution equals the fund position's reporting-currency value times the
stored constituent weight. Matching identities combine direct and indirect value;
source details preserve account and portfolio contributions. Source-position
filters apply **before** expansion. In Filters and Themes & sectors, **Portfolio category** uses the saved path of each source position, including fund positions whose constituents are displayed. Search hides resulting assets without changing
the selected source scope's percentage denominator. Hierarchy navigation drills
into the resulting allocations. Missing source valuations keep full-selection
percentages unavailable.

Classifications use local taxonomy paths, with provider metadata as fallback.
Unclassified is a lack of labels, not a missing price. Company-country geography
is not revenue exposure; listing currency, exchange and fund domicile are not
substitutes. Country coverage uses the selected portfolio as its denominator at every
drill-down level. At a country or an unspecified-geography entry, **Classification
source** identifies the evidence for the assignment. Choose an asset under **Source
holdings across all geographies** to see its direct and fund contributions across
all its assigned countries within the selected portfolio. The stock-only view
excludes non-equity sources and reports unresolved coverage separately.

The app groups countries using [UN M49](https://unstats.un.org/unsd/methodology/m49/)
and matches two- and three-letter codes using [Debian iso-codes](https://salsa.debian.org/iso-codes-team/iso-codes).
The United States has its own group. Taiwan appears in Asia, and Antarctica
stays under unknown geography. These rules apply after the app identifies
the country of an asset.

The Sector view distinguishes **No business sector** from **Unclassified**.
Explicitly identified money-market exposure, precious metals, crypto and cash appear under
the former, with separate subcategories. They remain in the portfolio denominator.
Unknown company sectors, unsupported fund breakdowns and uncovered ETF weights
remain Unclassified. Saved sector labels and provider sectors take precedence;
custom themes are not automatically assigned.

## Futures and exposure measures

With futures or leverage enabled, Exposure opens the same Assets table with
**Market exposure** selected. Contributions from direct holdings, ETFs and
futures proxies combine under the same company. Expand the row to distinguish
those channels; details retain proxy dates, methods and unresolved weights.
Proxy composition is approximate, not a claim to own the index constituents.

**% of selected exposure** uses the signed exposure of the selected source scope.
**% of portfolio equity** uses whole-portfolio net equity and can exceed 100%.
Cash contributes to equity but has zero market exposure. Shorts remain negative;
nonpositive or incomplete denominators make composition percentages unavailable.
Charts use signed bars where an area chart would obscure negative contributions.

Under **Data & settings**, **Analysis measure → Funded value** uses the same
controls to inspect funded holdings, cash and claims. Futures capital remains at
source level rather than being attributed to proxy companies. Notional never
becomes wealth, a gain or a purchase budget. Ordinary portfolios without leverage
retain their existing funded look-through presentation.

**Look through funds & futures** controls expansion when futures are present.
The linked ETF's choice under **Individual ETFs** also controls its use as a
futures composition proxy. A collapsed future retains its full signed exposure.
Source filters do not remove the proxy metadata needed to analyze a selected
future when its companion ETF is outside the source scope.

Open **Data & settings → Futures proxies** to see each active product's ETF,
ISIN and holdings date. A link on the contract takes precedence. Otherwise
FMWN, FMWO and FMWB use Xtrackers MSCI World. FMEU uses iShares Core MSCI
Europe (IE00B4K48X80). FXXP uses iShares STOXX Europe 600. FESX and FSXE
use EURO STOXX 50. FDAX, FDXM and FDXS use DAX. FTUK uses FTSE 100.
These holdings snapshots follow the ETF refresh settings and require neither
an API key nor an ETF position.

For other listed products or a different source, enter the ISIN of a physical,
unleveraged ETF. Check that it tracks the same index. The app checks available
holdings data and relies on you to confirm the benchmark. Clear the override to
restore the default. Until a usable snapshot is available, the exposure stays
at index level. Closed expiries leave the breakdown once both their notional
and outstanding claims are known to be zero. Their trade history is retained.

Assets opens without a chart. Lists above 200 assets use 100-row pages; sorting,
search and percentages use the complete selection. The optional company chart
shows at most 30 contributions by absolute amount. Theme charts initially show
categories; large individual-asset charts use bounded bars. Detailed provenance,
company scenarios and source tables are prepared when opened.

Ordinary equity funds use their current value as the exposure basis, excluding
explicit cash. An unsupported constituent type does not invalidate that fund
total: its weight stays in **Other**, with the original security named in
provenance. This is unresolved attribution of the fund's exposure, not a computed
delta or notional for a right, warrant or other underlying derivative. Explicit
leveraged/inverse fund factors take precedence; unknown leverage remains unknown.

When the fund's exposure basis itself is unknown, or valuation is missing,
**Why is exposure incomplete?** identifies the source and constituent.
Overview and collapsed fund rows retain **Known exposure** subtotals; their
charts show resolved contributions only. The full total, composition percentages
and leverage ratios remain unavailable where they require the unresolved amount.
An unknown contribution is never treated as zero or silently reclassified.

## Understand Other and dates {#other}

Constituent weights are fractions of the **whole fund**. In an invented 80%-covered
snapshot, named holdings retain 80% and the remaining 20% stays **Other**. The
app does not scale named constituents to 100%. Other can represent a partial
snapshot and is not automatically an error. Check the source interpretation and
holdings date before drawing conclusions from a large residual.

To inspect these weights, select an asset in **Exposure → Assets**, open its
details, then expand **ETF breakdown** and select **Holdings**.

[![Offline demo fund breakdown showing the holdings date, synthetic source, 98.50% coverage and a 1.50% Other row.](assets/demo-etf-breakdown.png)](assets/demo-etf-breakdown.png)

*Synthetic offline example: named constituents cover 98.50% of this invented
snapshot; Other retains 1.50%. Fund allocation is a percentage of the whole fund.
Selected ETF exposure is the corresponding amount from the selected fund position.
These are invented weights, not actual issuer holdings. Open the image for detail.*

A source's holdings date differs from a download/check time. Automatic checks
normally consider snapshots at least one day old, with one attempt per fund per
24 hours after a successful check. Failed discovery/refresh attempts can retry
after five minutes when the app is next used; provider fixes trigger an immediate
retry of failures saved by older adapters. Repeated reruns do not repeatedly hit
the provider. The threshold can be set from 1–30 days or automatic checks disabled.
**Refresh ETF holdings now** bypasses the throttle. Failed updates retain prior
snapshots; a fresh check may return the same old holdings date. Snapshots older
than seven days retain a recency notice. Price refresh and ETF refresh are separate.
The app must be running for its background checks.
While a refresh runs, **Notifications** shows its progress separately from alerts.
Progress does not count as an unread notification; saved snapshots remain usable
until the completed update is loaded.

If a holdings or substitute basket file changes during a download or after a preview, reload the fund before updating it. The app can repair a previously damaged snapshot when the issuer supplies the original data again. Before replacing a changed CSV at the same path, it keeps a private recovery copy in `etfs/.backups/`.

## Set up and inspect a source {#sources}

Open **Exposure → ETF sources**. **Refresh** shows the holdings date, the
original retrieval time when available, and the most recent check and attempt
for this source and snapshot. An older check without a matching source can
still limit repeated requests. It cannot confirm the current holdings.
Successful automatic checks normally run at most once per day. A failed or
interrupted check can retry after five minutes. Saving an additional verified
identifier alone does not count as a new holdings check.
Use **Saved breakdowns** to inspect source links and coverage even when
position prices are missing. Select an asset in the analysis to see its
contributing positions and ETF breakdown.

Automatic discovery covers supported physical equity/bond products from official
iShares, Xtrackers, Amundi, Vanguard and State Street/SPDR feeds, plus reviewed
overnight-rate funds and existing explicit integrations. These are shared provider
adapters, not a list of individually configured ETFs. Coverage depends on each
provider’s published catalogue, replication method and export format.

The ISIN is authoritative. WKN and listing searches need a unique
issuer-confirmed match. If two funds share a ticker, hiding one fund does
not resolve the ambiguity. Check the share class before supplying an ISIN.
Use **Set up a breakdown** with an official iShares, Xtrackers, Amundi, Vanguard
UK professional, or State Street/SPDR product page when automatic discovery
cannot resolve it. Names and bare tickers are insufficient.
Bare `SMH` is the US-listed fund, not a UCITS listing.
The verified Xetra listings `EXS1.DE` (DAX) and `EUNA.DE` (Global Aggregate Bond)
are available by ISIN in search even when live search omits the ETF listing.

Amundi uses the exact ISIN in its product API; Vanguard and State Street use
issuer catalogues and recheck the share-class identity. Vanguard holdings are
collected across all pages before publication. Refresh reconstructs the adapter
from the saved product page, so newly discovered funds remain refreshable.

When a fund holds the same equity on multiple listings, the importer combines
their weights under one ISIN before ranking holdings. It checks distinct SEDOLs
for Vanguard and State Street, or distinct issuer ticker and currency pairs for
iShares and Amundi. The saved holdings CSV retains individual weights and listing
details in `source_listings`. Conflicting metadata or ambiguous duplicates block
the update. Different ISINs remain separate securities.

Published whole-fund weights are preserved. When full weights exceed 100% only
because of small published rounding, a labeled view of up to ten top holdings
keeps the rest in **Other**. Amundi compositions containing cash borrowing or
unsupported security types also use a labeled partial view. No weights are
rescaled to hide these limitations. Vanguard derivatives and rights are excluded;
short security positions are rejected. Trading-country metadata is not substituted
for company country, and missing issuer, currency or rating data remains unknown.
Malformed, truncated, mismatched or unsupported exports retain the previous
snapshot. A provider name alone does not guarantee support for every strategy.

For Global Aggregate Bond EUR Hedged, iShares publishes many more than ten
holdings. The app's top-ten fallback applies when the exported market values do
not reconcile with the published whole-fund weights; it is an app limitation,
not a claim that the issuer only supplies ten bonds. The rest remains **Other**.

For a physical fund from another source, supply a normalized UTF-8 CSV, exact
fund ISIN, holdings date and asset class. Required columns are
`constituent_id,name,ticker,isin,weight`. Weights use fractions, not percentages.
Bond/money-market rows additionally need `instrument_type`; optional metadata
includes issuer, country, market currency, ISO maturity and credit rating.
Review identity, coverage and interpretation before **Save breakdown**. A manual
CSV disables provider refresh for that snapshot and clears the previous
issuer status from the view. Saving a reviewed official source re-enables
refresh. A draft belongs to the selected workspace, position and share class.
Changing any of them or editing the inputs requires a new preview. The app
keeps draft uploads in memory until saved.
For a recognized synthetic fund, use its official product page. Its substitute
basket cannot be imported as the fund's physical allocation.

The Amundi Europe Momentum integration is explicitly a same-index iShares proxy,
not the actual Amundi holdings or an exact index file. Proxies approximate
allocation and must remain labeled. Unverified synthetic compositions stay whole.

## Bonds and overnight-rate funds {#bonds}

Physical bond funds offer Summary by issuer, country, denomination currency,
maturity and credit quality, plus individual securities under Holdings. Different
bonds stay distinct from one another and from the issuer's equity. Maturity bands
use the snapshot date. Unknown metadata stays unknown. Published aggregate ratings
are not assigned to individual bonds. Duration, yield and other provider metrics
retain their own dates. Denomination currency does not measure hedged net FX risk.

For iShares Core Global Aggregate Bond EUR Hedged (`IE00BDBRDM35`), an export
that cannot be reconciled as complete falls back to its ten largest published
bond positions. Their whole-fund weights are preserved; **Other** retains the
rest. Coverage and partial summaries are labeled explicitly. Missing ISINs use
provider-specific identities, without guessing price tickers or merging issuers.

XEON's economic view represents its EUR overnight-rate benchmark. Its actual
substitute basket is available with signed weights under **Substitute basket**.
The basket does not enter portfolio company, country or bond allocations.
Economic representation and basket coverage are separate. Provider cash netting
can form a net liquidity pool without a country/currency assignment; it must not
be read as extra equity exposure. Unsupported net borrowing is rejected.

Verified overnight-rate economic exposure is shown separately as **Money market**
in Geography, including when the ETF is shown whole. Substitute-basket countries
do not describe this exposure and are excluded.

Amundi Smart Overnight Return uses the same separation: its economic view is EUR
overnight-rate exposure to the **ESTR Compounded Index**, while available top
substitute-basket holdings appear separately at their published weights. Basket
coverage is partial and never rescaled. This fund's benchmark does not include
XEON's +8.5bp spread. A changed provider identity, benchmark, currency or replication
method requires review rather than silently changing the economic interpretation.

## Company ownership

The **Assets** table already combines direct and indirect exposure. For a ranking
limited to companies, choose **Exposure → Assets → Filters → Companies only**.
The table shows direct shares and fund contributions side by side. Suppose you own €300 in a
company’s shares and €10,000 in a fund that invests 2% in the same company.
Your total exposure to the company is €500.
Expand the company row to see the two contributions. Source scope, individual
fund choices and company identity rules apply. Additional category exclusions
remove source positions before look-through. Search by company name, or by a ticker
or ISIN present in the holdings data, to narrow both the ranking and its source rows.
Searching keeps the percentage denominators and unresolved coverage unchanged.
In Geography, search by region, country, asset name or ticker. Geography results
keep the selected portfolio denominator. In Themes & sectors, use source filters
and hierarchy controls.

This is a funded-ownership view: stock-universe percentages include unresolved
equity residuals, while portfolio percentages use the selected source scope
before the additional exclusions. Unknown totals leave percentages unavailable.
The coverage figure’s help explains how shares are matched to companies. Open
**Holdings without a company breakdown** to inspect unresolved exposure, or
**Company exposure by source** for the full contribution table. Futures
notional is excluded from funded company ownership.

## Liabilities and leveraged funds

In **Rebalance → Targets**, legacy EUR workspaces expose **Recorded liabilities
& leveraged funds**. Add or select a liability by name, enter its account/lender
and outstanding EUR balance, then save. Blank means unknown; zero means a known
zero balance. Editing preserves its identity. Choose **Remove liability** to review the named record before confirming removal. Debt adopted into the account journal is managed under
**Futures → Cash & financing** instead.

The same named ETF editor is used for fund factors throughout the app. Select
the held fund and optional unlevered reference by name; retain the dated source,
signed factor and reset convention. Saved factors whose holdings are unavailable
remain visible for review and explicit removal. Other liabilities, factors and
target policies are preserved when saving an individual record.

## Review company merges and display groups {#merges}

**Company merges** uses shared security identities and reviewed equivalences.
Where identities are missing, estimated normalized full-name matches are marked
`*`; these are not issuer verification. Inspect source names, identifiers, funds,
dates and match method. **Undo merge** keeps a group separate; **Restore merge**
combines it again. Choices are saved privately. Merging values does not change
owned positions or multiply exposure by ADR receipt ratios.

The optional **Group SMH with related stocks** is a display group containing the
whole selected UCITS fund and selected direct stocks. It follows the fund's labels;
other ETFs can still expand. Effective exposure retains original contributions.
This grouping does not change saved holdings, targets or buy-ins.

## Compare overlapping labels {#labels}

In the label comparison controls, a selected label includes descendants. If an
asset matches several selected labels, explicitly choose **Split equally** or
**Count in each label**. Splitting divides matching value into a 100% allocation;
counting includes the full value in each matching label and percentages can total
more than 100%. Overlap uses bars rather than a pie/sunburst implying a partition.
Coverage identifies value outside the selected labels. AI theme membership
indicates a business role, not a measured percentage of company revenue from AI.

## Estimate a stock’s contribution to wealth

In **Exposure → Assets**, expand a stock or company row to see its contributing holdings.
Select **Details** at the right edge of the row to open **Contribution**. The **Sources** tab
contains the full list. Both actions are also available in **Companies only**. The period control uses the same calendar ranges as Performance: 1M, 3M, 6M, YTD, 1Y, 3Y, 5Y and All. It opens on **All**, showing gain since the first purchase and return on purchase cost.
The combined amount and its direct-share and ETF-derived components cover the
dates shown, through at most yesterday’s close. If that date is still open at a
required stock or FX venue, All shows the last common completed date and includes
purchases and sales through that date.

Each daily estimate multiplies the opening value of the selected position by
the stock’s weight and its dividend- and split-adjusted return in the reporting
currency. Direct shares have a weight of 100%. Applied, dated security balances
determine the shares held at each close. Buys and sales change exposure on
subsequent days. Direct shares use the same listing's as-traded close and adjusted return.
For ETF opening values the app prefers a dated position price and falls back
to the fund's historical close. A saved closing FX rate carries across market closures.
The app uses historical market FX when a saved rate does not cover the date. A merged company can include
several securities, each with its own return. A split can appear on different dates in
the ledger and the market history. The estimate reconciles the share counts when the
records establish the same split. An unresolved difference interrupts coverage.

An issuer’s local constituent ticker can name another company on the price feed.
Live estimates require an identifiable market listing. For an ISIN-less row in a manual
holdings CSV, an explicit `yahoo_ticker` can identify the intended listing.

The selection includes direct shares and enabled physical equity ETFs whose disclosures identify the stock. A former ETF holder appears when a dated disclosure covers part of the selected position’s period. An ETF with no evidence of holding the stock is omitted. Source
filters and **Show sold positions** affect which positions participate. Fund
currency hedges, fees, tax, trading differences, leverage and futures proxies fall outside the
estimate. ETF contributions describe part of the fund’s movement and are never
added to portfolio, category or position gains.

A holdings snapshot can support opening weights from its holdings date for up
to 31 days, or until a newer snapshot takes effect. ETF refresh preserves the
last published revision for each superseded date going forward. A legacy
workspace starts with its active snapshot. A stock missing from a partial
breakdown has unknown weight. Each amount uses its latest continuous covered
interval. When coverage differs, the combined amount uses the overlap, and
**Coverage by source** shows independently supported estimates. Missing inputs
leave gaps. A portfolio with only current balances needs applied, dated holding
quantities before a historical contribution can be estimated.

**All** shows the estimated lifetime gain and **Return on
purchase cost** for the selected sources. This view needs a dated history
starting at zero, with each buy and sale recorded. A nonzero opening snapshot
alone cannot establish what happened before it. If a source lacks history, its
lifetime gain and the combined lifetime gain are unavailable. A labeled subtotal shows gains from sources with complete purchase histories
and uses the costs of those same sources for its percentage. For an ETF with an incomplete lifetime history, the table also shows its gain over the latest continuous period supported by dated holdings, balances and market data, when available. That period has its own dates and is excluded from the lifetime subtotal and return on cost. On shorter ranges
a subtotal requires identical covered dates. When dates differ, the view lists
the sources individually.

Recurring purchases increase the share count from the purchase-day close.
For lifetime direct gain the app also includes the difference between each
execution and that day's close, including on sales. ETF gain uses the fund
units held at each close and the stock weight then in effect. The app estimates
attributed purchase cost by adding every gross direct purchase and the stock's
share of every ETF purchase at its purchase-date weight. A €500 ETF purchase
at a 4% weight adds €20 to that stock's purchase cost. Rebalancing changes
subsequent exposure without adding investor purchase cost. Sales retain earlier
gains and leave cumulative purchase cost intact. The percentage is cumulative
estimated gain divided by attributed purchase cost, before fees and taxes.
A missing or zero denominator leaves the percentage unavailable.

# Import holdings and transactions {#import}

Open **Positions → Import** and choose the file you have. **Transaction CSV** reviews dated transactions. **Statement PDFs** asks for the existing holding and opens its Consorsbank buy/sale statement review. **Holdings snapshot** initializes an empty portfolio from a current holdings report. The same PDF review is available in the holding's **Transactions** view.

**Positions → Import** opens transaction import. Transactions can be imported into
an existing or empty portfolio; review their mappings and reconstructed balances
before applying. See [Import transactions](#transactions).

Choose **Holdings snapshot** to initialize an **empty portfolio** from a current
holdings report. For replacement balances in existing positions, use
[Update balances](positions.md#balances). Neither import performs ongoing synchronization.

## Export and review {#review}

FinanzManager-compatible column recognition is provisional: no specific tester
export/version has been verified. Look for a current depot/holdings report and
**Bericht exportieren**. Available formats and columns depend on your version.
Use CSV, delimited TXT/TSV or Excel XLS/XLSX. QIF and PDF are unsupported.

1. In **Positions**, choose **Import → Holdings snapshot** and upload one or more files, for example separate depot reports.
2. Check worksheet, header row, delimiter, encoding and German/English number
   formatting. Inspect the preview before trusting suggested mappings.
3. Map instrument name and quantity. When both Bank and FinanzManager quantities
   exist, explicitly select the intended source. Exclude headings and totals.
4. Confirm quantities are shares/units and prices are amounts per unit. Convert
   nominal bond amounts and percentage quotes before import; the app does not
   infer that conversion.
5. Enter **Holding as of** for each file whose closing balances you can verify.
   A blank date retains undated summaries with limited performance coverage.
   The report’s unit price has a separate date. Optionally map identifiers, account,
   costs and dated snapshot prices. Review
   warnings and resolve duplicate positions. Names alone never merge instruments.
6. Choose **Import reviewed positions** to save accepted fields. Use allocation
   setup afterwards; targets and classifications are not inferred from the report.

A dated row establishes an opening in **Transactions**. Saving it creates no
purchase or payment. For transactions on or before that date, review the
replacement of the opening or exclude overlapping records. A file starting
partway through ownership needs a supported earlier starting balance.

Costs may be average per unit **or** total cost of the remaining holding, with
an acquisition currency. Leave unknown values blank. A WKN is not a quote ticker.
An export price needs its date, currency and unit convention. It remains a manual
snapshot, not an automatically refreshing price. Foreign snapshot prices use
available FX, not historical FX on the export date; missing FX leaves value unknown.

Uploads and drafts remain in session memory through tab navigation. Cancel,
completion or workspace switching clears them. Cancel writes no holdings.
Accepted fields are saved locally with revision checking and private backups.

## Connect a live listing later {#live-listings}

Open **Positions → More actions → Connect live prices**, select the imported instrument, search
for a listing, and review the proposed price source. The picker can preselect a
matching ISIN or ticker. You can choose a different listing before confirming.
The list shows identifiers alongside repeated names. When there is more
than one saved instrument, choose one before searching. Existing ISINs
and known instrument types must match in every account. If necessary,
correct the classification in **Edit position** before connecting the listing.
Missing results do not invalidate the saved position. WKN-only or ISIN-only
holdings can remain unpriced until a suitable listing is available.

Linking can retain the dated manual price. Explicitly choose the switch to live
pricing to clear manual prices across all account positions for that instrument.
Quantity, buy-in, identity and allocation assignments stay saved. A connected
ticker is not a guarantee that quotes will be available.

ETF discovery can separately use issuer-confirmed identity to install a
[breakdown](exposure.md#sources); import review itself stays offline.

## Import transactions {#transactions}

### Transaction CSV

Choose **Positions → Import → Transaction CSV**. To prepare trades in a
spreadsheet, choose **Download CSV template**, fill in the rows and export a
UTF-8 CSV with commas between columns. Excel workbooks are supported only
for holdings snapshots. Upload the transaction CSV, map its
assets to existing holdings or new positions, then review the transactions and
forward-reconstructed balances. New positions are created only when you apply.
An optional price listing connects normal current and historical market data.
If new details conflict with an import suggestion, choose a verified
listing again or leave the price source empty for a new holding. Missing
search results alone do not remove a previous selection.
Existing holdings are matched by identifier, name, ISIN or ticker; crypto symbols
also match ticker pairs such as `BTC-EUR`. Ambiguous matches require a choice.
New assets receive exact listing suggestions, preferring the reporting currency.
Crypto listings are checked for that currency in mixed portfolios too; other
quote currencies remain available when no matching pair is found.
Click the price-listing field to open its searchable popup. Suggestions appear
immediately, with the reporting currency first; type a name, ticker or ISIN to
search in the same popup. Each result shows its ticker, currency and exchange.
Choosing a result updates the field and closes the popup. Escape or clicking
outside keeps the previous selection. Suggestions, names and types
remain editable; listing changes are saved together with applied transactions.
The listing label identifies the quote pair; its quote currency is not added to
the holding name. **Holding** selects the destination. If names match, check
the account and ticker. Short lists show the choices together. Search longer
lists in the row. Select **New position** to enter a name beside the choice.
If a chosen holding disappears during review, choose the destination again.

The price-listing popup selects the market-data source. Edited names survive
listing changes and navigation. A listing choice stays with its instrument
details for this destination in this import. If the details are lost, choose
the listing again or explicitly select **No price listing** when available.
Review suggested types under **Asset types & categories**. Each new holding has a separate
**Category** choice, initially **Unassigned**, using the portfolio's leaf categories.
This also assigns fully sold holdings and their retained history. Type and price
listing never choose a category automatically. Existing holdings keep their
categories and targets; new position targets remain undecided. Category choices
survive **Edit selection**. If categories or targets change during review, reload
and review again; an unavailable category must be changed explicitly before
application. Create categories in **Rebalance → Targets** when needed.
Choose which transactions to include in the upload table. **Review against portfolio** compares your selection with your current holdings.

Before upload, there is no review to cancel. After upload, **Discard** clears
the file and unsaved choices and returns to the import type picker. Changing tabs retains
the draft. After **Apply import**, **Reviewed transactions applied** confirms
the save. You can then open **Positions → Import** for the next file.
Discarding a review leaves previously saved transactions intact.

The template has seven columns:

| Column | Meaning |
| --- | --- |
| `reference` | Stable unique reference across your transaction files; retain it when correcting a row. |
| `date` | Transaction date, `YYYY-MM-DD`. |
| `type` | `buy`, `sell`, `income`, `fee`, `exchange`, `transfer_in`, `transfer_out`, or `opening`. |
| `asset` | The asset to map to a holding. |
| `quantity` | Positive units; zero for cash income/fees. |
| `amount` | Trade consideration excluding fees, income value, external transfer value, or starting acquisition cost. Blank means unknown. |
| `currency` | Currency of the amount. |

When a file repeats a reference with identical transaction details, the review
shows the first CSV row and each skipped copy under **Repeated CSV rows skipped**.
Give separate trades their own references, including fills with the same date,
quantity and price. Different details or a mix of supplied and omitted order
for one reference block the upload. Check the indicated
rows against the broker record and upload the corrected file.

Optional columns are `fee`, `fee_currency`, `fee_asset`, `received_asset`,
`received_quantity`, `acquisition_cost`, `acquisition_currency`, `order`,
`estimated` and `note`. Exchange rows need the received asset and quantity.
In-kind income adds units; cash income has zero quantity. A fee with positive
quantity is paid in that asset; a cash fee has zero quantity and a monetary amount.
For a transfer in, `amount` is its boundary valuation and `acquisition_cost` is
its carried basis. These values need not match. `opening` is a starting balance,
not a purchase or contribution. Split and tax events are also supported.

Omitting the optional fee column declares no additional fees. If included, blank
fees remain unknown; enter zero when none were paid. `estimated=yes` marks supplied
amounts as estimates. Do not use zero to represent an unknown value. File order is
the initial order for same-day transactions; supply `order` when a different
execution order is known. Dates are not converted into invented execution times.
When dependent transactions on one day come from separate files or incompatible
clocks, **Review same-day order** shows the affected entries before balance
review. Enter distinct order numbers, earlier first, and choose **Use reviewed
order**. Original timestamps remain retained; PDF statement times without a
timezone are never treated as UTC. Already applied history keeps its accepted
order until an explicit review changes it.

Below the asset mapping, select the transactions to include, then choose **Review against portfolio**.
**Save upload for later** keeps the entire upload as evidence without applying it.
Choose **CSV row** to see
its original reference, exact amounts and valuation details.
Mapped transactions appear in the usual Transactions view. Saved imports for new
positions can be reopened from the import screen. **Review against portfolio**
opens a dialog showing the effect on your holdings. Choose **Edit selection**, press Escape
or close the dialog to return to the checklist with your choices, mapping and name edits.
**Apply import** saves the reviewed holdings and history together.
For assets without a recorded starting balance, it previews zero holdings before
the first movement and states that assumption beside the apply actions. Applying
confirms that starting point. If the export begins after you already held assets,
choose **Earlier holdings** under the named starting balance and supply an opening balance in
the CSV or the holding's History before applying.
The ending reference is only a comparison; it never supplies a balancing opening.

**Review against portfolio** shows the same figures whether you review the CSV
now or save it for later and open **Transactions**. **Quantity** includes all
remaining units. **Remaining cost basis** includes their acquisition costs and
purchase fees. **Average cost per unit** divides that basis by the full quantity.
For example, 10 units bought for €100 and 2 reward units with a recorded basis
of €30 give a total basis of €130 and an average of €10.83.

When the purchased units differ from the full holding, expand **Purchased units
only** to see their quantity, total cost and average buy-in (€10 in this example).
This includes units bought with another asset. Disposals and fees paid in units
remove the oldest units first. A partial value covers documented purchases when
the origin of other units is unknown. A summary cost alone cannot establish
which units were purchased. Unknown purchase amounts remain unknown.

For versioned CSVs that record only the incoming side of an exchange, use
`exchange_receipt` with the incoming lot's acquisition cost. If the exchange
already appears as a two-sided swap, it already supplies the purchased lot.
Use `unpaid_receipt` for inventory confirmed or explicitly assumed to have no
payment. Its acquisition basis and external-flow valuation remain independent.
Ordinary `inventory_in` leaves the purchase origin unknown.

The final apply action accepts the displayed reconstruction; a matching balance
does not itself prove completeness because missing movements can cancel out.
The checklist identifies similar entries and includes them by default. Compare their CSV rows. When two entries represent the same trade, clear **Include** on the extra row, then choose **Remember as duplicate**. Applying records that decision for later uploads. For a temporary skip, clear **Include** instead.
Different recorded execution times distinguish otherwise identical transactions.
When either entry has only a date, matching economic details still appear in the
similar-transactions group.

**Apply import** makes the reviewed ledger authoritative for the resulting
holdings in a single save. The **Transactions to import** checklist controls the After columns. Clear a transaction to defer it. Linked source rows share one checkbox. **Include by holding** changes those same checkboxes in bulk, including any exchange or fee involving the holding. A mixed checkbox means some selectable rows are included. Bulk selection skips remembered duplicates. Use **Undo duplicate decision** to make those rows selectable again. Selecting **CSV row** opens the exact source fields. Estimates appear beside the affected amount. Missing values and their effects are visible during review. You can return to mapping and resume the same selection. Upload the original file again to import deferred rows.
A note below the comparison names each holding whose cost basis includes an estimate and lists the relevant date or date range when available.
Missing prices or amounts still limit their dependent metrics. Application replaces the managed balance; it does not add the same
trades to the existing snapshot again.

The **CSV reference** on the selection screen and saved imports comes from your file.
For versioned CSVs it shows the transaction’s supplied `event_id`.
In **Saved imports**, the Import picker shows the date range and can identify
a versioned source by its supplied name. Other sources use numbered labels.
After import, choose **Edit** on the row in **Transactions** to see its CSV
reference. The reference stays with the transaction after edits.

After import, use the normal **Transactions** list to edit or remove entries,
regardless of whether they came from CSV, PDF or manual entry. Exchanges, transfers
and fees paid from another asset are reviewed with all affected holdings. Original
evidence remains retained. Reimporting the same references does not duplicate
transactions or undo later edits/removals. Moving rows within an export keeps
their previously accepted order; use an explicit `order` to correct chronology.
For a changed source row, choose **Keep current** to preserve the saved transaction,
including a later edit or removal, or **Use correction** to review the incoming changes.
Complete each choice before saving. **Save decisions** remembers the choices when
every changed row is kept. Mixed batches save the decisions with the other evidence
or applied transactions. The same source facts are recognized on later uploads.
A further change to those facts requires a new choice. To revisit a saved choice,
open **Saved imports → Reconsider kept correction**, choose the source revision
and select **Use correction**. Review the current history before applying it.
Discarding the review before
saving leaves the earlier decisions in place. Economically similar rows from different sources require a
review rather than automatic deletion.

Prepare wallet/staking movements and personal approximations before import when
one asset-level history is sufficient. Preserve fees and income once, and retain
unknown facts as unknown. The application does not infer economic meaning from
export labels. Older transaction formats, checkpoints and unresolved inventory
records remain readable for compatibility. The separate asset-history diagnostic
is retired; all results use normal history, daily TWR and annualized XIRR.

# Positions and buy-ins {#positions}

Positions opens on the holdings list. **Add position** and **Import** sit beside it.
**More actions** contains balance updates, price connections and
accounts. **Back to positions** restores the list view, search and sort.

Lists, targets and trade previews use your **Short display name** when set.
Otherwise the app shortens common company and fund names. Similar names can
show share classes, accounts or tickers to distinguish the holdings. The
instrument editor retains the full name.

## Cash accounts

Choose **Positions → Add position → Cash account** for a checking account, savings
account (including high-yield savings), or term deposit. Enter a custom name,
currency, opening date and balance. A term deposit can also have a maturity
date. If the cash is already in a holding, choose it under **Opening balance
source** to count it once.

A single category named **Cash** is preselected. When several branches have
that name, choose the full category path. You can leave the account unassigned,
choose any other category, or create **Cash** when it is missing. The new
category is saved together with the account.

Overview shows the account balance in the selected category. Open the account
from Overview or Positions for its native balance and dated transactions with
running balances. Use **Record transaction** for a deposit, withdrawal, transfer,
interest, fee or tax. Select a statement row to review a correction or reversal.
Use **Edit cash account** to change its name, type or category, or to correct
the opening balance or its date. An adopted
cash holding supplies its own opening amount. Moving the opening date earlier
includes the account in portfolio performance from that date.

An opening balance establishes the starting value on its date. Deposits and
withdrawals change contributions. Posted interest changes gain. For example,
an invented opening balance of €1,000, a €200 deposit and €5 of interest
result in a €1,205 balance and €5 gain. Use **Transfer** for money moving
between two tracked accounts in the same currency. The payment appears in both
accounts and leaves whole-portfolio gain unchanged.

Savings contributes to portfolio net equity and to its category’s share in
capital rebalancing. **Rebalance → Plan** holds account balances and pending cash claims
fixed. Enter additional money in **Contribution** to budget for purchases. Choose a named account under **Funding source** to preview purchases from its
posted balance. **View impact** includes the resulting debit.
Broker margin uses the cash and
collateral in the relevant brokerage account. A maturity date is informational;
enter the actual interest and transfers when they occur.

## Record a purchase {#purchases-single}

Choose **Listed investment** for a stock, ETF, ETC or crypto holding. **Positions → Add position** opens the purchase form, including during guided setup.
Enter the original trade date, even if it predates your first use of the app.
For a file of trades, use [Import transactions](import.md#transactions).
Choose the investment, enter its trade date, quantity bought, unit price, trade
currency and fees, then choose **Save purchase**. The total paid includes fees
once. Saving creates the position and its applied buy transaction together;
no separate review or history-application step is needed.

The same search finds new listings and saved investments, including names
without a ticker. A **Held** result uses the existing instrument. For a new
purchase, check **Purchase destination**. If several holdings match, choose
one or enter the exact account before searching. Choose **New account / holding**
to start a separate balance. The account, category and target stay visible and
read-only for a purchase into a saved holding.

An undated balance may already include the purchase. **Save and review**
records the trade for review before it affects the balance. If the purchase
is new, choose **Record as new purchase** and confirm the earlier balance.

Use **Category** for allocation targets and rebalancing. **Portfolio / sleeve**
is an older label that can separate holdings within one account. Exposure
can filter on that label when there is no category tree. You can keep using
existing labels without assigning them to new positions.

In a position's **Transactions** view, choose **Add buy** or **Add sell**.
The **Transaction** dropdown lets you change the type. Switching between Buy
and Sell keeps the date, quantity, unit price, currency and fees. Taxes apply
only to sales.

The same save options appear when you select an existing **Purchase
destination** in **Add position**.

- **Save purchase** or **Save sale** updates the holding immediately.
  This is the default for trades after the confirmed holding date, even
  without earlier transactions, and for new trades after applying history.
  **Holding after save** shows the current and resulting quantities.
- **Save and review** is the default for undated holdings, trades on or
  before the holding date, and positions with unapplied transactions.
  Saving opens [review](#transaction-history). The holding and linked cash
  stay unchanged until you apply the comparison.
- **Save and add another** saves a historical trade and opens a fresh entry
  for the same holding. Choose **Save and review** on the last trade.

Use **Record as existing history**, **Record as new purchase** or **Record as
new sale** to switch the preview without saving or losing your inputs. During
review and for trades already covered by the holding date, both save options
keep the trade pending until you apply the history.

If your holding has no date, the app cannot tell whether its quantity
already includes the trade. To record a new purchase or sale, choose **Set
opening balance**. Pick a day before the trade when you held the displayed
quantity. **Save opening balance** starts history at that close with the recorded quantity and costs. You return to your draft to check the result
and choose **Save purchase** or **Save sale**. The date remains saved even
if you cancel the trade. If an opening balance already awaits review,
**Save and review** lets you check both entries together before applying them.

**Add sell** includes separate
**Fees** and **Taxes paid / withheld** fields in the trade currency, each defaulting
to zero. Net proceeds subtract both once; taxes are recorded separately from fees
and do not change the remaining holding's acquisition cost. Enter actual paid or
withheld tax, not an estimated tax liability. Editing an applied buy or sell
with **Save changes** updates its quantity and cost directly while retaining the
original record for audit. Selling more units than the
recorded history supports is rejected. Matching trades require confirmation that
they are separate events. Existing linked cash accounts update with the trade
and fees; the form shows the resulting cash balance before saving. An unlinked
position does not create cash balances or deposits.

## Add or edit an existing holding {#edit}

If you only know your total units, choose **Add position → Enter without purchase history**.
Enter the total and **Holding as of** date. You can include an average or total
cost for gain calculations. **Save position** records an applied **Opening position**
at the close of that day. With closing prices and any needed exchange rates,
you can track performance immediately, even if you never trade again.
The opening leaves cash unchanged. Choosing a **Linked cash account** identifies
where later purchases and sales settle. An account label alone does not link cash.
**Enter a purchase** returns to the trade
fields and restores any amounts you entered.

Search for a
matching investment and select its row. Check the ticker, exchange and any
available quote currency. You can use the suggested listing even if your
statement leaves out the exchange. Enter the actual trade or buy-in currency separately.

Where several listings have the same ISIN and product type, the app prefers an
exact ticker you searched for, a price source you already chose in the draft,
a single listing already used in your holdings, then a quote in your reporting
currency. **Other price sources** lets you pick a
different listing.
Choose **Manual entry** to enter a name and an optional ticker yourself.
If there is no quote, choose **Manual pricing** under **Valuation method**.
Enter the quantity unit, unit price, currency and date. Choose **Automatic**
to use market quotes again.

Selecting a listing replaces search with the same summary used for option
underlyings. Choose **Edit details** to change the suggested name,
instrument type or underlying exposure. The optional **Short display name**
is a separate label for lists and charts in the position editor.
**Change investment** reopens search while retaining
quantity, cost and allocation. A manual price belongs to the selected listing.
A replacement listing starts with automatic pricing. The ticker and ISIN from
search are read-only. The provider may omit the ISIN without affecting prices.
Saved holdings use **Connect live prices** to review listing changes.
Select an existing instrument when recording it in another account so its
identity is reused.
When several saved investments share a ticker, automatic matching requires
a unique matching ISIN and a compatible instrument type across accounts.
If a result changes during selection, check the exchange, identifier and
quote currency again. Choose a replacement or keep the current ticker
before saving. A change to a saved instrument’s listing applies to all
accounts that hold it.

Select a row for details; use its pencil to edit. A rename applies to all account
rows for that instrument. Quantities can be fractional and nonnegative. Keep
account/portfolio distinctions when the same instrument is held more than once.
Enter quantity explicitly; zero keeps a planned position. Decimal points or
commas are accepted without thousands separators. Average and total buy-in are
visible together. **Account / broker**, category and target share a row.
Check the instrument type and underlying exposure alongside the valuation method.
The short display name and portfolio label are optional. Physical assets using
manual valuation keep their current price visible.

**Holding as of** dates the current total. You can add earlier transactions
through **Save and review** without dating the current total. Earlier returns
remain unavailable unless supported by historical evidence.

Buy-in and targets are optional. A successful save writes to the active private
workspace. A stale form is rejected; reload it before saving again.

Closing the position editor keeps your draft for the session. Choose **Resume
unsaved edit** to return to it after inspecting another position. **Cancel**
discards your draft. **Discard draft & add position** starts a fresh entry.

For assets without provider prices, supply a manual unit price with its currency,
date and quantity unit. A manual price overrides provider quotes; clearing it
restores provider pricing. Instrument type and underlying exposure are distinct:
an ETF may hold equity, non-equity or an unknown mixture.

Open a position’s **Details** to see its quantity, market price and quote date.
A manual or imported snapshot unit price shows its recorded valuation date.
For a foreign quote, the exchange rate is expressed in portfolio-currency units
per unit of quote currency, with its own observation date when available.
Multiplying quantity, market price and that rate gives the position value.
A missing market price or required rate leaves the value unknown. Purchase-date
conversions appear separately under **Original costs and conversions**.

## Record the cost of the remaining holding {#buy-ins}

Enter **Average buy-in per unit** or **Total buy-in**, with the acquisition
currency. The other cost updates automatically. The last cost field you edited
stays fixed when quantity changes; the caption identifies it. **Clear buy-in**
removes both amounts. Unchanged saved amounts retain their precision.

Total buy-in is the cost of the quantity still held, including purchase fees;
it is not lifetime deposits. The app divides total cost by quantity to obtain
average cost. Positive total cost needs a positive quantity. Blank cost remains
unknown and does not prevent allocation analysis.

New buy-ins default to the portfolio reporting currency; existing records keep
their original currency. Quote currency and buy-in currency can differ. For a
foreign-currency buy-in, supply a purchase date, exchange rate or converted total
cost. Rates are labelled as reporting-currency units per original currency unit.
Missing information can be saved, with gains excluded and a warning. Latest-FX
approximations require explicit confirmation and remain labelled.

Use a single date only when it applies to the whole cost. For purchases on different
dates, record each trade in **Transactions** or supply the combined converted cost. After sales, transfers or splits, reconcile the
remaining quantity and cost with your records. This summary editor does not infer
sales or realized gains. Use transaction history to record sales and calculate
FIFO carrying costs and realized gains; it is not a tax-lot reporting service.

## Replace balances {#balances}

Use **Positions → More actions → Update balances** to review several positions together.
Enter closing quantities, optional average or total costs and confirmation dates.
Check **Preview changes** before choosing **Save replacement balances**.
Only changed rows are saved. Targets, classifications and linked cash stay in place.

- **Undated holding** contributes its current value and any supported unrealized gain.
  Enter a date you can verify to start personal history. A price date alone is insufficient.
- For older dated rows, choose **Review dated holdings**. Check the date, quantity
  and costs for each account, especially when an earlier update replaced a balance.
  Select only verified rows and choose **Apply selected openings**. Review pending
  evidence separately in **Transactions**. Opening the portfolio leaves it unchanged.
- For applied history, choose a date after the latest activity. A replacement
  records a **Balance checkpoint**. It starts a new return interval and replaces
  the remaining lots with an aggregate balance. A changed quantity or cost also
  replaces earlier conversion details. Record actual trades, transfers and splits
  individually to retain the lot history.

Use **Open transactions** to inspect entries or **Open cash & financing** for linked cash.
Back up the complete portfolio before converting older data. To go back, restore
that backup to a separate portfolio and verify it before switching.

## Record several purchases {#purchases}

For individual trades, use **Transactions → Add buy**. For several trades in a
spreadsheet, choose **Positions → Import → Transaction CSV → Download CSV template**.
Fill in the template, export it as a CSV file, then [import and review the trades](import.md#transaction-csv).
If the trades are already reflected in your balance, check the reconstructed
quantity and cost against your holding before applying them.

If you only know the current totals, use **Add position → Enter without purchase history** or
edit an existing summary. Enter the quantity and, if known, either the average
buy-in or the total cost.

Earlier versions saved purchase batches separately. **Saved purchase batches**
shows those original entries. Some batches recalculate costs for the same units.
Adding their quantities together can double-count purchases. They remain
separate from [transaction history](#transaction-history) until you explicitly
copy and review the records.

## Physical assets {#physical-assets}

**Add position → Physical asset** starts with **Gold spot price** and troy ounces.
Select **Silver spot price**, **Platinum spot price** or **Palladium spot price**
under **Valuation method** for another metal. Editing or reusing an existing
holding opens its saved valuation method.

### Precious-metal spot prices {#physical-gold}

Enter the fine-metal content in troy ounces, grams or kilograms. The app
converts the USD quote per troy ounce to the saved weight unit and reporting
currency. [Gold API quote specification](https://gold-api.com/llms.txt)

With a recorded buy-in and any required FX, **Details** shows
unrealized gain and return on cost. Spot quotes supply current prices only.
For personal period and annualized returns, record purchases or a starting
balance and supply the required dated prices per saved unit and FX under
**Details → Correct market data**. [Performance and return requirements](performance.md)

### Manual valuation

Select **Manual price** for a collectible premium or an appraised item. Choose
a unit or type your own, such as bottles. Enter a quantity of one for a single
item or a count for a collection, then record the price of one unit, its currency
and observation date. A blank price keeps the quantity and marks the value as
unknown. Use **Edit position** to update an appraisal. For a holding with
recorded purchases, **Valuation** updates the current price and **Transactions**
opens its purchase and sale history.

The saved unit also applies to purchases and buy-in amounts. Changing units on
a new draft clears its amounts. Saved holdings retain their unit when edited.

## Calendar layout

Date pickers show Monday through Sunday by default. Choose **App menu → Settings →
Week starts on** to switch between Monday and Sunday. This preference is saved
with the portfolio and applies to its date pickers without changing recorded dates.

## Reconstruct earlier history {#transaction-history}

To find gaps across current positions, open **Positions → History**. It shows
positions needing attention by default; clear that filter to see every position.
The list separates absent or unapplied transactions, missing transaction details,
and missing market inputs. Select a row to open its transaction review, holdings
history or account journal. Checks use saved evidence and the recorded interval;
matching balances alone cannot prove that no transactions are missing. Ordinary
interior price gaps do not themselves make a position incomplete.

Total quantity and average buy-in remain sufficient for current portfolio analysis.
To enter trades already included in the holding, choose **Transactions → Add buy**
or **Add sell** and enter the actual trade date. If the preview shows a change,
choose **Record as existing history**. **Save and review** saves the record and
opens **Review against portfolio**. The holding stays unchanged.

For several trades, choose **Save and add another** after each one except
the last. The next entry keeps the transaction type and currency. The trade
date defaults to today. Check the date and enter the quantity, price and
any charges. You can switch between buys and sells. Choose **Save and
review** to include the last entry, or choose
**Review transactions (N)** to review the saved entries without saving the
current form. For example, enter a purchase of 1,000 shares, choose **Save
and add another**, enter a purchase of 500 shares and choose **Save and
review** to compare all 1,500 shares at once.

Use **Add buy** or **Add sell** in the review to fill in missing trades.
You can enter a sale before its purchases and review them together.
**Back to transactions** keeps the saved entries for later review. While any
entries await application, **Review against portfolio** appears above the list.

For example, if you already hold 30 units and enter a purchase of 20, the
comparison shows 30 current units and 20 reconstructed units. Enter the other
10 before applying the history. Check the cost as well as the quantity. If the
app previously created an opening balance for a later trade, the review
excludes that opening when you reconstruct purchases it already includes.
Automatic balances stay out of the transaction list and the selection table.
The comparison shows the existing holding when it supplies the starting quantity.

**Other transaction** supports distributions, splits, transfers, fees and
detailed trade entry. For holdings you owned before your available records,
select **Opening position**. Use **Transfer in** for an actual incoming transfer.

**Import PDFs** accepts a batch of Consorsbank stock/ETF buy and sale statements
for the selected position and account (up to 100 PDFs / 100 MB per batch,
20 MB per file). Files are read locally; original PDFs are not stored in history
or sent to a service. The preview shows every statement before saving. Clear **Show ready
statements** to hide reconciled rows. Problems and statements needing review come first,
with newest dates first within each group. Ready, review and excluded counts
always describe the whole batch; hiding a ready statement does not exclude it.
Select a table row to inspect its amounts or change **Include this transaction**. Identical imports and invalid statements cannot be included.
Similar trades start excluded; **Import as a separate trade** confirms only that
statement, not the rest of the batch.
Statement details include the identifier, taxes and settlement amount. If the
position has no stored ISIN/WKN, check the document identifier yourself before
saving; a filename or instrument name alone does not establish a match.
When no identifier can be compared, **I checked the instrument identifiers** is
required before saving. A known ISIN or WKN mismatch cannot be overridden.
Legacy WKN-only statements are supported when the quoted price has an explicit
currency; a currency-free quote still requires manual entry.
For parsing failures, **Statement details → Download masked layout report**
creates a local text report containing fixed financial labels, token types and
reconciliation checks. It identifies which rows were parsed and which amounts
match a settlement discrepancy without exporting those amounts; a match is a
diagnostic clue, not an automatically applied correction.
The report lists blocking parser issues and distinguishes exact settlement or
quoted-price matches from nonzero differences within the rounding tolerance.
Recognized order limits and tax calculation or allowance balances are labelled
as informational and retain page/row references. They do not change execution
prices or become transaction charges. Unexpected amounts on those rows still
require review.
It omits filenames, metadata and original names, identifiers, dates and amounts.
**Statement details** also lists the page and visual row for each extracted field,
including each fee/tax and conflicting candidates. Rows are counted from the top
of each page. Compact source locations and the quoted price remain in saved
transaction notes; raw extracted rows and original PDFs are not retained.
Review the report before sharing it for troubleshooting; it does not upload anything
or establish that the extracted financial values are correct.
The **Document** column beside **File** in Statement details maps report numbers
to local filenames for the current upload batch. Filenames stay out of the masked
report. Reordering or changing the upload batch can change document numbers.
Complete hexadecimal document-reference codes, including margin text, appear as
`<document-reference>` in the report. They are not transaction amounts; other
amounts on the same row still require classification.

Identical files already imported anywhere in this portfolio are blocked. Similar
trades are excluded by default and need explicit confirmation if they are distinct.
Known instrument mismatches, ambiguous amounts, inconsistent totals, scanned or
unsupported statements require manual entry. Corrections/reissues and currency
conversion statements need separate review; this is not universal broker support.
Unexplained transaction amounts, unsupported signs/refunds, repeated financial totals,
extra amounts within a field, and a debit/credit direction contradicting the trade
block saving. Confirming fee completeness cannot override these errors. Amounts
without a currency also block when embedded in a financial field or
accompanied by a charge label, including whole-number charges. Settlement rows
recognize labelled German IBANs (compact or grouped) and legacy `Konto-Nr.`
account numbers; other account layouts require manual entry. Separate
tax-calculation bases are not tax charges; explicitly listed joint-account tax
charges are each retained, even when their amounts agree.
After settlement, unfamiliar single amounts inside a recognized tax-detail section
and separately labelled `ST` quantities are supplementary context. **Check
statement** shows their actual extracted text and page/row locations locally,
beside the trade value, fees, taxes and settlement. They do not supply execution
quantities, fees or taxes. This allows new explanatory labels without
adding a parser rule for each one. Sections end at page boundaries, new trade
headings or footer headings; arbitrary amounts elsewhere remain blocking.
Explicit charges, corrections, malformed known fields and extra amounts remain
subject to validation even inside supplementary sections.

Reconciliation checks gross plus charges against a purchase debit, or gross minus
charges against sale proceeds. It never fills a difference with an invented fee or
tax. Matching totals cannot establish what an unfamiliar row means. Supplementary
rows therefore prevent automatic charge confirmation: review the displayed rows
and confirm that statement, or explicitly keep its charges unchecked.

Listed fees/taxes are retained separately. A complete, unambiguous buy or sale
with explicit debit/credit direction and an exactly reconciled settlement
establishes the statement charges automatically. This includes fee-free savings
plans, purchases with commissions, and sales with listed tax deductions. It
requires fully parsed financial rows and no unresolved supplementary amounts;
matching totals alone are insufficient. A buy is not assumed tax-free merely
because it is a purchase. Separately billed costs need their own expense records.

When a statement needs review, inspect the displayed additional rows. Tax bases,
allowances and explanatory quantities are not additional payments. If all actual
charges are included, choose **Confirm statement charges**. To retain uncertain
history, choose **Keep charges unchecked**, or exclude the transaction. Decisions
apply only to that statement; the save summary identifies any unchecked charges.
**Not listed** means no amount was extracted, not that another tax is expected.
An absent charge on an automatically reconciled or explicitly confirmed statement
is shown as zero. No generic batch confirmation certifies other statements.
Unsupported signs, refunds, fields and settlement discrepancies remain blocking
where required by parser validation; confirmation never bypasses them.

The original PDFs and additional-row text remain transient local review inputs.
Saved history retains parsed transaction amounts and source locations, not raw
rows or PDFs. **Statement details** contains document identifiers and the optional
masked troubleshooting report. Statement amounts require recognized ISO currency
codes; custody references and bank/page identifiers are not amounts. Unsupported
historical currency codes require manual entry.

**Save transactions and review** retains the batch atomically and opens the usual
reconciliation below. It does not add shares to the current holding or activate
history. Trade times order same-day imported records where available; otherwise
upload order is retained and must be checked in the history review. Cancel/back
before saving changes no portfolio data. Concurrent portfolio edits reject a stale
save and preserve the uploaded draft for review.

Choose **Edit** on a transaction to see its source, notes and any import
reference, estimates or valuation details. Change the date, quantity, amount
or fees. For an applied buy or sell, **Holding after save** compares the current
and proposed quantity, remaining cost basis and average cost per unit. Check
any linked cash changes below it. **Save changes** updates those balances
immediately and retains the original record. Other corrections take effect after
review and application. The list shows the latest version, with pending edits labelled.

If a buy or sell belongs to another holding or account, open its editor and
choose **Wrong holding or account? → Review removal**. Check the affected
holding and any linked cash. **Keep transactions** returns to the list.
Before removal, note the original trade date, quantity, price or trade value,
trade currency and charges. After a successful removal, record those details in
the intended holding. For a separate cash settlement date, a specific same-day
order or estimated amounts, use **Other transaction**. Under **Different fee
currency or settlement date**, select **Cash settles later** and enter the
**Cash settlement date** for the linked account when applicable. Under
**Order and estimates**, copy **Order within date** and **Estimated amounts**
as needed. Choose **Save and review**.
An existing cash settlement receipt can block removal. In that case the trade
stays in place while you review the linked account’s activity.

Money is displayed to two decimal places; the editor and calculations retain the
full saved precision. Complex starting lots remain available in the advanced editor.

When ready, choose **Review against portfolio**. By default, the selected records
start with your first purchase and zero shares beforehand. Expand
**Transactions** to check this opening balance. Choose **Edit selection → Record opening position** if you already
owned shares before the earliest recorded transaction. Applying history records
the zero boundary at the end of the day before the earliest transaction or fee;
merely opening the review saves nothing and does not invent a purchase. The
internal zero boundary is not a transaction and is omitted from the transaction
list and the selection table.
Choose **Edit selection** to change the included rows or the linked cash account.
Choose **Review against portfolio** to see the revised balances. The advanced editor opens with the same
transactions selected. Adding a starting balance from this review
saves evidence and returns here with your selection preserved. Back to review
leaves the opening unsaved. Apply history commits the reviewed balances.

An **Opening position** appears in the list and records a known quantity and optional total acquisition
cost when earlier transactions are unavailable. This starting balance is
an end-of-day boundary; its acquisition cost is separate from the market value
used to start performance measurement. Earlier transactions are not inferred.
To supply a cost for an existing starting balance, open **Edit position**, choose
**Edit** on that starting balance and enter **Total acquisition cost** in the
original currency. Leave it blank while unknown. **Cancel** returns to the
transaction list and **Close position editor** leaves the holding.

The review compares the quantity, remaining cost basis and average cost per unit
of the full holding, including rewards. It flags estimates and checks linked cash
where applicable. Expand **Purchased units only** for a separate breakdown when
documented purchases cover a different quantity. **Apply history**
accepts the displayed holding and linked cash changes, even when the reconstructed
balance differs from the CSV. Each holding occupies one row. Changed values
show the current value, the result and the difference, for example
**1,500 → 1,000 (−500)**. Unchanged values appear once. If a cost is unknown
or partial, the table omits the difference.
A yellow **Quantity mismatch** warning directly below the table shows the old and new quantities
or, for multiple holdings, how many differ.

Expand **Transactions** below the comparison to see the included history
in date order, with signed share quantities and unit prices for trades.
Each holding has its own opening balance, net change and resulting balance.
For example, two purchases of 1,000 and 500 shares from zero add 1,500 shares.
If the portfolio already shows 1,500 shares, applying that history leaves its
quantity unchanged. With a later balance checkpoint, the net change starts
at that checkpoint. The count excludes starting balances and checkpoints.
An exchange counts once and appears under each affected holding.

**Edit selection** changes the included entries. A warning stays visible
when the review starts at zero because a saved opening balance is excluded.
If a purchase is missing, choose **Add buy** and enter it before applying.
If the data changes while the review is open, review the updated
comparison before applying.
For overlapping transactions, exclude the transactions already covered or
confirm that the selected history replaces the opening. Confirm zero holdings
only if the first acquisition is included. For partial records, supply a verified
earlier opening. The review counts each unit once. Resolve discrepancies by correcting records or
explicitly accepting the reconstructed balance; **Back to transactions**
leaves saved transactions available for later review.

To fix a mistake, edit the original opening in **Transactions**. Choose
**Review correction** and check later quantities, costs and linked balances
before **Apply correction**. The original evidence is retained. Use
**Edit position → Replace balance** for a later observation. Choose **Review replacement**
and **Apply replacement** to start a new interval. You can select a
replacement checkpoint for removal and review the resulting balance.
Use **Edit position → Details** for names, classifications and valuation settings.

Advanced record, lot and fee editing opens from **Edit transactions, starting lots and fees** beside the transaction selection;
earlier records and corrections remain in its **Retained evidence** view.

Double-click a transaction to edit it directly, or use its **Edit** button.
The list opens newest first; click **Date** to reverse the order.

To remove transactions, select rows in the **Transactions** table and choose
**Remove selected**. The header checkbox selects all rows; starting balances are
kept and edited separately. Confirm the selected entries before removal. Applied
transactions also show the resulting holding and linked cash changes; invalid
remaining histories cannot be applied. Unapplied entries leave portfolio balances
unchanged. Original evidence is retained internally, and a removed PDF can be
imported again. Re-uploading a PDF that is still present does not overwrite it.
Removing the last transaction restores the empty entry view without an empty table.

The quantity comparison uses the smaller of one billionth of a unit and one
billionth of the recorded quantity. Comparable costs use a one-cent tolerance.
These tolerances label differences; they never manufacture an adjustment.
Unknown or incompatible converted costs are shown as unknown, not as agreement.
Opening **History** automatically loads available dated prices and FX in the
background, from the beginning of recorded history through today. An applied positive opening or trade history opens the Holdings chart even before its first prices have loaded. Saved observations are
reused on later visits. Failed refreshes retain them and offer **Retry prices**.
FX currencies come from saved transactions and observed price currency. Manual
observations are preserved, and downloads never create transactions. Missing prices, FX or transaction records still need to be supplied.
Personal value uses the shares held on each date and prices in that date's traded
share units; split-normalized asset-chart prices cannot be reused blindly.
Offline synthetic demos do not start automatic market requests.

In **Transactions → Review against portfolio**, compare the reconstructed units
and costs for all affected holdings in one table. **Apply history** saves the displayed
holding and cash changes together. Applying makes that history authoritative for the resulting position:
a one-share history replaces a two-share balance with one share. Reapplying does
not add those shares again.

There is no separate history confirmation. New valuation dates and changes in
chart period do not require reapproval. Gains and returns use the applied records;
missing prices, FX, amounts or required starting balances still limit the affected
metrics. A starting snapshot does not invent earlier transactions.
**Incomplete gain history** identifies actual missing evidence or limited scope,
with details in its tooltip. Supplied estimates remain labelled.

Transaction entry offers **Unit price**, **Trade value (excluding fees)** and
**Total paid (including fees)** for purchases or **Total received (after fees)**
for sales. Always enter **Fees** separately: cash totals already include those
fees, so they are not added or deducted again. Enter **0** for no fees; blank means
unknown. There is no separate fee-confirmation checkbox for new transactions.

When an earlier saved transaction has unconfirmed fees, **Complete transaction
fees** in the review lets you supply or confirm them. It saves a correction and
retains the original record without changing the holding until you apply history.
Cost and average buy-in remain unknown when required costs or FX are missing;
the review explains the missing input. **Complete exchange rates** accepts a
manual rate for each missing date without using current FX. Unknown costs limit gain calculations. Resolve unknown linked cash changes before applying.

Fees can have their own currency and date; **Starting lots, fees and taxes**
supports multiple fees and recorded taxes. The old purchase-batch editor retains
its established blank-fee-means-zero convention.
Purchase fees enter acquisition cost once. Sale fees and taxes reduce net proceeds
and realized gain. Purchase taxes are separate expenses. Taxes do not increase
the remaining FIFO acquisition cost.

Sales use FIFO for analytical remaining costs. Enter actual opening lots where
known. A snapshot's aggregate cost is not an invented set of purchase lots:
a partial disposal from unknown opening lots leaves remaining cost unknown.
Supply lot evidence or a **cost** row to reconcile the remaining total; that total
does not establish individual lots for another partial disposal. A split row's
quantity is the ratio of new units to old units. Internal transfers preserve known lot
provenance and require a destination history for the same instrument.
**transfer_in** and **transfer_out** record movements across the portfolio boundary;
supply their dated market value separately from any known acquisition costs.

A linked cash account is maintained once by the account journal. Trade and charge
postings are derived from the selected securities records. Payments on or before
an account's cash opening are already included in that opening. Explicit deferred
claims remain separate until received or paid. Later settlement
creates a claim until **Accounts & futures → Cash & financing → Receive pending
cash** records receipt/payment. Do not also enter the same trade payment as a
manual cash adjustment. Without linked cash, position-level purchases and sale
proceeds cross the selected position's investment boundary.

Activated holdings obtain current quantities and costs from history. Use **Replace
balance** for a summary replacement, and Rebalance for category/target edits.
**Update balances** supports both summaries and applied histories. Closed histories
remain saved. Valid edits to the original CSV quantity or buy-in leave an
activated position’s balance unchanged.

Legacy purchase batches remain unchanged. **Copy batch to evidence** makes a
reviewable candidate with a stable reference to its original row. Cost
recalculations may overlap purchases; inspect the selected rows and acknowledge
any genuinely distinct matching transactions before activation.

## Futures strategies

For a new future, choose **Share capital with** to use an existing strategy in the same account and currency. Choose **Separate strategy** for independent capital and returns. Open the parent for history, key metrics, transactions and details. The arrow shows the individual products.

## Listed options {#options}

Open **Positions → Add position → Option** to record a trade. Each transaction
can contain one contract or several legs on the same underlying in one premium
currency. Cash tracking is optional.

Open **Positions → More actions → Option strategies** to manage existing trades,
review performance or simulate a strategy. **Add option** there opens the same
entry dialog.

### Enter a trade

1. Choose **Option** and search for the underlying by name or ticker, even if you don’t own it. The ordinary investment search excludes option contracts. With USD premiums, **Listed US contracts** is selected by default, even in a EUR portfolio. You can set up legs and quantities while searching. Matching holdings appear as you type. Choose a listing and an expiry to see available strikes. You can filter by expiry year. DTE counts calendar days remaining in New York. **0DTE** appears for a listed expiry today. For historical or unavailable contracts, choose **Manual entry**. Other premium currencies use manual entry.
2. Enter the side, quantity, call or put and strike. Use **Add leg** for each additional contract. Use **Expiry** for a shared date or select **Different maturities** to set **Expiry 1**, **Expiry 2** and so on. To start from a pattern, open **Templates**, choose a strategy and direction, then preview the legs. Vertical spreads use **Bull** or **Bear**. For a calendar or diagonal, enter the earlier expiry first. **Replace legs** keeps the underlying and first expiry. Every leg stays editable. Check the actual strikes, quantities, expiries and multiplier before choosing **Continue to trade details**.
3. Enter the actual premium per unit. For several contracts choose **Per leg** or **Net premium**. For a combined fill choose **Debit** or **Credit** and enter the total for all contracts before fees and taxes. Individual leg results can remain unknown. **Fees** and **Taxes** start at zero. Enter the total charges in the premium currency. The app splits them by absolute contract count and reconciles them to cents. **Net cash** includes both charges.
4. Enter the trade date. Keep **Cash account** set to **Not tracked** to record the trade without maintaining a cash balance. To track cash, choose an existing broker or create one and enter the actual balance before the first trade in that currency. You can edit the suggested name and choose a **Category**.
5. Choose **Review transaction**. Check the net payment and the contracts. For linked trades, also check the cash balance before and after the trade. Choose **Edit trade** to correct the details or **Save transaction** to confirm.

Without cash tracking, a debit funds the position and proceeds leave the portfolio. The app includes fees and taxes in the net payment. It converts each payment at its dated exchange rate and the open position at the valuation rate. Missing historical rates leave the affected results unavailable. With a linked broker, the same payments change the cash balance. **Capital** can then earmark existing cash for funded returns.

For example, buying one call at 35 and selling another at 15 with a multiplier of 100 costs 2,000. Closing them at 55 and 23 brings in 3,200. The strategy shows a 1,200 gain before costs even if the vendor never published a historical price.

### Manage the strategy

Choose **Adjust** for staged entries, partial exits or a reversal. **Roll** records the closing and opening fills together. Strategies linked to the same broker share a net position in each series. Close any opposing lots there first. Unlinked strategies are independent. The selected leg uses FIFO. **Correct** retains the original execution. **Replace terms** carries the cost of each lot to a revised standard deliverable with whole contracts. Check adjusted prices manually.

Use **Resolve** for confirmed worthless expiry, cash settlement, exercise or assignment. An expired leg awaiting confirmation has unknown value. For physical delivery select the matching share holding, even if its starting balance is zero. Link an existing exact strike execution if applicable. Confirm the share transfer price for performance attribution. The difference from strike belongs to the option and the shares transfer at that same reference price. Combined cash equals the broker strike payment before charges. You can supply the reference later for posted deliveries. A delivery requiring short stock needs an actual simultaneous cover. Complex deliverables, short-stock accounting, taxes and margin requirements require separate reconciliation.

### Prices, returns and exposure

In **Overview → Allocation** and **Positions**, select the arrow beside a spread to show or hide its contracts. Negative quantities identify short legs. Select the strategy name or a leg to open the position dialog without leaving the table.

**Charts** opens on **Holdings**. Holdings, Premium and Underlying share the same date range. **Payoff** uses prices at expiry instead of dates.

- **Holdings** compares the value of the contracts you held each day with invested capital in your portfolio currency. Before the entry marker, a dashed line shows what the first trade’s signed contract quantities would have been worth at matching closing prices and exchange rates. These hypothetical values exclude charges and never enter returns. Later trades and rolls only affect the owned period. Invested capital is payments including charges less proceeds, so it can be negative. Hover to see the gain, including earlier trades and rolls.
- **Premium** shows market prices for the exact listed contracts, including before purchase. Choose an individual contract or **Strategy**. The combined premium uses one set of the current open legs in their current ratio, with a common multiplier. Only dates with a closing price for every leg appear. Closes may come from different times during the day.
- **Underlying** shows the share price and the current strikes in the listing currency. The legend identifies long and short legs and shows expiries when they differ. Hover over the transaction markers along the bottom to inspect the recorded trades.
- **Payoff** plots gain at expiry, including premiums and charges. It shows break-even prices, maximum profit and maximum loss for contracts with the same underlying and expiry.

**Key metrics** shows delta in effective shares, daily theta and vega per percentage point of implied volatility. Each row shows one open leg and its five signed Greeks. Hover over the column headings for units. Monetary sensitivities use the contract currency. A strategy total requires the same underlying and a reading for every leg. Choose a contract to inspect its pricing, leverage and volatility.

**Transactions** keeps the fills of each execution together. Net cash includes fees and taxes. An execution recorded at a net premium has no individual fill prices until you supply them. Choose **Edit** beside a trade to review a correction for the whole execution.

**Details** shows contracts and charges. **Returns by period** lets you select a date range and currency, inspect individual contract gains, and check daily closes for missing data. Time-weighted return (TWR) and the annualized money-weighted return (XIRR) use strategy capital and appear only for the whole strategy. If you recorded separate funding, the report also shows allocated capital and funded equity. Use **Edit position** to manage the trade or enter prices. The strategy quantity counts sets of the current contract ratio. A single remaining leg shows its actual contract count.

Strategy gain combines current value with all payments and proceeds, including realized results and charges. The percentage uses the opening debit in portfolio currency. Credit strategies and additional opening trades can leave that percentage unavailable. Leg gains cover the remaining open lots, so they can differ from lifetime gain after a partial close. A net fill can support a strategy gain even when the leg gains are unknown.

An options-only category uses the trades as cash flows even when the strategy is linked to a broker. The whole portfolio counts the broker balance and option marks once. Closed strategies remain in the performance comparison. The history chart needs dated valuations. A current quote alone can support a Holdings gain.

- **Prices & Greeks** accepts dated manual marks, spot and sensitivities per long unit. Enter negative put delta. A manual quote wins on its date. Tracked listed contracts refresh in the background. A dated last trade can be used for up to four calendar days. A midpoint requires its own timestamp within 15 minutes and a positive uncrossed spread of at most 20% of midpoint. A listed US contract entered on a weekend or exchange holiday can use the preceding session’s mark until the next session. Automatic estimates require a stock price within 30 minutes of the option trade. If the stock quote is later by more than that, the app looks up the last completed one-minute bar before the trade. It infers volatility at that price and holds it constant to estimate delta at the later same-day stock price. If matching inputs are missing, the premium can still count toward capital allocation while exposure stays unknown.
- Available daily closes are collected for held periods. Fill gaps with **Daily close** or a CSV headed `contract,date,close,currency`. Use the displayed contract identifier, ISO date, positive per-unit close and native currency. Confirm the preview before replacing earlier observations. A current quote can support today's provisional endpoint. It never creates a historical close.
- **Performance** shows a period or the full history, including closed positions. A chart gap means missing evidence. The portfolio counts broker cash, pending claims and signed marks once. Contribution translates each execution at its dated FX rate and open value at valuation FX. Without an allocation, strategy returns use trade payments and proceeds. **Capital** earmarks existing cash for funded equity, time-weighted return and annualized XIRR. Start on or before the first trade. Credits do not establish an investment denominator. Return on opening debit uses the initial cost including charges and is withheld after additional opening trades.
- **Market exposure** uses signed contracts × units per contract × long-unit delta × spot, converted to portfolio currency. Two long calls at 0.80 delta with 100 units each give 160 effective shares. At a spot of 200 this is 32,000 of exposure. At a premium of 60 their funded value is 12,000. ETF look-through applies to the underlying. Opposing legs can have zero net exposure and significant gross exposure.

### Explore a scenario

**Simulate** compares a template or a copy of open legs against shares and an at-the-money call. Change the date, spot and volatility. Cash funds the hypothetical purchase, other holdings stay fixed, and portfolio comparisons require exposure coverage in the scenario currency. No scenario enters the journal. Expiration payoff requires one underlying and maturity. Pre-expiry estimates use Black–Scholes–Merton or a binomial model with early exercise. The model uses a 365-day year. Automatic USD estimates approximate continuous rates from interpolated [Treasury par yields](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve) and hold the trailing distribution yield constant. Review these assumptions, especially for long maturities.

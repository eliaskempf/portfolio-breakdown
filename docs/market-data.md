# Market data architecture

A caller specifies **which observation it needs**. A provider adapter translates
the identifier, reads the source and parses the response. The acquisition
service checks identity, coverage and consistency before it publishes a
result. Each feature decides whether that evidence can support its calculation.

The [source guide](user/market-sources.md) explains what users see.
The [provider register](market-providers.md) covers access, eligible uses
and outstanding gaps. The executable register lives in
[`market/service.py`](../src/portfolio_app/market/service.py) and
[`market/feeds.py`](../src/portfolio_app/market/feeds.py).

Six publication requests have ordered alternatives. An arrow gives the
preference among eligible deliveries. The [provider register](market-providers.md)
defines coverage and terms.

| Observation | Order | What a backup can cover |
| --- | --- | --- |
| ECB filing FX | ECB historical XML → ECB EXR → Bundesbank → Frankfurter with ECB selected | Different delivery hosts for one official fixing. Historical currencies have narrower limits. |
| €STR history | ECB SDMX → Agent Data Hub | Complete releases from the same ECB series. |
| Latest €STR | ECB SDMX → ECB latest table → Agent Data Hub | The structured series takes precedence. All three require the scheduled effective day. |
| SONIA | Bank of England CSV → XML | A format failure. Both readers share the same access limit and service. |
| SOFR | New York Fed → Office of Financial Research | Closed historical periods only. The latest due effective day stays on the original feed. |
| Nominal USD par yields | US Treasury CSV → XML → YieldWatch | Two official formats. The mirror has a separate host and a shorter eligible interval. |

These routes preserve the publisher and the economic observation. None can
create a missing official publication. Listed quotes, exchange records,
issuer files, account data and the other single-source requests keep their
existing providers. A feature must treat an unsupported replacement as
unavailable.

## Read an observation

Use the reader belonging to the selected workspace. A daily request accepts
a relative period or an inclusive start and optional exclusive end. The
following function only calls a provider when its caller supplies a reader
and asks for an observation.

```python
from portfolio_app.market.contracts import Basis, DailyRequest, FXPair

def daily_fx(reader, first, until):
    return reader.daily_result(
        DailyRequest(FXPair("USD", "EUR"), Basis.FX, start=first, end=until)
    )
```

`market_for(directory)` selects a reader. `market_scope(directory)` binds it
to existing work that uses `current_market()`. Propagate the context to
background work or pass the reader directly. Keep Streamlit, workspaces,
accounts and holdings out of adapters. The existing valuation, ETF expansion,
exposure and aggregation stages consume validated domain values.

The interface has three entry points with a common acquisition policy.

* Use `Market` for listed instruments. Its `daily_result`, `search_result`,
  `details_result`, `fundamentals_result`, `expiries_result` and
  `chain_result` return typed results. Convenience methods retain existing
  caller conventions. Only `market/yahoo.py` imports the Yahoo SDK.
* Use the domain reader for public documents. It supplies the registered
  loaders and checks to `Feeds.read` or `Feeds.select`. For example,
  `dated_fixings` can select currency rows from a bulk file or a smaller
  series. The same gateway handles both. An issuer catalogue and a holdings
  export have separate policies.
* Request authenticated account margin through the dedicated local IBKR
  client. It shares admission limits. The public gateway refuses the
  account capability. Keep private responses out of shared caches.

A `Result` contains an optional value, provenance, ordered failures, and
cache and stale flags. Treat zero, an empty confirmed result, unavailable
data and a saved stale observation distinctly. `require()` refuses missing
and stale results. Use the full result when a feature can display stale
information or needs to explain an alternative.

### Capability index

The [contracts](../src/portfolio_app/market/contracts.py) represent financial
inputs. The [gateway](../src/portfolio_app/market/acquisition.py) owns
request identity, budgets, validation and publication.

| Reader | Capability names | Request identity includes |
| --- | --- | --- |
| Listed prices and monitoring | `QUOTE`, `DAILY`, `ADJUSTED`, `ACTIONS`, `DIVIDENDS`, `MONITOR` | Listing, basis, dates or period, session metadata, required columns, venue and currency constraints |
| Market conversions | `FX`, `FX_ADJUSTED` | Ordered pair, basis, dates or period |
| Option model spot matching | `MINUTE` | Underlying and quote currency, five days of regular-session, unadjusted one-minute closes without actions. Reuse for up to 60 seconds within the request day. |
| Listed options | `EXPIRIES`, `CHAIN`, `PREMIUM` | Underlying, expiry for a chain, specific contract and period for premium history |
| Listing discovery and research | `SEARCH`, `DETAILS`, `STATISTICS`, `IDENTIFIERS` | Search text and result count, listing, suggestion or verification operation |
| Physical spot | `METAL` | Metal code and price convention |
| Public series and registers | `FIXING`, `BENCHMARK`, `CURVE`, `REGISTER` | Publication, series, currency, date range, year or reference date as applicable |
| Fund discovery and composition | `FUND`, `HOLDINGS` | Selected issuer, operation and exact document including request body where applicable |
| Futures | `PRODUCT`, `SETTLEMENT`, `DELAYED`, `MARGIN` | Product and publication, contract for a quote, region for the margin table |
| Broker account | `ACCOUNT` | Local authenticated selection only |

## What must agree

| Observation | Consumers and interpretation |
| --- | --- |
| Quote and daily close | Valuation uses the last eligible daily close in a five-day window. Charts use the selected period. A developing session can be useful for display. It cannot certify a completed close. |
| Adjusted daily series | Risk and proxy studies need dividend-adjusted closes. Preserve the selected venue, currency, calendar, weekly cutoffs and sample. Keep separate reviewed same-share risk alternatives explicitly scoped to risk. |
| Actions and distributions | Personal history, contribution and tax calculations distinguish subsequent split normalization from cash distributions. Reverse split normalization only where required. Keep ex-dates, payment evidence and tax dates distinct. |
| Ordered market FX | One unit of the base costs the stated number of target units. Inversion and cross conversion preserve each leg, date, adjustment basis and quote unit. A missing leg leaves the result unknown. |
| Dated ECB fixing | Tax calculations consume exact foreign units per EUR, with the original event, selected fixing date and bounded lookback. Using a different market close changes the calculation. |
| Session and alert inputs | Preserve rule pins, instrument, ETF proxy, basis, cadence, source and completed periods. A source change cannot replay an earlier observation gap. Stale input cannot fire a fresh alert. |
| Search, identity and statistics | Treat a suggested identifier as a hypothesis. Filter an exact stock symbol from the same suggestion rows as a broad search. A local catalogue entry stays available during outages but cannot validate a contradictory live identifier, venue or unit. Keep manual choices, issuer facts, valuation ratios, forecasts and field-level provenance separate. |
| Option chain and premium | Validate the underlying, series, right, expiry, strike, multiplier, exercise style and settlement. Require the underlying's own currency for model inputs. Separate trade time, indicative spread, saved mark and model value. Preserve the data behind each assumption. |
| Overnight rates and curves | Compare effective dates and exact published percentages. Convert to annual fractions once. Keep currency, tenor, day count, publication delay and missing cells. US nominal par yields, overnight rates and model inputs have separate roles. |
| Futures | Product metadata, dated daily settlements, final settlement, delayed indications and broker margins serve different purposes. A reference chart or proxy fund cannot replace a contract settlement. |
| Fund holdings and registers | Verify issuer, share class, holdings date, physical or economic basis, weights and residuals. A security register can supply specific dated evidence. It cannot establish an entire fund's tax treatment by itself. |
| Metals | Physical spot values are in USD per troy ounce with a source time. An exchange-traded product, futures contract, delayed reference and retail bullion price each have different economics. |

A provider's `id` identifies the delivery. `origin` identifies the publisher.
`scope` groups operations sharing limits or access. Several delivery methods
can depend on one publisher, data vendor, host or authorization decision.
An alternate format can survive a schema failure while sharing the same
host outage.

Provenance records the basis, start and retrieval instants and coverage when
available. Coverage can include observation and publication dates, currency,
venue, exchange time zone, first and last observations, completeness and
the latest session that could be complete. An unknown field stays unknown.
`confirmed_through` alone does not establish that the provider delivered
every expected observation. A fresh retrieval cannot advance an older trade
time or certify an in-flight bar across a session boundary.


## Request and fallback rules

1. Ask for the instrument and observation you need. Preserve the chosen
   issuer, trading venue, contract, reporting currency and any source pin.
   An adapter maps a listing or an ordered `FXPair` to its wire symbol.
   A pin filters the policy first. It cannot authorize an inactive route.
2. Resolve the policy for the exact capability and variant. Filter out
   unsupported dates, products and currencies. Prefer keyless access.
   A better documented free route can move ahead of an existing one after
   the qualification checks below. Keep the compatible original route
   available. An empty list means unsupported.
3. Look for an equivalent observation from the selected delivery. Reuse
   a wider result only when the projection satisfies the full request.
   Join compatible reads in flight. Work runs on the requesting worker,
   so waiting for a nested input never requires a second queued job.
4. Ask the shared admission controller before loading. Count setup requests,
   redirects, metadata and data reads against the operation budget. Validate
   provider identity, fields, coverage and existing evidence before caching.
   Publish a complete result from one route or proceed to the next eligible
   one. Never splice an alternate into gaps in a series, a chain or a curve.
5. Return the ordered failures and the selected provenance. A retry of the
   same delivery keeps its original provider label. An alternative records
   the reason for leaving the first provider. Consumers that explicitly
   allow stale data must preserve its source time and indicate its status.

`Gateway.acquire` defaults to 24 seconds, three attempts and twelve wire
operations. Calls can set tighter limits or extend the time and wire budgets
to at most 60 seconds and 32 operations. Reserve time and at least one send
for each reachable alternative. `Feeds.select` splits a deadline and three
attempts across independently cached documents. Each document has its own
wire budget. A fourth route might be reached only when an earlier route
is already suppressed or unavailable for the request.

A transient failure can retry once with 60–160 ms jitter when the remaining
time, sends and number of alternatives permit it. A provider delay or
`Retry-After` takes precedence. Invalid data, insufficient coverage, identity
conflicts, missing observations and refusals do not trigger immediate retries.
Public HTTP 401, 403, 407 and 451 stop that authorization scope for the process.
Apply the same rules to explicit refusals and throttling while opening an
HTTPS proxy tunnel. When a proxy joins several retry delays, honor the
longest valid wait across both dates and seconds. Interpret the older
`asctime` form of an [HTTP date](https://www.rfc-editor.org/rfc/rfc9110.html#section-5.6.7)
as UTC even though the timestamp omits the zone.
A 429, server delay or three transient failures can pause the entire scope.
After a temporary stop, one request tests recovery. Other requests still
observe the stop. A new refusal or delay stops that request too, including
further sends during a redirect. Ordinary per-request failures back off for one, five,
fifteen and then sixty minutes. Admission and budget failures mark the old
answer stale and let the existing provider or capacity limit govern retries.
This includes an explicit refresh blocked before its first send. Only the
requested range loses its confirmation. An unrelated cached range remains
eligible. A minimum interval can still serve a verified warm answer.
At most 1,024 failed keys are retained per gateway.

If a fixing delivery runs beyond its allotted time, later listings in the
same tax calculation reuse that failure and can use another eligible source.
Waiting for someone else's download can also time out. That alone leaves
the delivery eligible. A queued upgrade to an explicit refresh can still
challenge an ordinary timeout once and share the new result.

All app readers share four active delivery slots, at most two per scope.
The gateway can hold 256 in-flight acquisitions. The feature queue allows
256 outstanding batches, four workers, at most two concurrent fundamentals
jobs and one risk job. A batch or backfill can involve many acquisitions.
Price and FX jobs publish
one consistent valuation snapshot. A manual request upgrades matching
queued work in place. Duplicate requests share a running job. Saving a
monitoring rule while a check runs schedules one follow-up in the same
queue slot. Further edits before that check starts share it. The writer
rejects observations for superseded rule revisions. At the gateway,
a forced read can join a live-only producer or another forced read. It
bypasses ordinary freshness, observes minimum update intervals and cannot
clear an active stop. Matching positions in that pass can reuse the same
verified delivery while it is fresh and retained. The next forced pass
asks again. An older response or interrupted retry cannot overwrite a
newer success or turn a failed refresh into a fresh cached value.
When the operating system gives two starts the same timestamp, the gateway
also checks their order in that process. This order never changes the
publisher's timestamp or the stored time of retrieval.

Check both the monotonic timer and retrieval time before reuse, including
for narrower windows and callers waking after a shared request. A caller
can share a live-only result within its wait budget. A suspended device
may pause the timer. If the
system clock moves behind a retained delivery, suppress replacement at
an earlier time. Preserve saved evidence as stale until recovery.

These budgets bound app work and limit socket timeouts. They cannot guarantee
that the OS resolver, TLS stack or a blocked header read returns within a hard
wall-clock limit. Accounting is process-local unless stated otherwise.
Several desktop processes or other clients sharing a public IP can still
reach a provider limit.

The process applies local ceilings of six Gold API sends per second and
one per metal every 30 seconds. The candidate OpenFIGI reader uses at most
25 requests per minute, MetalCharts 30 per minute and 1,500 per day.
NBB.Stat and DataHub Core each have a separate allowance of six sends
per minute and 60 per day. Each candidate allows one attempt with a
16-second timeout and a 4 MiB limit. Both hops of the reviewed DataHub
redirect count. [Filing source eligibility](market-providers.md#ecb-reference-rates-and-other-central-banks)
also requires the user's local confirmation for that particular service.
The local IBKR gateway allows ten per second and the accounts list one
per five seconds. Local 401 responses pause for at least one minute to
allow sign-in. Local 429 responses pause for at least ten minutes. The
historical OFR reader records each attempt in local state shared by
processes, including failures. It waits at least 24 hours and requires
a different New York calendar day. A forced request can reuse the archive
during that interval. The last row confirms that an earlier interval
has closed. It never supplies a rate to that interval.

The [Agent Data Hub adapter](../src/portfolio_app/market/agent_data_hub.py)
uses no key and makes at most two attempts per second and 40 per rolling
day. It records attempt times and the service pause in the installation's
`market/agent-data-hub.json`, with a file lock across processes. The
monthly allowance can be exhausted by other clients sharing the same IP.
Check the credit cost and remaining allowance even on HTTP 429. Missing
or ambiguous credit fields on an otherwise successful delivery pause new
calls until the next month or a later advertised reset. A short throttle
without monthly signals still observes its retry delay. When the monthly
stop applies, keep the later of all valid resets and the retry delay.
A busy lock, unreadable
state or a clock that moved backwards prevents another send.

## Reuse and saved evidence

Keep three lifetimes separate. A short in-memory cache shares work across
features. A feature can retain its own previous answer for display and offline
use. A recorded observation, selected proxy or user correction remains part
of the financial evidence, independent of the current delivery order.

| Shared input | Ordinary reuse |
| --- | --- |
| Recent listed quote, session data, market FX without dividend adjustment, live metal quote | 60 seconds |
| Other daily requests including adjusted FX, expiry discovery, identifier suggestions | 5 minutes |
| Search, listing details, fundamentals | 2 minutes, 1 hour, 10 minutes respectively |
| OpenFIGI verification, if enabled | 1 hour |
| Options chain, Eurex delayed indication | 30 seconds |
| ECB filing FX file except NBB.Stat, public IBKR margin table | 1 hour |
| Overnight history except OFR, Treasury annual curve | 15 minutes |
| OFR historical SOFR archive | 24 hours across eligible completed intervals, subject to a later confirming row |
| Current €STR snapshot | No point cache. A refresh can join an active download, including a matching Agent Data Hub archive request. |
| NBB.Stat | No reusable gateway entry. Up to one minute within the same tax action. |
| ESMA FIRDS publication | 24 hours |
| Eurex dated statistics | 60 seconds |
| Eurex product discovery, raw issuer documents | In-flight sharing only at the gateway. A single issuer lookup can share a verified download internally. |
| Local IBKR account | Separate explicit read. No shared response cache. |

A workspace gateway retains at most 128 entries and 32 MiB by declared
size. Reader pools keep recent workspaces and weak references to live
owners. The public document gateway has 64 entries and 64 MiB. A separate
comparison cache holds up to 64 public series or annual curves and 16 MiB
by declared size. These are admission estimates. Temporary response buffers,
data frames, provider internals and application state consume additional
memory. Never answer a request from the comparison cache.

When a reader extracts a smaller window, check the original entry again
after projection and comparison. A replaced, rejected, evicted or expired
parent cannot establish a current observation. Check both receipt clocks.

For valuation, distinguish the age of the last nonempty price from the age
of its receipt. A market price or FX input more than seven days old carries
a stale status without shortening the normal refresh interval. Monitoring
applies the rule’s own age limit.

Validated ECB fixing archives retain the published cells by day as exact
decimal text. The local safety check accepts divisors from `1e-9` inclusive
to `1e9` exclusive with at most 64 characters in the decimal representation.
Some file formats impose tighter limits. Preserve the published precision.
Reject conversions that would erase a nonzero amount or exceed the
arithmetic range. These checks do not establish economic plausibility.
Only the requested currency and dates are decoded for a
calculation. A second delivery keeps its own observation dates and values.
The release boundary separates editions even in one tax refresh. Current
and earlier years share the same new bulk download. While the older file
is still fresh an earlier year can use it without forcing a new download.
The current year must use the new edition after the cutoff. A batch shares
the original receipt time with the gateway. Reusing an archive cannot
restart its one-hour lifetime. Elapsed time on either the wall clock or
the monotonic timer can expire it, including across suspension.

An annual mirror has a different cache key from an all-years archive.
For USD, GBP, CHF and JPY it includes the currency. Each fixed group of
25 other currencies uses one file per provider and year, including the
seven-day lookback. Key the request by the entire window and release
edition. A missing rate for one currency can prevent that calculation
without invalidating another currency in the same file. Each group has
its own qualification and delivery ID. All formats from a given service
share the same admission and cooldown limits.

For NBB.Stat the process cache lifetime is zero. Related jobs within a
single tax action can share the parsed results for up to one minute.
The comparison ledger retains dates, provider and ordering information,
and decimal equality fingerprints.

Ordinary filing requests use the gateway even inside a batch. Forced
requests in the same batch share the timed outcome, including failures.
Each listing still checks its own dates and prior evidence. A caller joining
completed or in-flight work keeps its remaining attempts for new requests.

Tax refreshes compare retained ECB rates across listings in the same
workspace. Under the workspace lock, each writer replaces the private
`.cache/tax/.fixings-revision` marker before saving a listing. A batch that
sees a different marker rechecks the saved rates before publication, even
when two writes have the same directory timestamp.

For identifier suggestions, the search query alone determines the remote
response. A broad search and an exact-symbol match share that response
and apply their own filters locally.

The Yahoo adapter can share up to 64 scalar profiles for 60 seconds and
16 option expiry maps for five minutes. Each map holds at most 1,024
dated identifiers and the listing terms needed to check the next chain.
Only requests for the same listing wait for discovery. Reusing a map
does not extend the 30-second price lifetime. Transaction
import remembers up to 256 searches per workspace for two minutes on
success or 15 seconds on failure.

Three interface caches sit above these readers.

* Position search retains up to 40 normalized queries per session for two
  minutes on success or 15 seconds on failure. Switching workspace or live
  access mode clears the search and results before any new lookup. Product
  type and reporting currency filter or sort results locally. **Retry search**
  removes just the current entry.
* Maturity selection caches the public list or the failure by product in
  Streamlit for 15 minutes. A manual maturity remains a separate choice.
* Planning shares a pool of four workers. It retains one lookup per
  catalogue product for up to 15 minutes. A failed task is evicted and
  the session waits 30 seconds or until **Retry Eurex data**.

Search results carry the symbols excluded because of contradictory
identifiers, quote units, venues or product types. Compatible duplicate
rows can supply missing fields regardless of their order. Preserve the
exclusions through cache copies and local catalogue merging. A failed
connection may fall back to the catalogue. Explicit contradictions block
the affected live selection even when the conflict appears only during
optional profile enrichment.

An unidentifiable conflict on a refreshed transaction-import query stops
its own automatic suggestion. A separate deliberate choice remains usable
unless there is specific contradictory evidence. Keep a disputed draft
out of the staged mappings until a fresh selection or an explicit removal.
Check the full listing shown when the user selected it. A click from an
earlier opening of the picker cannot select or clear a listing, even if
the query and ticker still match.

**Connect live prices** keeps its current search and review in the session,
scoped to the workspace, file revision and access mode. Reviewing a price
source never authorizes switching to a different listing or clearing a
manual price in a different workspace. A change to the selected listing
requires fresh confirmation.

Retrying at the interface still respects the gateway's cooldowns and
provider stops. These caches hold no holdings, executions or broker data.

For unchanged automatic price and FX observations, personal history can
record a newer confirmation in `.cache/history-market-confirmations.json`
without changing the financial document revision. The cache matches one
exact revision. Keep the later of the embedded and cached confirmation for
each automatic observation. A missing, mismatched or damaged cache leaves
the original document usable. Never confirm a manual row this way. The
reader retains two decoded snapshots, keyed by both inputs when applicable.

History refresh keeps at most 32 completed requests per workspace and 256
in total. Successful requests can cover a subset for one hour. Errors
expire after five minutes. Running and queued jobs keep their own identity.
Monitoring ordinarily keeps eight recent services. Live references and
failed writes can retain additional services to protect unsaved inputs.
Each service shares up to 32 previews covering 120,000 daily observations
in total, or the latest complete series alone if it exceeds that budget.
Evicting a preview leaves the dated file and rule history intact.

Valuation carries the selected price and exchange rate in immutable
per-position metadata. DataFrame and Series copies can use the original
provenance without fetching again. JSON and Arrow table metadata receive
a generic marker. Only the requested view or export selects visible
source fields. Revaluation replaces the map, including for manual prices.

### When a view requests more data

* Positions fetches metrics for Valuation and Income and uses the portfolio's
  account inputs for Risk. Holdings and History skip the metrics request.
  Instrument details can request one listing. Source details reuse the
  result already on screen. Chart retries target failed price or FX legs.
* Importing a study proxy requests adjusted prices and exact-date FX legs
  for the active currencies. Share common legs within the import. Keep
  the last comparison's sources separate from later edits to the draft.
* The ETF source editor fetches the selected official page during preview.
  Saving that preview checks its identity and basket revision without
  repeating the download. An interrupted automatic update can retry after
  five minutes. Its status applies only to the matching snapshot.

### Protecting earlier observations

* Exact request identity includes the semantic key, basis and delivery.
  Listed daily inputs also include a date boundary. Captured metadata
  and normalized fields can cross compatible feature boundaries.
  Copies protect mutable frames and nested records from caller edits.
* Published rates are compared as exact decimals. Preserve known gaps
  within covered windows, annual lookbacks and each Treasury date's
  complete term set. An alternate cannot move a known fixing or revise
  a published rate. A later authoritative correction can retire superseded
  answers. A new trailing publication may extend a matching series.
  For ECB reference FX, the XML archive can establish publication gaps.
  A secondary file can establish its supplied observations. Its omission
  of an unused date leaves that date open for a later consistent file.
  When an alternate is eligible, require the due rate for each event.
  Always recheck the saved lookback.
  When a mirror confirms the same effective date and rate, the tax record
  identifies the latest delivery and separately retains the original XML
  confirmation and its request time. This allows other listings to recognize
  a correction after restart. The mirror cannot extend that authority to
  new rates, longer gaps or more recent conflicts.
* The comparison cache survives ordinary response eviction. A restart
  or its own eviction removes that protection. Features compare with
  their saved evidence where available, including listing details, price
  and FX caches, charts, risk, monitoring, studies, tax and fund snapshots.
  Preserve the previous record when a refresh conflicts or lacks coverage.
  Leave a legacy record unattributed unless its format identifies the
  original source. Monitoring version two explicitly marked synthetic
  data. For other old rows, only a series pinned to Yahoo can recover
  Yahoo attribution from that format. Never infer a provider from a
  similar value or today's default.
* Delayed futures quotes in version-one `futures-quotes.json` retain the
  original rows. A successful refresh adds a `terms` constraint for reuse.
  Match the exchange, product, expiry, product ISIN, units, multiplier,
  tick, return convention, last trading day and final settlement day.
  A catalogue rename does not change those economics. Earlier files lack
  the original terms. They still require a matching catalogue contract,
  a price within its trading life and valid market and receipt times.
  A later refresh cannot certify the original terms of an older row.
  Retain incompatible evidence for review. Manual marks and posted
  settlements follow their own selection rules.
* Option marks bind new automatic observations to their provider symbol
  in `quote_symbols` and in a version-one evidence line. Both must agree.
  Recheck the symbol across the whole book, exercise and delivery terms,
  expiry, right, strike and currency before using a mark or close.
  A trade or spot after delivery cannot become valid by waiting for a cache
  hit. Keep a valid premium on its own if the spot cannot be verified.
  Manual entries remain independent. For a same-day edit, `reused_inputs`
  keeps omitted automatic prices, original source, available observation
  times and any delta or implied volatility dependent on those prices.
  The original quote row contains only independent manual values. A typed
  price counts as explicit even when it equals the previous observation.
  Use the full contract identifier for a close if the provider symbol is
  ambiguous. Refuse ambiguous CSV columns before writing.
* Option marks can include a separate `curve_inputs` map alongside the
  original version-one quote rows. It records the selected Treasury day,
  all reported maturities in percent and delivery metadata. A January
  estimate only requests the earlier year when the mark year has no
  eligible row and the seven-day lookback includes December. In that case
  the December yield remains the rate input. The separate `mark_year`
  field preserves which January publication established the missing dates.
  There is one exception on the first scheduled January session before
  noon in New York. No same-day curve can pass the time check yet. Use
  the last scheduled December row from a validated prior-year archive
  and record the time of the calendar check in `before_first_release`.
  This does not certify any January gaps. A previously observed January
  publication blocks the shortcut, even on another contract. Recheck
  the clock after fetching the inputs. From noon, require the normal
  annual file checks before adding a new estimate.
  Compare the latest eligible curve date across all automatic marks, even
  for an observation that arrived before the scheduled deadline. Check
  acquisition order for both annual publications. A new confirmation can
  advance that evidence with unchanged yields. A cache hit reuses it.
  An alternative delivery cannot fill those gaps after restart. When
  a newer premium lacks model inputs, the separate `prior_rates` map
  retains the last accepted automatic rate per contract for comparison.
  A manual edit keeps this comparison separately in `manual_rate_checks`.
  It never supplies the current price, Greeks or assumptions. A new complete
  automatic estimate replaces the comparison entry. Older writers can drop
  the optional price inputs and curve comparisons when saving an unrelated
  mark. Use a separate workspace copy when testing an older build.
* A fresh €STR snapshot must have the [scheduled reference date](https://www.ecb.europa.eu/stats/financial_markets_and_interest_rates/euro_short-term_rate/html/eurostr_overview.en.html).
  Each delivery and each waiting reader checks the 08:00 Frankfurt cutoff.
  Count back one TARGET day from the last scheduled release.
  The [ECB calendar](https://www.ecb.europa.eu/ecb/contacts/working-hours/html/index.en.html)
  distinguishes TARGET closures from local office holidays. Keep the prior
  record on delay. Never construct a rate from the publication calendar.
  At 09:00 check for the revision window. Agent Data Hub
  supplies one full ECB history for both exact windows and the latest
  effective date. Require live status, the original ECB series and percent
  unit, agreement with its verification points and every publication due.
  Matching mirror observations preserve the authority of an earlier ECB
  delivery to correct its own rate. A mirror cannot overrule an official
  correction or conceal a disagreement among current deliveries.
  New futures histories retain the publisher's exact percentage alongside
  each annual fraction. Check older files at their original precision.
  A mirror can extend the series only if it preserves overlapping values
  and gaps inside the previous interval.
  An older matching delivery cannot roll back the time used for later
  corrections. Saved references and histories may also retain
  `rate_confirmations`, the official delivery IDs and effective dates
  they confirmed before a different service delivered the same values.
  The current source remains visible. New dates added by a mirror gain
  no official confirmation. A changed value needs its own confirmation.
  Compare the effective day in a saved margin reference with any overlapping
  futures history in the same workspace. Select deliveries before acquiring
  the workspace lock and recheck intervening changes before publication.
  Recheck the €STR publication and revision times after the margin
  download and any wait for the lock. Keep the existing pair if either
  deadline has changed which release is due.
  An authoritative revision can supersede an earlier mirror. The older
  snapshot stays intact and cannot supply a conflicting starting rate.
* [SONIA](https://www.bankofengland.co.uk/markets/sonia-benchmark/sonia-key-features-and-policies)
  first publishes at 09:00 London time on the next London business day.
  The free database is due by 10:00 on the following business day. When
  XML is eligible, both formats must contain all observations due in the
  requested window. Validate metadata on the enclosing XML elements as
  well as the series and observations. Check the London calendar, including exceptional
  holidays, and reject observations that could not yet have been published
  at request time, even as partial evidence against an alternative. A current
  window can refresh at the database deadline. Keep the original percent
  and effective day, with the delayed status visible to the reader.
* A study's lookback can start before the first effective date in the
  benchmark series. Overnight histories reject observations before January 2,
  1997 for SONIA, April 2, 2018 for SOFR and October 1, 2019 for €STR.
  Skip the download when the entire interval predates the series. These
  limits also apply when the primary is the only eligible delivery.
  Check the New York Fed series from inception for every due effective
  date in the interval. OFR requires the entire request to be within its coverage.
* A document that lacks required dates can still establish a conflicting
  observation. Preserve every qualifying effective date seen in that
  request, including observations published ahead of their deadline.
  A valid Treasury date with a missing maturity still constrains the
  reported yields. Only a complete alternative can supply a calculation.
  Compare the reported values within the same request even
  when the missing date is known only from a prior selection or saved file.
  A concurrent correction on one rate date cannot excuse a second
  disagreement on another date in the same request.
  Never publish a failed document into the shared comparison cache.
  Try an exact request when a wider cached response lacks coverage.
* [ECB reference FX](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)
  normally updates near 16:00 Frankfurt time on TARGET days. To limit
  premature observations the app rejects a same-day fixing requested
  before the usual 14:10 central bank consultation. At 16:15,
  after a local grace period, a current-year conversion still using an
  earlier rate for today may recheck once. If a refresh started before
  that boundary fails, keep the pending release time alongside the
  previous observations. A failed post-release attempt consumes that
  recheck. Provider cooldowns and historical file lifetimes still apply.
  Reject holiday rows. Under a multi-source
  policy require the due fixing for each event, including the previous
  TARGET day for a weekend. An XML-only request preserves the original
  seven-day lookback and flags missing scheduled observations as incomplete.
  In a partially covered year, EXR requires explicit event dates. Limit
  both the returned rates and the comparison evidence to the verified
  period, from February 1 for ISK in 2018 and through March 1 for RUB in 2022.
* The US calendar also applies when only the Treasury CSV is available.
  Until noon in New York the app rejects same-day curves as premature.
  From 18:00 it requires all dates due that day. These local cutoffs
  allow for early closes and delays. The app checks the original request
  time for premature rows and the current time for missing publications.
  Recheck the delivery timestamp and the last curve due through the
  mark date after loading dividends and on reuse within an option batch.
  A clock reversal cannot make a future receipt valid. The cache edition
  advances on a scheduled publication, including a dated empty row.
  Weekends alone cannot trigger a new edition.
  YieldWatch uses one rolling two-year file for the current and previous
  New York calendar years. Older years require an official delivery.
  For the current year, allow the mirror from 06:30 on the calendar day
  after a Treasury publication until noon on the next publication day.
  This conservative window includes intervening weekends and holidays.
  A complete prior year is eligible throughout the day. Recheck the window
  before download, on reuse and before attaching a new estimate to a
  premium. Keep existing recorded estimates with their input dates.
  Select an entire annual curve from one file. Recheck dates even on
  warm reads.
  A late official file can still expose a conflict on overlapping terms.
  It cannot supply any missing cells in a different delivery. The mirror
  omits the empty October 2010 publication, so only official files can
  supply that year. Review the bounded US schedule before extending
  mirror eligibility beyond 2027.
* Valuation normally rechecks prices after 15 minutes. Price history
  normally uses an hour, monitoring five minutes and analytics a day.
  Chart files without provider evidence keep the original fields. Files
  with evidence include the source in the same atomic write. Older apps
  that accept only the original fields cannot read those enriched files
  and may attempt a download. Use a separate restored workspace to test
  a downgrade.
  Reading an existing delivery does not reset its age. A converted chart
  uses the oldest input time. Profile fields can predate a fund supplement.
  Failed attempts have a separate clock for retries.
  Calendar boundaries, errors, changed evidence and explicit refreshes
  can require earlier work. A completed purchase-day FX observation has
  a much longer lifetime than an estimate. A missing weekday close within
  the seven-day purchase lookup can still yield an earlier eligible rate.
  After the purchase day ends, recheck on demand at most hourly on the
  following day and daily through the first week, with one final check
  on a later visit. Known closed days alone do not trigger this check.
  Saved purchase conversions stay fixed. Eligibility for calculations
  always depends on the underlying observation date and session.
* Stopping reuse does not delete a saved observation. Workspace backups
  can contain caches and prior revisions. Do not admit a source that
  requires deletion, excludes local persistence or restricts exported
  values until the complete storage and export lifecycle supports its terms.
  [Duplication and deletion](user/storage.md#portfolios) recognize dated
  settlement files and app-generated tax backups. User-supplied CSV files
  remain outside deletion. A funding study keeps the digest and recorded
  price evidence of the input it used, even while a later edit makes the
  current result stale.

## Transport, credentials and privacy

Use the approved host and request shape in each adapter. Restrict redirects,
body and archive sizes. Validate the original identity before an SDK can
fill missing fields or substitute a requested symbol. Keep response bodies,
queries, credentials and personal labels out of diagnostics. Aggregate
`Gateway.counts()` reports capability, delivery and event. It contains no
provider arguments. The reader records selected scalar metadata separately
from raw Yahoo responses. SDK working files are isolated to the running
process. Unclean termination may leave temporary files.

Only local credentials belonging to the individual user are eligible.
For the inactive OpenFIGI verification adapter, the optional
`PORTFOLIO_OPENFIGI_KEY_FILE` points to an absolute, regular, local file
outside the repository and every portfolio. Restrict it to the current
user. Store a single key on one line. The adapter can work without a key.
It reads the file only after admission and uses a header on a fixed HTTPS
endpoint with redirects disabled. A key does not enable the adapter or
grant rights beyond the account. Never commit a key or include one in an
installer, workspace, support log or backup.

The authenticated broker client is limited to explicit local account
requests. The managed broker session stays with the broker. Keep it
separate from indicative public margins. GitHub updates, installation,
help links, local browser traffic and test tools have distinct purposes
and are outside the financial provider registry.

## Extending and qualifying a source

1. Write down the exact contract, intended audience, upstream source and
   acceptable coverage. Verify permission for automated access, display,
   calculations, local storage, backups, derived outputs and distribution.
   Record quotas, identification, attribution and deletion obligations.
   Treat unknowns as unresolved. A successful response proves reachability.
2. Implement the smallest typed adapter for the supported subset. Inject
   transport, validate identity and dates, normalize units explicitly and
   reject contradictory metadata. Declare host scope, retry eligibility,
   budgets and size estimates. Add it as a candidate. Keep pins and manual
   evidence intact.
3. Compare the candidate with the authoritative publication on the same
   calendar and observation basis. Measure date sets, exact values or a
   justified market-specific tolerance, lag, missing and malformed rows,
   ambiguity, quota headers and latency. Include corporate actions, currency
   subunits, genuine missing dates, publication delays and year boundaries.
   Measure different upstream dependencies separately from format diversity.
4. Compare at least three distinct publication dates. Historical data
   can establish agreement on earlier releases. Count a repeated value
   for the same date only once. Measure delivery latency and availability
   separately using actual timed requests. Keep redacted evidence outside
   Git and document untested release windows and longer-term reliability
   gaps. No short sample establishes an uptime guarantee.
5. Exercise the real decision path offline using invented providers and
   fault injection. Test timeout, refusal, throttling, malformed data,
   empty, partial and conflicting responses, concurrent refreshes, cache
   eviction, recovery, restart and export. Verify that every supported route
   survives the intended outage and an ineligible route makes zero calls.
6. Activate only the proven capability and subset. Recheck call counts,
   cold and warm interactions, saved file compatibility, source labels
   and calculations with the original provider unavailable. To withdraw
   a route, remove its policy entry and restart the app. Preserve previously
   saved source IDs, observations and user choices.

Run the common checks below, then the adapter and consumer suites. Ordinary
tests must use synthetic inputs and make no external requests.

```sh
uv run pytest tests/test_market_boundaries.py tests/test_acquisition.py tests/test_acquisition_adversarial.py tests/test_refresh_queue.py
```

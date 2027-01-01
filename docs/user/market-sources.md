# Market data sources

Check the **observation date** before using a value. A benchmark can be
published the following business day and downloaded several days later.
A retrieval time tells you when the app received the data. A saved value can
survive a failed refresh. Older snapshots may lack delivery details.

## When the first source fails

If a publication is unavailable, the app can try another delivery of the
same data. A second format can help if a file is unreadable. It cannot
solve a publisher outage. The app keeps explicit source choices and manual
values. It never combines partial files to complete a calculation.

| What you need | Order of eligible sources |
| --- | --- |
| ECB exchange rates for tax evidence | ECB archive, ECB Data Portal, Bundesbank, then Frankfurter with the ECB selected. The date and currency determine which sources qualify. |
| €STR | ECB Data Portal first. For the latest rate the app can also try the ECB web page. The final backup is [Agent Data Hub](https://api.agentdatahub.de/nutzungsbedingungen). |
| SONIA | Bank of England CSV, then XML on the same service. |
| SOFR | New York Fed first. The [Office of Financial Research](https://www.financialresearch.gov/short-term-funding-monitor/api/) can verify a completed historical period when it has a later observation. |
| US Treasury yields | Official CSV, official XML, then [YieldWatch](https://yieldwatch.io/methodology/) for eligible annual files. |

These backups still depend on the original publisher. If a scheduled
observation is missing or the sources disagree, parts of a calculation
can remain unavailable. For example, an option premium can be usable
even if its model estimate is missing. Market FX and the ECB reference
rates used for tax calculations serve different purposes.

## Prices, FX and listing selection

The app contacts external providers directly from your computer. A request can
reveal a search term, ticker, identifier, currency pair or date range. The
providers can also see your IP address. Automatic data sources receive no
account balances, position sizes or acquisition costs. A separate local broker
connection handles the accounts you request.

When you match transactions from a CSV, the app may search for an ISIN,
an exchange symbol or a currency pair. A label of one to five capital
letters can look like a ticker. Check the asset column for private labels
before importing. Only enter public information in a listing search.

* [Yahoo Finance](https://finance.yahoo.com/) supplies listing searches,
  daily prices, market FX, company metrics and listed option chains.
  [Business Insider Markets](https://markets.businessinsider.com/) can suggest
  identifiers. A suggestion needs a separate listing or issuer check. Verify the
  exchange and currency before connecting a listing. Unresolved identifiers
  can be entered manually.
* [Gold API](https://gold-api.com/) supplies USD prices per troy ounce for
  physical precious metals. Its update time describes the upstream reading.
  When a new reading arrives, the app checks that it is at most two minutes
  old. A previously saved price can be older.
  An exchange-traded metal product has its own listing and fees.
* [Prices and performance](performance.md) use different observations for
  current value, transaction-day conversions and total returns. During the
  trading day a current quote can still change. Dated FX waits for the daily
  bar to finish in both UTC and the source time zone. For a purchase, the
  app checks the purchase date and the seven preceding calendar days.
  A new cost estimate using current FX requires a successful lookup.
  Its oldest FX input must be no more than seven days old.

Matching requests can share a download. **Refresh prices** requests new data
within provider limits. A rate limit or temporary failure can pause requests
across views. Refusal by a public source stops automatic use of that route
for the rest of the process. You can sign back in to a local broker session.
A saved price may still be visible with its original date.
For portfolio valuation, a market price or exchange rate more than seven
days old appears as stale even after a successful download. The amount
still uses that observation. A cross rate inherits the warning from either
input. Manual prices keep their own dates. Monitoring uses each rule’s
age limit.
Open a position’s details or choose **Source positions & price details**
and **Show price details** below the Exposure results. Account balances
show the conversion used for valuation. Manual rates retain their original
currency pairs and entry dates. Cross rates show their separate inputs.
The retrieval time tells you
when the app received a price. The observation date tells you when it was
priced. Tax forecasts identify when a failed refresh left a saved price
in use. Older records can lack source information.

The app keeps manual values, selected proxies, approved conversions and
recorded transactions. It does not replace a missing close with an index,
nearby contract or reference fixing. Check [Monitoring](monitoring.md)
before acting on a rule whose data is stale or unavailable.

Availability in the app is separate from permission to collect or reuse
the data. Check [Yahoo’s terms](https://legal.yahoo.com/ie/en/yahoo/terms/otos/index.html)
and the restrictions on automated collection. [Business Insider’s terms](https://www.businessinsider.com/terms)
cover the Markets site and prohibit automated copying. No separate permission
for these uses has been established. Review the applicable terms before
retrieving or sharing data. A backup can retain cached values even after
the app stops using them for new calculations.

## Bank interest in studies

The publisher sets the rate. A different service can deliver the same
publication. For example, an €STR entry marked **Agent Data Hub** still
uses the ECB rate. Check the effective date and retrieval time in the
saved assumptions. A delayed or incomplete release can leave the last
confirmed value in place.

In [advanced futures studies](futures.md), choose the benchmark currency
under **Cash, collateral and currency**.
A benchmark updates the bank yield for its currency on the dates returned.
When a study starts on a weekend or holiday, the request includes the
preceding scheduled rate date within seven days. The entry keeps its
original effective date. A missing rate is never inferred from a later one.
Manual bank rates and your broker credit and debit rates stay as entered.
If a download conflicts with saved observations, the schedule stays intact.
Delete a manual override to let the next import fill that date.
The app divides the published annual percentage by
100, so 2% appears as 0.02 in the schedule. The rate applies from its effective
date until another rate replaces it. A prospective run can therefore carry the
latest known rate far into the future. Check the last observation before running.

| Currency | Published overnight rate | Days in the annual divisor |
| --- | --- | --- |
| EUR | [European Central Bank, €STR](https://data.ecb.europa.eu/data/datasets/EST/EST.B.EU000A2X2A25.WT) | 360 |
| USD | [Federal Reserve Bank of New York, Secured Overnight Financing Rate (SOFR)](https://www.newyorkfed.org/markets/reference-rates/sofr) | 360 |
| GBP | [Bank of England, SONIA](https://www.bankofengland.co.uk/markets/sonia-benchmark) | 365 |

The free [SONIA database](https://www.bankofengland.co.uk/markets/sonia-benchmark/sonia-key-features-and-policies)
can update early. The app expects the rate by 10:00 London time on the
business day after first publication. A historical study uses the
effective dates available now. Revisions and publication delays can make those
inputs different from what you could have known at the time.

Use the help beside a benchmark for delivery details. The read-only **Bank rate
details** column travels with downloaded observations in the grid CSV.
Older schedules can identify the publisher from the recorded currency and
source link alone. In that case the provider and retrieval time remain unknown.
Changing the bank rate, currency or date removes its downloaded attribution.
Changing only a broker rate keeps the bank evidence. **Bank rate inputs** in
the results identifies the imported schedule. If another provider later
returns the same rates, existing results and their exports keep the original
source until you run the study again. A particular path may use only some dates.
The sample path CSV carries the notice once, on its first row.

## Publisher notices

- **European Central Bank.** The ECB makes the original statistics available
  free of charge. The app converts units and calculates interest, financing
  spreads and scenarios. See the [ECB conditions](https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html)
  and [ESCB statistical terms](https://www.bundesbank.de/en/homepage/user-information/terms-of-use-regarding-the-reuse-of-escb-statistics-621188).
- **SOFR © Federal Reserve Bank of New York.** The [New York Fed terms and
  reference rate disclaimers](https://www.newyorkfed.org/privacy/termsofuse#use_restrictions)
  apply. The New York Fed has no affiliation with Portfolio Breakdown and
  provides no approval, endorsement or recommendation. It accepts no
  responsibility for republication or liability for use. DTCC Solutions LLC,
  its affiliates and data suppliers also disclaim liability. The app converts
  percentages to annual fractions and computes study results. Check the
  publisher’s prescribed notices before presenting SOFR data or related
  results. The app and its exports contain a summary.
- **SONIA © Governor and Company of the Bank of England.** The Bank of
  England holds the registered trade marks “Bank of England” and “SONIA”.
  See the [Bank’s SONIA attribution](https://www.bankofengland.co.uk/legal) and the
  [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).

## Tax and fund evidence

In [Taxes](taxes.md), choose **Include sources in CSV** to distinguish your
corrections, recorded observations and downloaded data for each input.
After a failed refresh, the source column for each retained download
keeps its original retrieval details and shows the date of the failed check.

- The [ECB reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)
  give foreign units per euro. The app divides a foreign amount by the fixing
  on the relevant date or up to seven calendar days earlier. Check the actual
  fixing date. Your broker may have executed a different exchange rate.
- German annual *Basiszins* · Source: Deutsche Bundesbank. The Finance Ministry
  publishes the rate under [§ 18 InvStG](https://www.gesetze-im-internet.de/invstg_2018/__18.html).
  Check the [Deutsche Bundesbank series](https://statistiken.bundesbank.de/statistiken-de/zeitreihen/BBSIS/D.I.ZAR.ZI.EUR.S1311.B.A604.R15XX.R.A.A._Z._Z.A)
  against the ministry announcement for the selected year, for example [2026](https://www.bundesfinanzministerium.de/Content/DE/Downloads/BMF_Schreiben/Steuerarten/Investmentsteuer/2026-01-13-basiszins-berechnung-vorabpauschale.html).
- [ESMA FIRDS](https://registers.esma.europa.eu/publication/searchRegister?core=esma_registers_firds_files)
  is freely accessible. The app interprets the classification code to infer
  distribution policy. Verify the share class and payments with the issuer.
  [ESMA reuse conditions](https://registers.esma.europa.eu/publication/legalNoticePage) apply.

For fund costs and holdings, check the exact ISIN, portfolio date and any proxy
label. Issuer documents and data have their own terms, including
[iShares](https://www.blackrock.com/de/privatanleger/compliance/terms-and-conditions),
[Xtrackers](https://etf.dws.com/de-de/footer/nutzungsbedingungen/),
[Vanguard](https://www.vanguard.co.uk/professional/terms-and-conditions),
[State Street](https://www.ssga.com/de/en_gb/footer/terms-and-conditions),
[Amundi](https://www.amundietf.lu/en/individual/terms-of-use) and
[VanEck](https://www.vaneck.com/corp/en/legal).

When reading Consors statements, the app checks currency and fund codes
against a local list from [SIX](https://www.six-group.com/en/products-services/financial-information/market-reference-data/data-standards.html).
A recognized code alone does not provide an exchange rate. The
[geography guide](exposure.md) describes the separate country mappings.

## Derivatives

When a stock quote is newer than the option trade, the USD option model
can estimate implied volatility using the last completed one-minute bar
at or before the trade. The close must be within 30 minutes on the same
New York trading day. The model holds this volatility constant when
estimating sensitivities at the newer stock price. Check the times and
source under **Assumptions**. If matching fails, the premium remains
available without this estimate.

[US Treasury daily nominal par yields](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve)
supply an option model input. The app takes a curve up to seven days old,
interpolates between available maturities, holds the nearest yield outside
that range and estimates a continuously compounded rate.
The assumptions column and its export identify the delivery, including
[YieldWatch](https://yieldwatch.io/methodology/) when credited. A January
mark may use a December yield after checking January dates. The summary
names both sources when they differ. Before noon in New York on the first
scheduled January session, the model can use the last published December
curve. The assumptions show that the first January curve was pending
when checked. A later refresh can replace that estimate.

For the separate futures reference rate, the app uses one €STR observation
from the preceding seven calendar days. Check the effective date before
using the rate. A later official correction in saved history can invalidate
the snapshot for that day. A corrected snapshot can also invalidate an older
rate used for historical cash or financing. Refresh the affected data in
the futures study. Both files keep their own rates until you refresh them.
Manual assumptions and calculations on unaffected dates remain available.

In [Contract history](futures.md), the Eurex catalogue date covers the
product specification. The price can come from a different source.
Check the maturity and business date for [Eurex settlements](https://www.eurex.com/ex-en/data/statistics/market-statistics-online).
A reconstructed futures path uses a proxy. [IBKR overnight margins](https://www.interactivebrokers.ie/en/trading/margin-futures-fops.php)
are indicative per-contract requirements. Your account totals can differ.

Before sharing a CSV, report or backup, remove personal information and check
the original provider's terms for your audience, including any required wording.
Free access alone gives no assurance that you may republish the data.

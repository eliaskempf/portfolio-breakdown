# Vorabpauschale estimates

**Taxes → Vorabpauschale** estimates the annual fund amount and its German
private-investor tax charge. Select a calculation year, broker/accounts and ETFs.
The result includes capital gains tax, solidarity surcharge and optional church
tax. Set the allowance and church tax beside the calculation year.
Choose **Review inputs** on a fund/account
row to see its evidence or correct its inputs. On a narrow screen, select the
underlined fund name. The estimate does not book transactions or claim to reproduce a
bank's tax statement.

Accounts with matching names have separate numbers in the selector, review
and CSV. Renaming a journal account keeps the selected funds and allowance.
Choosing a different set of fund holdings resets the allowance. Separate
custody accounts stay distinct even if they share one cash account.

Completed years use ownership at 31 December. The current-year forecast keeps
current shares and the latest available price unchanged through year-end, with
no future trades. It uses observed distributions plus any additional expected
amount entered in **Review inputs**. The price date and forecast basis remain
visible. The supported calculation years are 2018–2026; a new year needs its own
published rate, never the previous year's rate.

## Inputs and completeness

Applied history supplies acquisition months, remaining quantities, FIFO sales
and transfers. Acquisition months follow recorded transaction dates, not
settlement dates; verify imported dates if the source uses booking dates.
Purchase prices and fees are not needed. Shares bought during the
year receive the remaining calendar months' fraction, including their purchase
month. Sold shares do not contribute. Transfers between your own depots retain
original acquisition dates. FIFO is calculated within a depot/share class before
combining accounts; allocation sleeves are not separate tax depots.

Year-start and year-end **redemption prices** are the legally preferred fund
prices. Market prices are the statutory fallback when no redemption price is set
(or it is not set continuously at least monthly). Otherwise the app's market
prices are an explicitly labelled approximation.

**Review inputs** shows the values used for the selected fund, account and
year. The preview updates when you change a selection, press Enter in a field
or leave it. It shows the tax for that account before the allowance. **Save tax
inputs** applies fund inputs across all accounts, including accounts outside the
filter. **Cancel** discards your edits.

Edit the EUR prices per share directly. When you enter both prices, you can
also select their basis. A reset beside a manual entry restores the available
data. Changing one field leaves other detected values automatic. You can save
edits without supplying a source. Previously saved notes remain visible.

The app divides each foreign-currency price or payout by the ECB reference
rate in foreign units per euro. If the event falls on a non-publication day
it uses the latest earlier rate, up to seven days old. Field help and the
optional CSV sources show the event date, the rate and its effective date,
and which service delivered it when available. Older saved prices may lack
these details. Source: ECB statistics.

Distributions mean the fund's whole-year gross distributions per share, including
payments before you acquired shares. They are not just your personal net cash
receipts. The estimator uses recorded positive gross payouts or sets payouts
to zero for an identified accumulating share class. An empty download alone
cannot establish zero. If the policy is unknown, the row asks you to identify it.
A known distributing fund needs an amount. Conflicting policies or payments for
an accumulating share class require review.

For an ETF with an exact ISIN, the app reads the payout attribute of the ETF
classification code in [ESMA FIRDS](https://registers.esma.europa.eu/publication/searchRegister?core=esma_registers_firds_files).
It downloads a public weekly file by date and matches the ISIN locally. The
parsed index is cached by year. The estimator checks the last scheduled Saturday
of the selected year through today and can use the preceding week if publication
is late. **Refresh** retries the lookup. A single snapshot cannot establish
whether the policy changed during the year.

The app also reuses issuer facts and verified income policies on file. Evidence
from the chosen year takes precedence. If only a different year's policy is
available, the estimate labels the assumption. In **Review inputs**, open the help
beside a detected value for its source and check date. A check date records when a
policy was observed. It does not establish when the policy took effect.

Automatic detection works for earlier years without rewriting saved inputs.
**Distribution policy** shows the detected choice when available.
Choosing **Accumulating** or **Distributing** sets it manually for the selected
year. **Reset policy** resumes detection. A distributing fund's editable gross
payout field uses available payments. Entering a different amount leaves
automatic policy detection active. **Reset payouts** restores the reported
amount. For a forecast, enter the total so far and additional expected payouts
separately. **Manual total** lets you supply an amount without classifying the
fund. **Market history** explicitly accepts a downloaded total, including zero.

Market distributions use provider event dates, which may differ from payment
dates. Supply the annual EUR total for a more precise calculation. A quote in
subunits such as pence does not establish dividend units; ambiguous downloaded
distributions remain unavailable until reviewed.

Prices, distributions and quantities must use consistent share units. Downloads
reverse provider split normalization and normalize to the calculation boundary.
Conflicting split evidence requires review. Missing acquisition dates, unexplained
balance replacements or unsupported events leave the affected result unavailable.
An applied confirmation that ownership began with the first recorded purchase
establishes zero holdings before that purchase. An ordinary later balance snapshot
does not establish earlier ownership, even when its recorded balance is zero.
**Complete acquisition history** appears when the account needs review or has
saved corrections. Enter the remaining shares and original acquisition dates
for this account only. The acquisition month affects the share of the annual
amount. These entries leave portfolio history unchanged. A change to history
requires another review before saved lots can be used. Historical selection
includes zero-share and retained closed positions. Unlinked histories need their
fund status reviewed and may lack a usable name or price listing.

**Include unclassified funds** shows positions whose
investment-fund status is not known. Confirm **Investment fund** in their review
before including their amounts. An ETF name or an investment taxonomy does not
establish tax classification.

## Optional tax settings

**Teilfreistellung** is independent of payouts. Automatic selection requires an
explicit German investment tax category for the exact share class in the saved
issuer data. Availability is limited. For example, the app can retain the category
when checking a WKN against German Xtrackers data. The ETF name, index, portfolio
category and holdings mix do not establish eligibility. A classification checked
in a different year is marked as an assumption.

Without a reliable classification, **None · 0% assumed** means the estimate uses the
full amount. Check the fund documents for that year and choose a rate in
**Review inputs**. A confirmed **None / not applied** keeps zero even if new
evidence appears. Older versions could save zero by default. **Saved 0% · review**
keeps that value until you confirm it, select a rate or choose **Reset rate**.
The ordinary private investor rates are 30% for equity funds, 15% for mixed
funds, 60% for property funds and 80% for foreign property funds. The rate
applies across accounts for that fund and year. The fund CSV includes
assumptions and review flags in **Status**.

Church tax defaults to zero; 8% and 9% are available. Its deduction reduces the
capital gains tax base rate through the statutory formula. Solidarity surcharge
is included. Loss offsets, foreign-tax credits and personal income-tax assessment
are not modelled.

The estimate identifies the price basis used by the selected holdings. When
the summary shows **Mixed price bases**, choose **Review inputs** on a fund row to inspect its price basis.
Under **Calculation and sources**, **Download fund estimates** exports the selected
fund/account rows as CSV. Unavailable amounts remain blank. When a policy
comes from ESMA FIRDS, **Status** identifies it as derived from the ETF
classification code. The component table credits Deutsche Bundesbank for
the *Basiszins*. Keep these credits with any copy you forward.

Select **Include sources in CSV** for the origin of each input and the
*Basiszins* series link. A policy from a fee you entered appears as
**Saved fund fee** with its date. Its private source note stays out of
the export, even if it points to the same URL as a register record.

For longer lists, search by name. **Select matches** and **Clear matches**
affect only the search results. The estimate still includes selected holdings
outside the search results. The account
and fund selections carry across calculation years. A selected holding outside
the available scope is omitted and is included again when it becomes eligible.

**Available allowance** is the amount still available for the selected scope in
the *receipt year*, which follows the calculation year. It defaults to €0 and is
applied once to the combined taxable amount. Changing the selection or year resets
it; fund rows show tax before allowance. Do not reuse the same available allowance
in independent estimates and then add the after-allowance tax totals.

The headline is a **partial subtotal** whenever selected funds remain unavailable.
The table identifies the gaps; missing results are never silently treated as zero.
All results remain estimates, including calculations with manually supplied fund
prices. Special cases such as mergers, liquidations, transfers to another owner,
changes of residence or changes of tax classification need separate review.

## Calculation and official sources

For per-share year-start price `P0`, year-end price `P1`, gross annual
distributions `D` and the year's Basiszins `b`:

```text
base = min(P0 × 0.70 × b, P1 − P0 + D)
annual amount = max(0, base − D)
lot amount = annual amount × remaining shares × acquisition-month factor
```

The factor is `(13 − purchase month) / 12` for purchases during the year, otherwise
one. Sum unrounded contributions and round once per depot/share class to cents.
Apply the selected Teilfreistellung, then deduct the available allowance once.
With church-tax rate `k`, capital gains tax is `tax base / (4 + k)`, church tax is
that tax times `k`, and solidarity surcharge is 5.5% of that tax. The surcharge
truncates fractions of a cent. Displayed monetary estimates use cent precision;
bank posting and aggregation conventions can differ.

The rules and annual parameters use only official German documentation:

- [§18 InvStG: calculation, monthly reduction and receipt](https://www.gesetze-im-internet.de/invstg_2018/__18.html).
- [BMF, 21 May 2019, paragraphs 18.2–18.12: precision, currency conversion and prices](https://www.bzst.de/SharedDocs/BMF/DE/Downloads/bmf_schreiben_20190521_InvStG_18_anwendungsfragen.pdf?__blob=publicationFile&v=1).
- [§20 InvStG: Teilfreistellung](https://www.gesetze-im-internet.de/invstg_2018/__20.html).
- [§32d EStG: tax and church-tax formula](https://www.gesetze-im-internet.de/estg/__32d.html), [§4 SolzG: solidarity surcharge](https://www.gesetze-im-internet.de/solzg_1995/__4.html).
- [Annual *Basiszins*](https://www.bundesbank.de/de/statistiken/banken-und-andere-finanzielle-unternehmen/investmentgesellschaften) · Source: Deutsche Bundesbank. The app uses the first published daily observation of each calculation year.
- [BMF 2025 rate: 2.53%, receipt 2 January 2026](https://www.bundesfinanzministerium.de/Content/DE/Downloads/BMF_Schreiben/Steuerarten/Investmentsteuer/2025-01-10-basiszins-vorabpauschale-zum-2-1-2025.pdf?__blob=publicationFile&v=2).
- [BMF 2026 rate: 3.20%, receipt 4 January 2027](https://www.bundesfinanzministerium.de/Content/DE/Downloads/BMF_Schreiben/Steuerarten/Investmentsteuer/2026-01-13-basiszins-berechnung-vorabpauschale.pdf?__blob=publicationFile&v=1).

Saved overrides, optional settings and reviewed lots live in the private
`tax-inputs.json`; fetched observations live under `.cache/tax/`. Saves use the
workspace's normal revision checks and backups. Market refreshes never overwrite
manual inputs. The feature loads and calculates only when Taxes is open.

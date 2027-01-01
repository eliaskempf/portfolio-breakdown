# Storage, privacy and recovery {#storage}

## Manage portfolios {#portfolios}

Use the portfolio selector in the header to switch portfolios or choose
**New portfolio**. Enter a unique name. The new portfolio opens empty in
**Positions**. Choose **Set up your portfolio** to start with currency and
categories, or enter or import holdings directly. The app keeps the original
folder in place and gives each new portfolio its own folder alongside the
launch folder.

Save edits before switching or changing the portfolio list. All tabs connected to the same running app share
one active personal portfolio. A switch closes unsaved forms and invalidates
earlier save requests. Each shortcut or custom launch path remembers its
last personal selection across restarts.

Choose **Manage portfolios** in the selector, then **Actions** beside a portfolio.

- **Rename** changes the display name without moving files.
- **Duplicate** opens an independent copy of the saved holdings, transaction
  history, categories, targets, fund data and settings. Edits to either
  portfolio stay separate. A funding study that uses the local
  `futures-return-history.json` or `funding-history.csv` reads the copy’s
  file. A path you selected outside the portfolio still points to that
  external file. Save the settings again before moving an older workspace
  to make either standard local path portable.
- **Archive** hides a portfolio without removing its data. Expand **Archived
  portfolios** and choose **Unarchive** to bring it back.
- **Delete** asks for confirmation with the name and folder. **Archive instead**
  keeps the data. **Delete permanently** removes recognized portfolio files,
  including local document backups. Exported backups and unrelated files
  remain, as do imported CSV files such as `funding-history.csv`.
  The folder itself may remain on disk. If cleanup is interrupted,
  restart the app to finish it. If the folder is missing, **Remove from list**
  forgets the entry without deleting files.
- Clear **Show demo portfolio in selector** to hide the temporary demo across
  launches. **App menu → Take the tour** remains available.

Archiving or deleting the current portfolio opens another available portfolio.
If none remain, create one or use **Manage portfolios** to unarchive one.
Back up each portfolio separately. Names and archive status are local app
settings. Restoring a backup adds a separate entry you can rename.

## Locate the workspace {#location}

The persistent default is independent of the launch directory:

| Platform | Default |
| --- | --- |
| Linux | `$XDG_DATA_HOME/portfolio-breakdown/portfolio`, normally `~/.local/share/portfolio-breakdown/portfolio` |
| Windows | `%LOCALAPPDATA%\portfolio-breakdown\portfolio` |
| macOS | `~/Library/Application Support/portfolio-breakdown/portfolio` |

Open **App menu → Settings** to see the active folder and use
**App menu → Open portfolio folder** to open it in your file manager. A confirmed restore can
remember a different active folder for the same shortcut (see below).
For a custom launch directory, see [advanced launch options](install.md#commands).

The workspace contains `holdings.csv` (including saved purchase/cost records),
optional `portfolio.yaml` currency settings, `display-preferences.json` for
the first day of the week and your selected Overview and Allocation views,
`classifications.yaml`, strategic `allocation.yaml`, ETF snapshots under `etfs/`, private overrides, `.cache` and
per-document `.backups`. Keep the whole directory private. App-managed saves
validate data, check file revisions and back up previous files before atomic
replacement. Those backups do not protect against loss of the entire drive.

### History, futures and account records {#futures-and-account-records-development}

The app keeps the following records alongside your holdings when you use the corresponding features.

| Document | Contents |
| --- | --- |
| `monitoring.json` | Saved rules and revisions, recorded metric observations, alert episodes and read/acknowledgment state |
| `account-journal.json` | Optional securities records, reviewed history selections and dated capital allocations; accounts, exact contract definitions, position identities, dated transactions and corrections, cash/holding bindings, collateral reservations and entered margin requirements |
| `settlement-archive.json` | Durable exact-contract daily settlement observations, retained source revisions and accepted prices |
| `settlement-collection.json` | Last automatic collection attempts and dated source availability |
| `history-observations.json` | Dated prices, FX, manual total/boundary valuations, correction history, scope coverage reviews and optional market confirmation times |
| `account-observations.json` | Dated valuation marks and manual FX observations; these do not post cash |
| `generalized-study-settings.json` | Named hypothetical scenarios, cash reserves, policies and input assumptions |
| `leverage-settings.json` | Existing leverage settings, legacy liabilities and documented fund exposure factors |

An unchanged price or FX refresh records the latest confirming request in
`.cache/history-market-confirmations.json`. This small file applies only to
the exact saved observation file. It prevents a slower, older response from
revising a more recent close. The next edit incorporates those times into
the history. Clearing the cache loses checks made since the last edit.
Older versions can read the original observation rows but may discard the
extra confirmation times when saving. Keep the workspace together.

Daily settlements are archived separately from the journal and included in
workspace backups. Clearing `.cache` does not remove this archive; closing or
rolling a position retains its history. Archive writes retain observation versions
in the document rather than creating a full per-download backup copy. Other
public history downloads may remain in caches. Eligible daily futures settlements
are applied automatically from the archive using their recorded quantities and
clearing basis; duplicate dates and manual corrections are preserved. Other market
observations do not create transactions. Missing or failed downloads do not justify
reconstructing account balances from estimated prices. Keep the whole workspace,
including caches and study inputs, private.

Backups can contain an annual index of distribution policies derived
from ETF classification codes in [ESMA FIRDS](https://registers.esma.europa.eu/publication/legalNoticePage).
That index can include instruments outside the portfolio. Keep it with
the private recovery files. Check the register’s terms before sharing
any derived data.

When existing cash is adopted by an account, its original holding identity is
retained and linked to one native account balance. Account cash replaces that
holding's valuation contribution. Subsequent balance changes belong in
**Futures → Cash & financing**, not a second cash holding or an ordinary holdings
edit. Linking assets may save persistent position keys without changing their
quantities. Security collateral reservations reference owned share/unit quantities;
they do not create additional assets.

Transactions preserve original native-currency amounts. Corrections retain the
original entries and append replacement/reversal facts. A snapshot can start
accounting at a known cash balance and clearing basis without inventing older
transactions. Delayed cash remains a recorded claim until an explicit receipt or
payment. Changing reporting currency changes valuation, not saved native amounts.

Legacy `futures-sandbox.json` and its comparison/history/funding settings remain
separate simulation documents. They are not automatically converted into actual
positions. Adopting a legacy liability records its existing debt and marks the
old record as already included, preserving the original settings while preventing
duplicate debt. Use the app's reviewed saves to preserve these relationships;
copying individual account files between unrelated holdings workspaces can leave
invalid references. See [Futures and leverage](futures.md) for the workflows.

## Back up and restore {#backup}

Select the personal portfolio to save and open **App menu → Create backup**.
Wait for verification, then choose **Download backup** and save the
`.portfolio-backup.zip` file. Browser mode uses the browser download flow; the
Windows window uses its native Save dialog. Canceling the download leaves your
portfolio unchanged. Unsaved forms are not included.

The versioned archive preserves saved holdings and purchase-cost components/FX,
reporting currency, categories and targets, classifications, ETF holdings and
substitute baskets, overrides, portfolio caches and hidden document backups.
It also preserves the account journal,
valuation observations, collateral/account bindings, named study settings and
legacy sandbox documents. Restore validates account references against the saved
holdings; it does not promote simulated positions into real transactions.
Runtime locks and temporary files are excluded. The app briefly coordinates
persistent writes while capturing a consistent snapshot; network requests and
compression do not hold that barrier. Close external editors first: they cannot
participate in the app's locks, and a detected external change aborts the backup.
Third-party provider runtime caches are stored separately from portfolio data.

To restore:

1. Open **App menu → Restore backup** and select the archive.
2. Choose **Review backup**. The app checks format compatibility, paths, file
   sizes, checksums and portfolio data before showing the review.
3. Review the saved currency, position/category/classification/ETF counts and
   destination. You can edit **New workspace folder** to another new folder on
   the computer running the app; its parent must already exist.
4. Choose **Restore and switch**. The app creates and verifies that new workspace,
   then switches in the same window or browser tab. Your old workspace remains
   intact. Unsaved forms are discarded when switching.

**Cancel restore** or dismissing the review creates no destination and does not
change the active portfolio. Existing destinations are always refused. If files
restore successfully but switching fails, the new folder is preserved and
**Retry switch** retries activation. Cancel at that point leaves that verified
folder available for later use.

The same shortcut or launch path, including the same `--data-dir`, remembers the
confirmed selection after restart. **App menu → Settings** shows the actual active
folder. Selection is local application state; it is not embedded in the portable
archive. Different original launch paths retain independent selections. Previous
workspace leases remain reserved until this app stops, preventing another app
from opening a folder still referenced by an old tab or background task.

For recovery only: to open the original launch folder directly, stop that app,
then use the installed console companion. See [where to run commands and Linux
equivalents](install.md#commands). Replace the example paths with your folders:

```powershell
.\portfolio-app.exe --data-dir "C:\path\to\original" --stop
.\portfolio-app.exe --data-dir "C:\path\to\original" --ignore-workspace-selection
```

This recovery mode ignores the remembered selection without deleting it. It
supports backup and editing; restore-and-switch requires a normal launch.
A missing/invalid remembered workspace reports an error instead of silently
opening a different portfolio. **Restore backup** also remains available when
portfolio currency or holdings files cannot load in an otherwise available folder.
The temporary demo and tour cannot create or restore backups.

Backups are private and unencrypted. Store them on another protected device or
backup service to protect against drive loss. SHA-256 detects damage; it does
not prove who created an archive. Archives are limited to 200 MiB compressed,
1 GiB expanded and 10,000 files. Links, unsafe/non-portable filenames and absolute
ETF file references are refused. Unsupported archive versions require a compatible
app; they are never silently converted. CSV/Excel **Import → Holdings snapshot** remains a
separate workflow under Positions.

### Advanced folder-copy commands

Prefer **Create backup** and **Restore backup** for everyday use. The installed
[console companion](install.md#commands) can also copy complete folders with the app and external editors
stopped. Their arguments are directories, not `.portfolio-backup.zip` archives.
Use new destinations:

```powershell
.\portfolio-app.exe --data-dir "C:\path\to\workspace" --stop
.\portfolio-app.exe --data-dir "C:\path\to\workspace" --backup-to "C:\path\to\new-backup"
.\portfolio-app.exe --data-dir "C:\path\to\new-restored-workspace" --restore-from "C:\path\to\new-backup"
.\portfolio-app.exe --data-dir "C:\path\to\new-restored-workspace"
```

The backup source follows the remembered selection. Add
`--ignore-workspace-selection` to copy the original folder instead. Folder copies
preserve the source and refuse overwrite, symbolic links, external ETF references
and changed or invalid data. Open and verify a copied workspace before adopting it.

## Move an older workspace {#migration}

No repository-local data is migrated automatically. Stop the app, then copy an
old workspace into a new destination using the
[installed console companion](install.md#commands):

```powershell
.\portfolio-app.exe --data-dir "C:\path\to\new-workspace" --migrate-from "C:\path\to\old-workspace"
```

The source is retained. Check the copy before removing anything. See
[update instructions](install.md#update) for version rollback and uninstall.

## Privacy and network access {#privacy}

The update checker requests public release metadata from GitHub. Its request
contains no portfolio data. The app stores the check result, automatic-check
preference and the last read and cleared release versions in `updates.json`
in the per-user application state directory. On Windows, **Download update**
caches the verified public installer under `updates/` in that same directory,
outside portfolio backups. You can remove a cached installer after Setup and the
app have closed. See [Update or remove](install.md#update) for the controls.

The application server runs on loopback with Streamlit usage telemetry disabled.
Local storage is not encryption. Protect your workspace, backups and exported
reports using your operating system's access controls and backup policy.

Ordinary operation requests public quotes/history, FX, instrument search and
issuer ETF data. Search text and selected instrument identifiers go to providers;
position quantities and purchase costs are not sent as part of those lookups.
Import files and review drafts are processed locally. The explicit offline demo
avoids market requests; normal demo mode uses the network.

Futures data requests use public product, contract, date, FX and explicitly chosen
proxy identifiers. Account cash, contract quantities and manually entered taxes
are stored locally; no broker connection is required. Market downloads, account
transaction entry and hypothetical studies are separate operations. Futures
transaction CSV import is not supported; enter futures transactions manually.

Do not commit personal holdings, accounts, costs, targets, classifications,
imports, screenshots, reports, caches, backups or credentials. The entire `data/`
directory and personal `handoff.md` are private. Contributor checks are described in [Source development](development.md).
An automated scan cannot recognize all personal details.

### Transaction-history compatibility {#transaction-history-compatibility}

Opening a legacy workspace does not convert its purchase batches or rewrite the
journal. Securities history uses version 5 of the account journal. Saving **Keep
current** for a changed CSV transaction upgrades the journal to version 6 to
retain those source facts and the comparison receipt. Dated allocations require
at least version 2. Creating a named checking, savings or term-deposit account
requires at least journal version 7. It stores the account currency, type, category and
optional maturity alongside its dated cash entries. Combining futures investments into a strategy requires at least journal version 8. Splitting the strategy preserves its history and version. Collateral targets and funding rules live separately in `futures-policy.json`.
Single-investment futures strategies and option records require journal version 9. Each execution keeps its strategy and
individual fills together. The journal derives one net cash movement from those
fills and preserves the original event when a correction replaces it.
Saves retain a private backup. Versions 1–9 remain readable,
and existing native futures events preserve their meaning. Older
application versions may not read the current journal;
use a compatible application or restore the complete pre-upgrade backup into a
separate workspace. Do not replace only the journal while retaining newer history.

Until History is applied, the CSV supplies the position’s quantity and purchase
costs. Once applied, the journal supplies both. The CSV still identifies the
position and supplies its metadata. Editing a valid quantity or buy-in in that
CSV row leaves the journal balance unchanged. To correct the balance, use
**Transactions → Edit** on the original entry. For a later closing balance, choose **Edit position → Replace balance**. Back up the entire workspace. Draft evidence, original
records, observations, coverage reviews and closed positions are included. Before [converting older dated holdings](positions.md#balances), make a full backup.
A confirmation saves the holdings identities and journal together. An interrupted
save rolls back on the next access. If either file changed independently,
preserve the files and restore the complete backup separately.

See the [release and upgrade notes](releases.md) before updating or
downgrading an installation.

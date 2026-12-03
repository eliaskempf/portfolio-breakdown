# Candidate acceptance record

Copy this checklist into the candidate's external acceptance notes. Use synthetic
data. A checked checklist is specific to one build, not a blanket approval.

Follow [the release procedure](release-plan.md) for preparation, approval, build
and publication order. Acceptance always applies to exact candidate bytes.

- Candidate run URL/ID:
- Source commit:
- Version:
- Windows archive SHA256:
- Linux browser archive SHA256:
- Native Linux desktop run URL/ID and .deb SHA256:
- Experimental macOS workflow run and DMG SHA256 (or reason deferred):
- Tester/date and OS versions:

## Automated gates

Routine CI and documentation checks run on main pushes and pull requests;
dependency audits also run weekly. Installer builds, release publication and
Pages deployment remain manual-only and require explicit dispatch approval.

- [ ] Finish source/docs review locally, merge the approved source into `main`,
      reuse its completed CI/source-validation run via `source_run`, then manually
      run **Build candidate** once on that commit. No tag-triggered
      build is needed: publication creates `v<candidate-package-version>` at the
      tested commit.
- [ ] For a transient failure at the same source SHA, choose **Re-run failed jobs**;
      successful platform artifacts can be reused across attempts of that run.
      If source must change, run a new candidate and repeat affected acceptance.
- [ ] Publish with **Publish tested candidate** only after acceptance. This copies
      existing artifacts and does not rebuild installers. Do not also run ordinary
      CI/docs workflows just to duplicate gates already covered by the candidate.
- [ ] Keep routine CI/docs/audit checks enabled between releases; do not add
      automatic installer builds, release publication or Pages deployment.

- [ ] Install the locked tooling with `uv sync --locked --all-groups`, then run
      `uv run python tools/release.py preflight` and the synthetic source
      smoke (`uv run python tools/package_smoke.py`) before spending hosted build
      minutes. Use the locked dependencies and a clean final commit for candidates.
- [ ] Windows/Linux unit and AppTest suites pass.
- [ ] Required Chromium browser suites run with no skipped modules.
- [ ] Package content/privacy and source-install checks pass.
- [ ] Candidate archives contain no private workspace data, local installation
      provenance or personal build paths; archive owner metadata is neutral.
- [ ] Extracted binaries pass lifecycle and browser navigation checks on both OSes.
- [ ] Packaged history acceptance verifies the synthetic portfolio value, closed
      holding/corrected sale, account modes, downloaded archive digests, restore
      activation and reopening the restored workspace after restart.
- [ ] Windows Setup installs its exact portable payload into an isolated folder,
      passes installed browser/native smoke, and preserves every synthetic
      workspace file across same-version reinstall and uninstall. Retain
      `acceptance-windows-x64-installer`; this does not replace the clean Windows
      11 checks for normal shortcuts, optional runtime installation and native dialogs.
- [ ] The pinned previous Windows Setup upgrades to this candidate in the same
      isolated installation directory. Browser/native startup and history pass
      with obsolete libraries still present; the new runtime reports the new
      version. Reinstall/uninstall preserve the synthetic workspace and unrelated
      files, and uninstall removes both registered payloads. Retain
      `acceptance-windows-x64-installer-upgrade`.
- [ ] Linux binary tested on Ubuntu 22.04 and 24.04.

For paid runs, dispatch **Build candidate** and **Experimental desktop candidates**
once each on the same final source SHA with the same verified `source_run`; leave
diagnostics-only disabled for the installer build. Review the current workflow
job ceilings and fan-out before paid dispatch. Do not raise timeouts or add
automatic test retries to obtain a green candidate. Inspect first-failure
evidence and run a focused diagnostic before another paid candidate attempt.

- [ ] Source evidence has exact SHA/lock, required platform jobs and exhaustive
      collection/execution/JUnit coverage; no diagnostic subset was substituted.
- [ ] Each acceptance/compatibility receipt identifies the saved package's
      manifest digest and build run/attempt. `unaccepted-*` alone is insufficient.
- [ ] Failed acceptance was retried against saved bytes without rebuilding;
      a source change invalidated earlier source and artifact evidence.

The publisher requires Windows/Linux browser artifacts from one successful
Build candidate run and the native Linux artifact via `linux_native_candidate_run`.
The Linux build and both X11/Wayland compatibility jobs must pass for those bytes.
For the planned Mac download, supply `macos_candidate_run` and `experimental_macos`;
its build, acceptance and both compatibility jobs must also pass. All platforms must match source, lock, version
and frozen docs. Retried compatibility checks may accept unchanged earlier builds;
checks from before a replacement build do not accept the replacement. Failed Mac
gates require repair or an explicit deferral decision, never silent omission.

## Manual Windows gates (clean machine, no Python or uv)

This section and the Windows Setup section apply to manual Windows acceptance.
Linux and macOS require automated installer acceptance only. No manual Linux or
Mac verification is required or planned; report uncovered behavior as a limitation,
not a pending manual task.

- [ ] Extract, launch, create shortcut, relaunch after reboot. On Windows use
      Portfolio Breakdown.exe and verify no terminal flashes; the console
      portfolio-app.exe remains available for CLI diagnostics.
- [ ] Repeat launch opens existing app; occupied port and startup failure are understandable.
- [ ] Stop/restart leaves no server behind; closing only the browser is documented.
- [ ] Intro completes before the welcome dialog; reduced motion and automatic timeout
      on a failed component work, with no Skip button.
      Normal reruns/workspace switches do not replay it.
- [ ] Empty workspace offers Explore demo and Start my portfolio. Manual entry
      and holdings import remain in Positions; cancel writes nothing, existing
      portfolios skip welcome, and synthetic position edits/save/restart work.
- [ ] Guided setup starts with an empty category form; examples are help only.
      Enter adds a row and focuses/highlights the next empty name. Complete targets
      totaling 100% open Continue/Keep editing; editing preserves the draft and
      does not immediately reopen the same confirmation. Tab/Shift+Tab preserve the input sequence, contextual help is accessible,
      and All set? shows an aligned table.
- [ ] Guided setup saves optional categories and optional whole-portfolio targets;
      blank/partial targets stay unknown or retain their entered percentages.
      Skip setup and Finish later work. The first position can be assigned to a
      category; within-category targets stay separate. Existing allocations are
      retained and concurrent edits are rejected.
- [ ] EUR/USD/GBP selection survives guided setup, Skip setup, Finish later and
      restart. New buy-ins default to the reporting currency; existing originals stay intact.
- [ ] App menu → Preferences currency review supports cancellation, exclusions and explicit
      per-position FX-estimate confirmation. The menu closes before the review dialog.
      Estimates remain labelled and fixed across refreshes; reverting currency restores
      original-currency costs. Missing purchase FX affects gains, not current-value totals.
- [ ] Mixed-currency purchase batches, per-row dates/rates and supplied converted
      totals survive save/reopen. Balance replacements invalidate incompatible costs.
      Monetary planning inputs reset on currency change; navigation and targets remain.
- [ ] Precious-metal spot valuation gives equal values for equivalent troy-ounce,
      gram and kilogram weights; USD quotes convert to the selected reporting currency. Quote timestamps,
      missing prices/FX and cached fallback stay visible. Manual pricing remains
      available and existing manual holdings stay unchanged until explicitly switched.
      Unit changes clear draft amounts; editing preserves the stored unit.
- [ ] The workspace selector and single App menu work at desktop and narrow widths.
      Preferences, Workspace and Help can each be opened by keyboard. Invalid inputs retain the Workspace recovery actions.
- [ ] On changed screens, check actions with an empty selection, an eligible item and an open draft.
      Submit directly after typing the last required value. Cancel a consequential action,
      revisit its source and verify the saved object and available buttons.
- [ ] Demo targets for equity, money market, gold, crypto and savings, the equity 70/30 split, both
      equity ETF issuer breakdowns, real price history and rebalancing work with
      live public data. Retry/missing-data states are honest; quantities initialize
      once and survive refreshes. Explicit --offline-demo works without network.
      Open 1M, 1Y and All in Performance, a holding’s purchases and sale, and
      the savings statement with interest. Demo changes reset on restart.
- [ ] Choose a past portfolio date on either side of a trade. Compare holdings,
      cash and historical value to independently calculated balances. Check
      the gain and TWR interval, missing quote coverage and Back to Performance.
- [ ] Open a workspace with history and no saved Overview selection. Check that
      Allocation opens first and that a chart returns to its selected category
      after entering and closing fullscreen.
- [ ] In Exposure → Assets, enable Companies only and find a company held both
      directly and through a fund. Check that the source rows explain the total.
- [ ] Open Review inputs on a tax estimate for a specific fund and account.
      Confirm the year and account scope, then cancel and check the original selection.
- [ ] Demo, all main tabs/modes, dialogs, charts and lists work.
- [ ] Optional tour invitation, Not now and Help replay work. All tour steps,
      chart interaction, chapter navigation and light/dark spotlights work in
      the Windows native window and browser fallback. Finish, Skip tour
      and Escape restore the original workspace/view without changing holdings
      or targets; dismissal survives restart. Verify separately from the intro.

- [ ] Position entry shows compact quantities, linked average/total buy-in and
      adjacent category/target controls. Changing quantity retains the last edited
      cost as authoritative; zero holdings and unknown costs remain supported.
- [ ] Search has explicit selection actions, grouped verified listings and manual
      entry, without investment-specific suggestion chips. Keyboard selection works.
- [ ] Optional purchase rows calculate quantity and fee-inclusive cost; invalid
      rows cannot save. Switching modes and dismiss/resume retain session drafts;
      saving writes the holding and purchase records together once.
- [ ] Action and column help is available on hover and keyboard focus. Native
      Light/Dark/System themes work; normal launches hide developer menu options.
- [ ] Actual futures/accounts and hypothetical studies are clearly distinguished;
      opening an existing workspace never converts legacy simulations into actual
      positions or creates unreviewed transactions.
- [ ] CSV and Excel imports reviewed and saved; cancel writes nothing, workspace
      switching clears drafts, navigation retains uploads/mappings/edits, restart
      retains positions and live-price linking works.
- [ ] Extended ETF discovery works for synthetic newly added/imported positions;
      official-URL setup and refresh, normalized CSV fallback, failure retention,
      and unsupported-fund states work without changing positions or prices.
- [ ] Bond summaries and security details render; missing metadata remains unknown;
      overnight economic exposure stays separate from its substitute basket in
      allocations, saved snapshots and workspace backups/restoration.
- [ ] Spaces and non-ASCII paths work.
- [ ] Offline/stale/missing data states are understandable.
- [ ] Migration, backup and restoration preserve an invented complete workspace.
- [ ] App menu → Workspace creates a `.portfolio-backup.zip` with currency settings,
      purchase-cost/FX metadata, categories/targets, classifications, ETF holdings
      and baskets, overrides, caches and document backups. Verify downloaded bytes.
- [ ] In browser and Windows WebView2 modes, native upload/Save dialogs work and
      cancel cleanly. Invalid/unsafe/incompatible archives and existing destinations
      are refused before activation. Review cancellation creates no workspace.
- [ ] Restore to an edited new path containing spaces/non-ASCII characters; confirm
      review, switch in the same window/tab, visit all tabs, and restart through
      the same shortcut. The restored portfolio stays selected; the old folder
      remains intact. Repeated launch focuses the same instance; Stop/close works.
- [ ] Backup during ETF/quote refresh and a portfolio save produces a complete
      consistent snapshot. Old tabs and pending workers cannot save after a switch.
- [ ] Activation failure preserves both folders and offers retry. Missing remembered
      targets fail visibly; `--ignore-workspace-selection` opens the original after
      stopping the app. Native acceptance must use newly built candidate bytes.
- [ ] Upgrade from an earlier candidate preserves files and shortcuts are refreshed.
      For builds with assisted updates, exercise **Download update** and
      **Exit and update** from the running Windows installation. Check that
      Setup opens and the updated shortcut reopens the saved synthetic workspace.
      An automated run through the same installed-app workflow covers this check.
- [ ] Uninstall removes application files/shortcuts only, leaving portfolio data.
- [ ] Final icon approved and checked as favicon, shortcut and executable icon.
- [ ] GPL corresponding source and third-party notices included.
- [ ] Checksums verified; exact candidate approved for publication.

## History, accounts and upgrade acceptance

Use invented data for these workflows on the accepted candidate. Retain detailed
results outside the repository; this checklist records no completed acceptance.
Required Windows manual and platform automated gates still apply as specified
above. Do not infer coverage merely from an older holdings-only smoke test.

- [ ] Review the release notes against the candidate's source/version. Check the
      release description links to those notes and the bundled help matches.
- [ ] Open a synthetic earlier-release workspace without activating history.
      Holdings, costs, currency, categories, targets and ETF references retain
      their meaning; opening does not rewrite purchase batches as transactions.
- [ ] Import supported CSV and PDF transactions and enter a manual transaction.
      Save evidence only, reopen it, review every affected holding, and apply once.
      Pending/repeated review actions cannot accept an unseen holding. Balances
      match the final reviewed ledger without adding it to the old snapshot.
- [ ] Reimport identical evidence, retain similar legitimate fills, and review a
      changed source row. Edit/remove an applied transaction and verify a later
      reimport preserves the decision. Cross-asset corrections publish together;
      cancellation and stale revisions leave existing evidence and balances intact.
- [ ] Check partial disposal and complete liquidation: remaining cost, realized
      gain and income retain their separate meanings. Closed positions retain
      categories, targets and history and can be revealed with Show sold positions.
- [ ] Check monetary gain, daily TWR and annualized XIRR on known synthetic cases,
      including fees, a supported zero inception, liquidation and internal transfers.
      Missing inputs block only dependent metrics. Multiple/uncertain XIRR roots
      and unsupported schedules remain explicit; no arbitrary rate is shown.
- [ ] Allocation percentage gain uses full-history TWR. Overview's chosen view
      persists per portfolio after refresh/restart. Changes of scope and period
      retain correct denominators and do not silently shorten available history.
- [ ] Check historical prices/FX on a scheduled exchange closure and a missing
      scheduled close. Sources, as-of dates and alternative-listing/proxy use stay
      discoverable; missing scheduled data does not become an invented quote.
- [ ] Create an actual futures account, record funding, fees, settlement and close,
      and review a correction. Equity, allocated principal, margin and signed
      notional remain distinct. Account-linked cash and settled P&L count once.
      EUR/USD/GBP conversions and missing FX remain honest. Hypothetical studies
      do not change actual balances or transactions.
- [ ] Create and restore a full archive containing current version-5 journal
      history, retained import/correction evidence, closed positions, observations,
      account bindings, settlement archive, monitoring and legacy settings. Compare
      saved files and supported balances, then reopen affected views after restart.
- [ ] Exercise interrupted publication recovery and stale-write refusal with
      synthetic fault tests. Review/restore refuses damaged archives and existing
      destinations; the original workspace remains intact.
- [ ] Retain a complete pre-upgrade backup. Restore it into a new folder for the
      matching older app; do not treat a newer journal or mixed old/new documents
      as a supported downgrade. Verify remembered workspace selection explicitly.

No manual acceptance has been performed or release approved merely by adding
this checklist. Windows manual acceptance and each platform's required automated
checks remain separate from publication approval.

## Integrated window / Setup candidate

- [ ] Record Setup EXE SHA256 as well as portable archive hashes.
- [ ] Windows 11: install as a standard user, accept or skip the optional WebView2
      prerequisite, launch from Start Menu and optional desktop shortcut.
- [ ] No terminal flash; intro stays visible until the initial app/charts render.
- [ ] F11 works with focus in the app and its controls; borderless edges fit the
      monitor exactly, Exit works, returning to windowed mode restores maximize.
- [ ] Native file upload and download/save dialogs work with synthetic CSV/Excel.
- [ ] External links open the system browser; bundled help opens the matching
      offline guide. No external navigation replaces the app window.
- [ ] Repeated launch focuses one existing instance; close/Stop ends its server;
      relaunch succeeds and the browser fallback works independently.
- [ ] Run from outside the checkout with Python/uv absent from PATH. Record whether
      Python/uv are installed on the host; that is not a clean-machine test.
- [ ] Upgrade/reinstall preserves an invented workspace and leaves one usable
      shortcut; uninstall removes app/shortcuts but preserves that workspace.
- [ ] All allocation charts use the icon palette, largest allocations first;
      navigation retains consistent category colors within the current portfolio.
- [ ] Candidate docs identify the same source SHA as both binary manifests.
      Docs build, internal links, search, mobile layout and task walkthrough pass.
- [ ] Pages publication and official release publication remain separately approved.

## Native Linux and experimental macOS installers

Native Linux and macOS acceptance is automated. Required hosted checks must pass
for the exact installer bytes. Unverified personal-machine installation behavior
is a disclosed limitation, not a requirement for later manual testing.

- [ ] Build from the final integrated source and record its commit, lock hash,
      installer SHA256 and native reports. Earlier experimental artifacts are
      not substitutes for the current release's builds.
- [ ] Include the planned experimental macOS DMG via the explicit publication
      inputs after its automated gates pass. Disclose Apple Silicon/macOS 15+,
      no Developer ID signing/notarization and unverified personal-Mac install
      approval. This known manual gap does not block experimental inclusion.
      Official publication still requires approval; no automatic triggers added.
- [ ] Record native Linux manifest, installer checksum and successful build/X11/Wayland jobs.
- [ ] Hosted Ubuntu 22.04/24.04 checks verify installed X11/Wayland rendering, file dialogs,
      exact download bytes, focus/restore, repeated launch and complete shutdown.
      The Ubuntu 22.04 job installs the checksum-pinned previous stable package,
      reads the synthetic history workspace with both versions and checks its
      full file inventory after upgrade, same-version reinstall and removal.
- [ ] Hosted Apple Silicon macOS checks verify the exact final DMG's native workflows and
      document ad-hoc signing, Gatekeeper rejection and any unverified interactive
      approval/download-quarantine behavior. No paid signing/notarization is
      included; do not describe the app as notarized or routinely trusted.
- [ ] Complete approved hosted checks for the frozen source SHA. Local unit/browser
      results do not replace native acceptance of the new packaged artifacts.

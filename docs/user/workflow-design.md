# Designing portfolio workflows

Use this guide when adding a screen, moving an action, or presenting a familiar figure in a new place. Design for the investor who understands their holdings and has never seen this menu, then try the same task as someone doing it for the twentieth time. The [interface design contract](development.md#interface-design) defines the app's chart, dialog, rendering and financial presentation details.

## Finding and finishing a task

| Decision | Product convention | Walkthrough check |
| --- | --- | --- |
| Where an action belongs | Start with the object the investor is looking at. Offer a contextual shortcut to its existing editor. Retain scope and selection across the handoff. | Open a holding from Overview. Can you tell which holding and account will be edited? Where does closing take you? |
| Naming a destination | Use the investor's task or object. Use the same term in navigation, empty states, confirmations, tour and guide. Use **category** for the user's allocation grouping. | Can someone predict the destination for editing a category target from the labels alone? |
| Selecting a view | Exactly one active choice for mutually exclusive views, including after a repeat click. Keep the choice next to the content it governs. Give a genuine optional filter an explicit clear state. | Select an import mode twice. The visible selection, uploader and save action must still agree. |
| Finding secondary controls | Put routine actions alongside results. Put settings beside the figures they change and methodology in contextual help. Make a prerequisite actionable where it blocks a task. | On an empty workspace, follow the available action to its usable form. Check the same screen after the prerequisite exists. |
| Entering, correcting and leaving | Identify the affected holding, account or statement in human terms. Preserve correct fields after validation fails. Offer a way back from a pending destructive action. Make any draft loss apparent before it occurs. | Correct a single row, back out of review, then resume. Can you identify what persisted and what still needs applying? |
| Repeated use | Preserve applicable scope, filters and period when returning to a view. Revalidate choices when the portfolio changes. Keep inactive views inexpensive. | Return to a filtered list after a detail view. Switch workspace and check that a record from the old workspace cannot become a write target. |

## Menus and button placement

Use `portfolio_app.interface.shared.command_menu.command_menu` for every list of commands, including actions inside a dialog. **App menu**, the portfolio selector and the futures **Edit** and **Trade** menus are examples. Give the trigger a stable identifier key. Render flat, full-width rows with `st.button(..., width="stretch")` or links inside the shared component. Use a divider only between distinct groups. Keep icons on the trigger when useful. Avoid separate borders, centered labels, button tiles and one-off menu styles.

Prefer a focused editor for a separate task. Reserve plain popovers for contextual help or a form that meets the [exception criteria](#dropdowns-and-expandable-sections). Keep editors outside the command list so selecting a command dismisses the menu and opens the destination in its own space. Keep a single direct action as a button.

Test the actual menu inside its parent view. Verify full-row hover, first-item focus, arrow navigation, Escape returning focus without dismissing the parent dialog, and the narrow-screen bottom sheet with **Close**. Verify that choosing a command opens the intended destination once and preserves the return path.

Highlight the full command row on hover and show a distinct focus outline for keyboard navigation. Keep menu labels left-aligned and place the check mark for the current choice on the right. Use green for success, yellow for cautions and red for critical warnings such as permanent deletion. State the consequence in words as well.

The header exposes the active portfolio, live price refresh where available, notifications and one **App menu**. Use a flat list of global commands. Settings, About & updates, backup, restore and shutdown confirmation open separate dialogs. Printing, opening the active folder, help and tour entry act directly. Group related commands with separators. On a narrow screen, present the same list as a bottom sheet with a Close action. Opening moves focus to the first command. Up and Down move between commands and Escape returns to the trigger. An error can open the relevant destination directly. Keep actions on individual holdings, filters, rules and targets with the objects they affect.

| Scope or state | Placement and availability |
| --- | --- |
| Page, table or chart | Put a create action beside the collection it adds to. Put a refresh, filter or reset beside the results it changes. A selected-row action belongs with the selection. Name the object when several are present. |
| Form or review | Put completion after the inputs and any review evidence. Use one primary action for the current step. Group it with Cancel or Back in one wrapping row, with the ordinary completion first in reading and keyboard order. Keep alternative destinations separate from Save. |
| Consequential confirmation | Identify the operation, affected object and effect. Put the safe exit first when confirming a deletion, loss of unsaved work or shutdown. Give the committing button a specific verb. Opening a menu or navigating to a detail must be safe. |
| Availability | Omit actions outside the current task or workspace. Keep a normal next step visible when the user can meet a prerequisite here. Show the missing requirement beside the relevant input. For typed forms, allow a submit to validate the last edit. Disable a review or commit when its prerequisite is visible and its status updates reliably. Explain an unavailable cross-workspace operation at its usual destination. |
| Read-only detail | Provide a predictable close or return path. Place edit and follow-up actions with the detail they act on. Verify Escape and return focus when an overlay closes. |

Positions opens on its holdings list. Keep **Add position** and **Import** beside it. Put portfolio maintenance under **More actions** and give each task a named return to the list. Returning must preserve its filter, order and row. Select a journal row by click or keyboard to see its facts before offering correction or reversal.

For every changed surface, check the first action a user encounters, the action beside the relevant object, and the final action after completing the inputs. Try an empty, selected and invalid state. At a narrow width, the same actions must remain reachable in the same meaningful order. These conventions draw on the [GOV.UK button guidance](https://design-system.service.gov.uk/components/button/) and the [WAI-ARIA modal dialog pattern](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/).

## Form layout

Choose a width for the task and keep it through selection, editing and review.
Anchor the title, close button and shared navigation at the top. A short form
ends just below its actions. As content changes, let the bottom edge move.
The shared dialog style leaves 24 px above and below the window. Only the body
scrolls once it needs more height. Avoid per-step width limits, vertically
recentering a short step or reserving empty space for the longest step.

In **Add position**, keep **Position type** first while choosing an asset.
Start listed investments and physical assets with the purchase fields, even in
guided setup. Offer **Enter without purchase history** as a secondary action.
Keep purchased quantities and prices separate from a total held and its average
cost. Preserve each draft when switching. Follow the selection with amounts
and dates, account and allocation, then the primary action and a way back.
Show the initial trade fields even before a contract is selected. Disable only
choices that need a product, such as a list of maturities. Preserve typed
amounts when the user chooses the product or maturity.

Use one search for saved and new investments. A purchase into an existing
holding shows the destination before trade inputs. When several holdings
match, require a choice unless the draft already identifies one uniquely.
Keep its saved account, category and target visible in their usual row.
Make these values read-only while the trade goes to that holding. Choosing
**New account / holding** makes that row editable.

Use the same selected listing summary for investments and option underlyings.
Keep the ticker, name, exchange, currency and ISIN together when available.
Give the user a direct way to change the listing without losing trade amounts.

Append **(optional)** to inputs the user can leave blank or unassigned,
including names that fall back to a generated value. A required amount
prefilled with zero still needs a value. When a manual price is entered,
its unit, currency and date become required together.

Use one reading order across the width of the form. Share a row for fields
read together, such as a contract and its premium or a name and its identifiers.
Align inputs when labels wrap. On a phone, let those fields stack in order.
A search result takes the place of the search input. Preserve amounts and
dates when changing the selection. Keep the primary action unavailable while
the selection is unresolved.

Check a short and a long case at laptop and phone sizes. Switch types, select
a search result, review and return. Verify that shared controls stay in place,
the draft survives, the last action is reachable and the page behind the
dialog stays still.

## Dropdowns and expandable sections

Choose the control by what happens when the investor opens it.

- **Choose a value.** A dropdown selector works well for a broker, category
  or expiry. Show the label and current selection when closed. Offer search
  for long lists. Use a segmented control when comparing a few choices at a
  glance helps, such as **Per leg** and **Net premium**.
- **Choose a command.** Use a flat [command menu](#menus-and-button-placement)
  such as **App menu**. Opening it shows the available commands. Choosing a
  named command such as **Settings** can then take the investor to its editor.
- **Enter details.** Keep routine fields such as fees visible even when they
  default to zero. Show dependent fields when they apply. For example, choosing
  **New broker account** reveals the account fields in the current form.
  For a separate task, give the action an explicit name such as **Edit contracts**.

A selector or command menu needs no exception. Avoid dropdowns that unfold
into an entire form section, contain another menu of settings, or open a
separate view as soon as someone tries to see the choices. Apply this rule
to expanders and popovers with the same behavior. Replace these patterns
when working on the affected area. For any you retain or add, explain in
the change review why a simpler interaction would make the task materially
harder or more error-prone. Saving space alone is insufficient.

Advanced settings can stay out of the routine path. For example, show the
applied exchange rate with **Set custom rate** beside it. Show the input
only after that action. Then show **Manual** and **Use automatic rate** so
the investor can see and undo the override.

Verify the current selection, keyboard navigation and narrow-screen layout.
Closing a list with Escape should preserve the draft and its parent dialog.

## Financial meaning on screen

- **Position**, **transaction** and **exposure** answer different questions. A saved holding is the editable position. A transaction records a dated event. Exposure may include several positions and ETF constituents. A constituent drilldown should identify its source and lead to the appropriate level of detail.
- Put the basis beside results wherever confusion would change a decision. A selected category's weight within a subset, its weight in the portfolio, funded capital and signed market exposure may all have different denominators. Use distinct labels when these results appear together. Preserve the taxonomy hierarchy.
- Show the reporting period and currency where they apply. Identify an all-history annualized return when a neighboring chart covers a selected period. Avoid presenting a current holding's cost-based gain as a personal historical return. Use the same precision and units when the same metric recurs in its chart, table and detail view.
- Separate zero, missing, estimated, stale and partial. An ETF residual retains its unassigned share. A missing observation should identify the affected result and, where possible, lead to the relevant position, date or source. Keep the status local and concise. Use **Unavailable** for a headline return with insufficient evidence and **N/A · Cash balance** when the measure does not apply. Attach the reason to that metric. When a dated observation can be corrected, put the action beside the metric and preserve the holding, scope and period. Keep explanatory prose in on-demand help.
- Use verbs that predict the effect. **Preview** computes a result. **Save** persists the named inputs or evidence. **Apply history** changes the authoritative balance after review. **Calculate plan** produces proposed trades. Identify the subject of a consequential action at confirmation. Keep ordinary repeat saves short. Changed source records need individual decisions. Remember an explicitly declined set of facts, and ask again when the source changes. Edit a given target weight through the same parent-relative editor from every entry point.

## Interaction and accessibility

Use visible text or an accessible name for icon actions. A keyboard user must be able to identify the active view, open a detail, reach its help, recover from an error and close it with focus in a sensible place. Provide an equivalent route to essential chart and hover information. Check focus visibility, zoom, smaller desktop windows, and color-independent status cues. Keep a named object, its status and its next action together as the layout narrows.

Show response to an interaction promptly. Replace the old view before drawing incompatible actions for the next one. Keep a form usable during ordinary background refreshes. Test first visits and returns in the running app with realistic synthetic histories.

## Reviewing a change

1. Write one task in the investor's words and specify its starting workspace and expected outcome. Attempt it through normal navigation before consulting the guide.
2. Look for the same concept elsewhere. Check names, units, defaults, action placement, draft handling and the destination after save, cancel or back.
3. Can someone complete the routine task without opening advanced settings and still see any active overrides? Check that selectors show values and command menus list actions. Apply the [exception criteria](#dropdowns-and-expandable-sections) to controls that unfold into whole sections or open an unexpected view.
4. Walk a populated case and the relevant exceptional case. Verify durable state as well as what the user sees. Exercise keyboard-only input on changed controls.
5. Verify affected tabs in the restarted preview, including a return visit. Update the guide, contextual help and tour wherever the path changed. Extend this specification when a new reusable interaction convention is introduced.

These checks adapt general principles of recognition, consistency, user control and error recovery, together with accessible interaction criteria. [Nielsen Norman Group usability heuristics](https://www.nngroup.com/articles/ten-usability-heuristics/) · [WCAG 2.2](https://www.w3.org/TR/WCAG22/)

Two comparable products illustrate specific decisions. Portfolio Performance makes a statement's effective date, currency and portfolio filter available in its toolbar. Finanzfluss Copilot offers an identifiable import entry and guides the user to a method. For this app the corresponding tests are whether investors can identify the basis for a displayed value and discover the import method that accepts their evidence. [Portfolio Performance statement of assets](https://help.portfolio-performance.info/en/reference/view/reports/statement/) · [Finanzfluss Copilot import flow](https://www.finanzfluss.de/copilot/hilfe/import-flow/)

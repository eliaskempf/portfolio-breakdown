"""One CSV inclusion decision per transaction or linked source group."""

from collections import defaultdict
from html import escape
from decimal import Decimal

import streamlit as st

from portfolio_app.ingestion.csv_transaction_imports import event_for
from portfolio_app.ingestion.transaction_matching import holding_label
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.list_ui import CSS as LIST_CSS
from portfolio_app.interface.views.ingestion.transaction_review_ui import _entry, _source_detail


CSS = (
    LIST_CSS
    + """
.scroll{max-height:28rem} th,td{padding:6px 9px} td.note{white-space:normal;min-width:12rem}
input[type=checkbox]{width:18px;height:18px;margin:0;accent-color:var(--st-primary-color)}
label{display:inline-flex;align-items:center;gap:6px;min-height:32px}
.bulk{display:flex;align-items:center;flex-wrap:wrap;gap:12px}
td button{min-height:28px} .actions{white-space:normal}
"""
)
JS = """
export default function({parentElement, data, setTriggerValue}) {
  const root = parentElement.querySelector('section');
  if (root.innerHTML && root.dataset.version === data.version) return;
  const focused = root.getRootNode().activeElement?.id;
  const top = root.querySelector('.scroll')?.scrollTop || 0;
  root.dataset.version = data.version;
  root.innerHTML = data.html;
  root.querySelectorAll('[data-mixed]').forEach(box => box.indeterminate = true);
  root.querySelector('.scroll').scrollTop = top;
  if (focused) root.querySelector('#' + CSS.escape(focused))?.focus({preventScroll:true});
  const skipped = new Set(data.skipped), duplicates = new Set(data.duplicates);
  const submit = (source = null) => setTriggerValue('action', {
    revision:data.revision, skipped:[...skipped], duplicates:[...duplicates], source
  });
  root.onchange = event => {
    const box = event.target;
    for (const i of data[box.dataset.kind][Number(box.value)]) {
      if (duplicates.has(i)) continue;
      if (box.checked) {
        skipped.delete(i);
      } else {
        skipped.add(i);
      }
    }
    submit();
  };
  root.onclick = event => {
    const button = event.target.closest('button');
    if (!button) return;
    const i = Number(button.value);
    if (button.dataset.kind === 'source') {
      submit(i);
    } else {
      for (const member of data.group[i]) {
        if (button.dataset.kind === 'duplicate') {
          skipped.delete(member);
          duplicates.add(member);
        } else {
          duplicates.delete(member);
          skipped.add(member);
        }
      }
      submit();
    }
  };
}
"""


_MISSING = {
    "Fee amount unknown": "Fee missing. The final gain may change.",
    "Consideration unknown": "Trade amount missing. The gain cannot be calculated in full.",
    "Monetary valuation unknown": "Value missing. The gain cannot be calculated in full.",
    "Acquisition cost unknown": "Acquisition cost missing. The gain cannot be calculated in full.",
    "Acquisition cost unknown for remaining units": "Acquisition cost is missing for some units.",
}


def _note(row):
    facts = row.facts
    messages = [tr(_MISSING[reason]) for reason in row.incomplete]
    if facts.get("flow_classification") == "unresolved":
        messages.append(tr("Reason for movement unknown"))
    if facts["event_type"] == "checkpoint":
        messages.append(tr("Replaces the balance and remaining cost on this date."))
        if not facts["timestamp_utc"]:
            messages.append(tr("The CSV gives a balance date only."))
    return " ".join(messages)


def _checkbox(kind, index, label, included, mixed=False, *, disabled=False):
    return (
        f'<input type="checkbox" id="{kind}-{index}" data-kind="{kind}" value="{index}" '
        f'aria-label="{escape(label)}" '
        + ("disabled " if disabled else "")
        + ("checked " if included else "")
        + ('data-mixed="true" ' if mixed else "")
        + ">"
    )


def transaction_checklist(draft, eligible, key):
    from portfolio_app.ingestion.transaction_csv import digest

    rows = {}
    for row in draft["rows"]:
        identity = row.identity
        if identity in eligible:
            rows[identity] = row
    if not rows:
        return
    groups = defaultdict(list)
    for identity, row in rows.items():
        group = row.facts["group_id"]
        groups[(row.key[0], group) if group else (identity,)].append(identity)
    groups = list(groups.values())
    skipped = draft.setdefault("skipped_transactions", set())
    duplicates = draft.setdefault("excluded_duplicates", set())
    similar = draft.get("similar_rows", {})
    holdings = defaultdict(set)
    requirements = draft.get("receipt_holdings", {})
    labels = {c["position_id"]: holding_label(c) for c in draft["holding_labels"]}
    items = list(rows)
    indices = {identity: i for i, identity in enumerate(items)}
    duplicate_groups = []
    table_rows = []
    header = ["Include", "Date", "Asset", "Type", "Quantity", "Value", "Fee"]
    has_notes = False
    for group_index, group in enumerate(groups):
        positions = {p for identity in group for p in requirements.get(identity, ())}
        for position in positions & labels.keys():
            holdings[position].update(group)
        # If eligibility changes across a reload, a linked group must still have one decision.
        remembered = duplicates.issuperset(group)
        if not remembered and (skipped.intersection(group) or duplicates.intersection(group)):
            skipped.update(group)
            duplicates.difference_update(group)
        included = set(group) - skipped - duplicates
        name = " / ".join(
            f"{rows[i].date} · {rows[i].facts['asset_id']} · {rows[i].facts['event_type']}" for i in group
        )
        can_mark = remembered or all(i in similar for i in group)
        if can_mark:
            duplicate_groups.append(group)
        checkbox = _checkbox(
            "group", group_index, name, len(included) == len(group), 0 < len(included) < len(group),
            disabled=remembered,
        )
        for order, identity in enumerate(group):
            row = rows[identity]
            entry = _entry(row, event_for(row, draft["mapping"]))
            cells = "".join(f"<td>{escape(entry[field])}</td>" for field in header[1:])
            note = _note(row)
            if identity in similar:
                note = " ".join(filter(None, (similar[identity], note)))
            has_notes |= bool(note)
            actions = []
            index = indices[identity]
            if order == 0 and not included and can_mark:
                kind, label = (
                    ("restore", tr("Undo duplicate decision"))
                    if identity in duplicates
                    else ("duplicate", tr("Remember as duplicate"))
                )
                actions.append(
                    f'<button id="dup-{index}" type="button" data-kind="{kind}" value="{group_index}">{escape(label)}</button>'
                )
            source = (
                format_message("CSV row {number}", number=row.row_number) if row.row_number else tr("CSV row")
            )
            actions.append(
                f'<button id="source-{index}" type="button" data-kind="source" value="{index}">{escape(source)}</button>'
            )
            selection = f'<td rowspan="{len(group)}">{checkbox}</td>' if order == 0 else ""
            table_rows.append((selection + cells, escape(note), " ".join(actions)))
    columns = header + (["Review note"] if has_notes else []) + ["Source"]
    head = "".join(f'<th scope="col">{escape(tr(h))}</th>' for h in columns)
    body = "".join(
        "<tr>"
        + cells
        + (f'<td class="note">{note}</td>' if has_notes else "")
        + f'<td class="actions">{actions}</td></tr>'
        for cells, note, actions in table_rows
    )
    bulk = []
    positions = sorted(holdings)
    if len(positions) > 1:
        for index, position in enumerate(positions):
            group = holdings[position] - duplicates
            selected = group - skipped
            label = labels[position]
            control = _checkbox(
                "holding",
                index,
                format_message("Include {name}", name=label),
                bool(group) and selected == group,
                0 < len(selected) < len(group),
                disabled=not group,
            )
            bulk.append(f"<label>{control}{escape(label)}</label>")
    toolbar = (
        ('<div class="bulk">' + escape(tr("Include by holding")) + " " + "".join(bulk) + "</div>")
        if bulk
        else ""
    )
    html = (
        toolbar
        + '<div class="scroll"><table aria-label="'
        + escape(tr("Transactions to import"))
        + '"><thead><tr>'
        + head
        + "</tr></thead><tbody>"
        + body
        + "</tbody></table></div>"
    )

    def change():
        action = st.session_state[key].get("action") or {}
        if action.get("revision") != revision:
            return

        def identities(field):
            return {items[i] for i in action.get(field, ()) if type(i) is int and 0 <= i < len(items)}

        requested = identities("duplicates")
        marked = {i for group in duplicate_groups if requested.issuperset(group) for i in group}
        unchecked = (identities("skipped") | requested) - marked
        draft["excluded_duplicates"] = marked
        draft["skipped_transactions"] = unchecked
        source = action.get("source")
        if type(source) is int and 0 <= source < len(items):
            identity = items[source]
            draft["source_detail"] = None if draft.get("source_detail") == identity else identity

    component = st.components.v2.component(
        "csv_transaction_checklist", html="<section></section>", css=CSS, js=JS
    )
    st.markdown("**" + tr("Transactions to import") + "**")
    revision = digest([draft["review_revision"], items, positions, groups])
    component(
        key=key,
        data={
            "html": html,
            "version": digest([revision, html]),
            "revision": revision,
            "group": [[indices[i] for i in group] for group in groups],
            "holding": [[indices[i] for i in holdings[position]] for position in positions],
            "skipped": [indices[i] for i in skipped if i in indices],
            "duplicates": [indices[i] for i in duplicates if i in indices],
        },
        on_action_change=change,
    )
    if identity := draft.get("source_detail"):
        if identity in rows:
            _source_detail(rows[identity])


def selected_notes(rows):
    from portfolio_app.interface.shared.money import format_money

    notes = defaultdict(set)
    rewards = defaultdict(Decimal)
    for row in rows:
        f = row.facts
        for reason in row.incomplete:
            notes[f['asset_id'], tr(_MISSING[reason])].add(row.date)
        if f.get('flow_classification') == 'unresolved':
            notes[f['asset_id'], tr('Units are counted. The CSV does not say why they moved, so returns spanning the movement may be unavailable.')].add(row.date)
        if f['event_type'] == 'reward' and f.get('valuation_quality') == 'estimated' and f.get('valuation_amount'):
            rewards[f['asset_id'], f['valuation_currency']] += Decimal(f['valuation_amount'])
    for (asset, message), dates in notes.items():
        first, last = min(dates), max(dates)
        period = first if first == last else f'{first} – {last}'
        st.caption(f'{asset} · {period} · {message}')
    for (asset, currency), total in rewards.items():
        if abs(total) >= Decimal('.01'):
            st.caption(format_message('{asset} rewards · Estimated value {value}',
                                      asset=asset, value=format_money(total, currency)))


def similar_rows(preview, rows, eligible, order):
    """Describe the candidate's counterpart even after the user omits it."""
    from portfolio_app.ledger.history_order import original_order_ids
    from portfolio_app.interface.views.history.history_review_ui import _groups

    numbers = {row.identity: row.row_number or n for n, row in enumerate(rows, 1)}
    groups = _groups(preview.matches)
    matched_ids = {i for _, members in groups for i in members}
    saved = {}
    for book in preview.journal.securities:
        active_matches = matched_ids.intersection(book.active_ids)
        for event in book.records:
            if event.id in active_matches and original_order_ids({event.id}, order).isdisjoint(eligible):
                saved[event.id] = event
    notes = defaultdict(list)
    for _, members in groups:
        originals = original_order_ids(members, order)
        candidates = originals & eligible
        lines = sorted(numbers[i] for i in candidates)
        messages = []
        if len(lines) > 1:
            messages.append(
                format_message(
                    "Possible duplicate. Compare CSV rows {rows}.", rows=", ".join(map(str, lines))
                )
            )
        for identity in sorted(members & saved.keys()):
            event = saved[identity]
            messages.append(
                format_message(
                    "Matches the date and trade details of a saved transaction on {date} ({units} units).",
                    date=event.date,
                    units=str(event.quantity),
                )
            )
        for identity in candidates:
            notes[identity].extend(messages)
    return {i: " ".join(dict.fromkeys(messages)) for i, messages in notes.items()}

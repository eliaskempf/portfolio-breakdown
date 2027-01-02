"""Direct transaction editing and bulk selection, with no reruns for selection."""
from portfolio_app.interface.shared.language import format_message, tr
import streamlit as st

from portfolio_app.interface.shared.list_ui import CSS as LIST_CSS

HTML = '''<section><div class="scroll"><table>
<thead></thead><tbody></tbody></table></div>
<button class="remove" disabled></button></section>'''
CSS = LIST_CSS + '''
/* Keep headers and selection controls close on long lists, but use the extra
   height on tall screens after allowing for the position summary and actions. */
.scroll{max-height:max(440px, calc(100dvh - 40rem));overflow:auto}
input[type=checkbox]{
  appearance:none;display:inline-grid;place-items:center;vertical-align:middle;
  width:16px;height:16px;padding:0;margin:0;cursor:pointer;border-radius:4px;
  background:var(--st-secondary-background-color);border:1.5px solid color-mix(in srgb,currentColor 48%,transparent);
}
input[type=checkbox]:is(:checked,:indeterminate){background:var(--st-primary-color);border-color:var(--st-primary-color)}
input[type=checkbox]:checked::after{
  content:"";width:5px;height:9px;border:solid white;border-width:0 2px 2px 0;transform:translateY(-1px) rotate(45deg);
}
input[type=checkbox]:indeterminate::after{content:"";width:8px;height:2px;background:white}
input[type=checkbox]:disabled{opacity:.45;cursor:default}
@media(forced-colors:active){
  input[type=checkbox]{appearance:auto}
  input[type=checkbox]::after{display:none}
}
tr[data-transaction-id]:hover{background:color-mix(in srgb,currentColor 5%,transparent)}
tr[data-transaction-id]:focus{outline:2px solid var(--st-primary-color);outline-offset:-2px}
tr[data-transaction-id] td.multiline{white-space:pre-line;line-height:1.55}
.remove{margin-top:12px;padding:7px 12px;border-radius:5px;border:1px solid color-mix(in srgb,currentColor 20%,transparent);background:transparent;cursor:pointer}
.remove:disabled{opacity:.45;cursor:default}td:last-child{width:60px}
'''
JS = r'''
export default function({parentElement, data, setTriggerValue}) {
  const root=parentElement, table=root.querySelector('table'), head=table.querySelector('thead'), body=table.querySelector('tbody');
  const state=root.transactionState?.revision===data.revision ? root.transactionState :
    {revision:data.revision, selected:new Set(), descending:true};
  root.transactionState=state;
  table.setAttribute('aria-label',data.labels.table);
  const removable=data.rows.filter(r=>r.removable);
  const remove=root.querySelector('.remove');
  remove.hidden=!data.bulk;
  const send=(action,ids)=>setTriggerValue('action',{action,ids,revision:data.revision});
  const open=row=>{if(row.editable)send('edit',[row.id]);};
  const update=()=>{
    if(!data.bulk)return;
    remove.textContent=data.labels.remove.replace('{count}',String(state.selected.size));
    remove.disabled=!state.selected.size;
    const all=head.querySelector('input');
    all.checked=!!removable.length && state.selected.size===removable.length;
    all.indeterminate=state.selected.size>0 && !all.checked;
    body.querySelectorAll('input').forEach(input=>input.checked=state.selected.has(input.value));
  };
  const render=()=>{
    head.replaceChildren();body.replaceChildren();
    const header=document.createElement('tr'), checkCell=document.createElement('th'), all=document.createElement('input');
    all.type='checkbox';all.setAttribute('aria-label',data.labels.all);all.disabled=!removable.length;
    all.onchange=()=>{state.selected=new Set(all.checked?removable.map(r=>r.id):[]);update();};
    if(data.bulk){checkCell.append(all);header.append(checkCell);}
    data.columns.forEach((label,index)=>{
      const th=document.createElement('th');
      if(index===0){
        const button=document.createElement('button');button.textContent=label+' '+(state.descending?'↓':'↑');
        button.onclick=()=>{state.descending=!state.descending;render();};
        th.setAttribute('aria-sort',state.descending?'descending':'ascending');th.append(button);
      }else{th.textContent=label;}
      header.append(th);
    });
    const actions=document.createElement('th');actions.textContent='';header.append(actions);head.append(header);
    const rows=[...data.rows].sort((a,b)=>{
      const order=a.date.localeCompare(b.date)||a.sequence-b.sequence||a.order-b.order;
      return state.descending?-order:order;
    });
    rows.forEach(row=>{
      const tr=document.createElement('tr');tr.dataset.transactionId=row.id;tr.tabIndex=0;
      if(row.editable)tr.title=data.labels.hint;
      tr.ondblclick=e=>{if(!e.target.closest('input,button'))open(row);};
      tr.onkeydown=e=>{if(e.key==='Enter' && e.target===tr){e.preventDefault();open(row);}};
      const cell=document.createElement('td');
      if(row.removable){
        const input=document.createElement('input');input.type='checkbox';input.value=row.id;
        input.setAttribute('aria-label',row.selectLabel);
        input.onchange=()=>{if(input.checked)state.selected.add(row.id);else state.selected.delete(row.id);update();};
        cell.append(input);
      }
      if(data.bulk)tr.append(cell);
      row.cells.forEach((text,index)=>{const td=document.createElement('td');td.textContent=text;
        if(data.numeric.includes(index))td.classList.add('number');
        if(!data.bulk)td.classList.add('multiline');
        tr.append(td);});
      const action=document.createElement('td'),edit=document.createElement('button');edit.textContent=data.labels.edit;
      edit.disabled=!row.editable;edit.setAttribute('aria-label',row.editLabel);edit.onclick=()=>open(row);action.append(edit);tr.append(action);
      body.append(tr);
    });
    update();
  };
  remove.onclick=()=>send('remove',[...state.selected]);
  render();
}
'''


def render_transaction_list(records, frame, *, key, revision, on_edit, on_remove):
    rows = []
    for index, event in enumerate(records):
        values = frame.iloc[index]
        transaction = tr(values['Transaction'])
        label = format_message('{date} {transaction} · {quantity:g} units', date=event.date or tr('Undated'),
                               transaction=transaction, quantity=event.quantity)
        cells = values.to_dict()
        cells.update(Transaction=transaction, Status=tr(cells['Status']))
        rows.append(dict(id=event.id, date=event.date, sequence=event.sequence, order=index,
                         removable=event.kind not in ('opening', 'checkpoint') or event.source == 'confirmed_replacement', editable=True,
                         selectLabel=format_message('Select {name}', name=label),
                         editLabel=format_message('Edit {name}', name=label), cells=list(map(str, cells.values()))))
    render_transaction_rows(rows, frame.columns, key=key, revision=revision, on_edit=on_edit,
                            on_remove=on_remove, numeric=[2, 3, 4])


def render_transaction_rows(rows, columns, *, key, revision, on_edit, numeric, on_remove=None):
    """Keep transaction ordering and edit gestures consistent across ledger types."""
    labels = dict(table=tr('Transactions'), edit=tr('Edit'), remove=tr('Remove selected ({count})'),
                  all=tr('Select all transactions'), hint=tr('Double-click to edit'))

    def act():
        event = st.session_state.get(key, {}).get('action')
        if not event:
            return
        identities = event.get('ids', [])
        if event.get('revision') != revision or not identities or not set(identities) <= {row['id'] for row in rows}:
            st.warning(tr('History changed. Select the transactions again.'))
            return
        chosen = [row for row in rows if row['id'] in identities]
        if event.get('action') == 'edit' and len(identities) == 1 and all(row['editable'] for row in chosen):
            on_edit(identities[0])
        elif on_remove and event.get('action') == 'remove' and all(row['removable'] for row in chosen):
            on_remove(identities)
    component = st.components.v2.component('portfolio_transaction_list', html=HTML, css=CSS, js=JS)
    component(key=key, data=dict(rows=rows, columns=[tr(column) for column in columns],
                                 labels=labels, revision=revision, numeric=numeric, bulk=on_remove is not None),
              on_action_change=act)

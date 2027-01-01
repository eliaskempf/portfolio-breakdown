"""Shared read-only lists: one visual style, sorting, row actions and scrolling policy.

Lists expand with the page by default. Callers opt into BOUNDED_LIST_HEIGHT for
long ETF look-through results. Spreadsheet editors remain native editable grids.
Keep asset calculations and filtering denominators in their domain modules.
"""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json

import streamlit as st
from portfolio_app.interface.shared.language import preferences, tr
from portfolio_app.settings import GAIN_COLOR, LOSS_COLOR

BOUNDED_LIST_HEIGHT = 620


@dataclass(frozen=True)
class ListColumn:
    key: str
    label: str
    numeric: bool = False
    decimals: int = 2
    signed: bool = False
    directional: bool = False
    prefix: str = ''
    tooltip: str = ''
    help: str = ''
    badges: dict[str, str] | None = None
    display: str = ''
    secondary: str = ''
    width: int | None = None
    color_signed: bool = True
    secondary_help: str = ''
    secondary_compact: str = ''
    share_bar: str = ''
    translate_label: bool = False


HTML = """
<section>
  <input type="search" hidden />
  <div class="scroll"><table>
    <thead><tr></tr></thead><tbody></tbody>
  </table></div>
  <span id="exposure-details-hint" class="header-help" role="tooltip" popover="manual">See which holdings make up this exposure and, for eligible stocks, estimated gains from direct shares and ETFs.</span>
  <p class="empty" hidden>No matching rows.</p>
  <nav class="pagination" aria-label="Table pages" hidden></nav>
</section>
"""

CSS = """
:host{font-family:var(--st-font,system-ui,sans-serif);color:var(--st-text-color)}
*{box-sizing:border-box}input,button{font:inherit;color:inherit}
input{width:min(100%,360px);background:var(--st-secondary-background-color);border:1px solid color-mix(in srgb,currentColor 20%,transparent);border-radius:5px;padding:9px 12px;margin-bottom:12px}
input::placeholder{color:inherit;opacity:.55}.scroll{overflow-x:auto;border:1px solid color-mix(in srgb,currentColor 15%,transparent);border-radius:5px}
table{width:100%;border-collapse:collapse;font-size:14px;text-align:left}th,td{padding:10px 12px;border-bottom:1px solid color-mix(in srgb,currentColor 12%,transparent);white-space:nowrap}
table.sized{table-layout:fixed}table.sized tr[data-position-id]>td{overflow:hidden;text-overflow:ellipsis}
th{position:sticky;top:0;background:var(--st-secondary-background-color);font-weight:600;z-index:1}.header-help{position:fixed;inset:auto;margin:0;border:0;white-space:normal;text-align:left;width:min(260px,calc(100vw - 16px));padding:9px 12px;border-radius:5px;background:var(--st-secondary-background-color);color:var(--st-text-color);box-shadow:0 2px 8px #0003;font-size:12px;font-weight:400;pointer-events:none}th button{width:100%;padding:0;border:0;background:transparent;text-align:inherit;font-weight:inherit;cursor:pointer}
.share-track{display:block;width:min(100%,6rem);height:3px;margin:3px 0 0 auto;background:color-mix(in srgb,currentColor 9%,transparent)}
.share-fill{display:block;height:100%;background:var(--st-primary-color)}
.row-actions{width:1%;text-align:right}
.row-actions .action-strip{display:inline-flex;align-items:center;gap:4px}
.row-actions button{min-height:32px;min-width:32px;display:inline-grid;place-items:center;font:inherit;padding:3px 6px;white-space:nowrap;border:1px solid color-mix(in srgb,currentColor 22%,transparent);border-radius:var(--st-base-radius,5px);background:var(--st-background-color);color:inherit}
.row-actions button:hover,.row-actions button:focus-visible{border-color:var(--st-primary-color);color:var(--st-primary-color)}
.row-actions svg{width:16px;height:16px}
@media(pointer:coarse){.row-actions button{min-width:44px;min-height:44px}}
section:has(.row-actions) td{white-space:normal}
@media(max-width:640px){section:has(.row-actions) :is(td,th){padding:6px 3px}.action-strip:has(>button:nth-of-type(3)){display:grid;grid-template-columns:auto auto}.action-strip:has(>button:nth-of-type(3)) button:last-of-type{grid-column:span 2}}
section[data-interactive="true"] tbody tr{cursor:pointer}tbody tr:hover,tbody tr:focus{background:var(--st-secondary-background-color)}tbody tr:last-child td{border-bottom:0}
.pagination{display:flex;gap:10px;align-items:center;padding:10px 12px;font-size:13px}.pagination[hidden]{display:none}
.pagination button{font:inherit;color:inherit;border:1px solid color-mix(in srgb,currentColor 20%,transparent);border-radius:4px;background:transparent;padding:4px 10px;cursor:pointer}.pagination button:disabled{opacity:.45;cursor:default}
tr:focus-visible{outline:2px solid var(--st-primary-color);outline-offset:-2px}input:focus-visible,button:focus-visible{outline:2px solid var(--st-primary-color);outline-offset:2px}
td.number,th.number{text-align:right;font-variant-numeric:tabular-nums}td:first-child{font-weight:500}.secondary{display:block;font-size:12px;font-weight:400;opacity:.7;margin-top:4px;white-space:normal}
.secondary.compact{display:inline-block;margin:0 0 0 6px;vertical-align:baseline}.secondary.compact summary{list-style:none;cursor:pointer}.secondary.compact summary::-webkit-details-marker{display:none}.secondary.compact[open]{display:block;text-align:left;max-width:300px}
td.positive{color:var(--st-green-text-color,__GAIN_COLOR__)}td.negative{color:var(--st-red-text-color,__LOSS_COLOR__)}
td button{border:1px solid color-mix(in srgb,currentColor 20%,transparent);border-radius:4px;background:transparent;padding:4px 10px;cursor:pointer}
section.with-open-action{container-type:inline-size}
.with-open-action td:first-child,.with-open-action td:has(+.open-action-cell){white-space:normal}
.open-action-cell{text-align:right;width:1%}
button[data-open-row]{min-height:28px;padding:2px 4px;border:0;color:var(--st-link-color,var(--st-primary-color));font-weight:500}
button[data-open-row]:hover{text-decoration:underline}
.exposure-action-cell{position:sticky;right:0;width:5rem;text-align:right;background:var(--st-background-color);box-shadow:-1px 0 color-mix(in srgb,currentColor 12%,transparent)}
th.exposure-action-cell,tbody tr:hover>.exposure-action-cell{background:var(--st-secondary-background-color)}
th.exposure-action-cell{z-index:2}
button[data-preview-toggle]{display:flex;align-items:baseline;gap:6px;min-width:0;min-height:28px;padding:3px 0;border:0;text-align:left;white-space:normal;overflow-wrap:anywhere}
button.exposure-details{flex:none;padding:2px 8px;border:1px solid color-mix(in srgb,currentColor 22%,transparent);color:inherit;font-size:12px}
button.exposure-details:hover{background:var(--st-background-color);text-decoration:none}
button.compact-open{display:none}
@container (max-width:56rem){
  .open-action-cell,.wide-row-name{display:none}
  button.compact-open{display:inline-block;text-align:left;white-space:normal;width:max-content;max-width:58cqi;padding:2px 0;text-decoration:underline;text-underline-offset:2px}
}
button[data-detail-toggle]{border:0;background:transparent;padding:2px 7px;margin-left:4px;line-height:1}
.hierarchy-label{display:flex;align-items:baseline;gap:4px}.hierarchy-label>span{min-width:0}
button[data-group-toggle],.group-spacer{flex:0 0 24px;width:24px;padding:3px 0;border:0;text-align:center}
button[data-group-toggle].leg-toggle{flex:0 0 auto;width:auto;min-height:28px;padding:2px 7px;border-radius:5px;font-size:12px;font-weight:500;line-height:1.4;background:color-mix(in srgb,currentColor 7%,transparent);color:inherit;white-space:nowrap;cursor:pointer}
button[data-group-toggle].leg-toggle:hover,button[data-group-toggle].leg-toggle:focus-visible{color:var(--st-primary-color);background:color-mix(in srgb,var(--st-primary-color) 12%,transparent)}
tr[data-group="true"]{cursor:pointer}tr[data-group="true"]>td:first-child{font-weight:600}
.contract-detail-row>td{white-space:normal;font-weight:400;background:var(--st-secondary-background-color)}
.contract-details{display:flex;flex-wrap:nowrap;gap:24px;margin:0;font-size:12px;white-space:nowrap}
.contract-details>div{display:flex;gap:6px}.contract-details dt{opacity:.7}.contract-details dd{margin:0;font-variant-numeric:tabular-nums}
.preview-row{cursor:default!important}.preview-row>td{padding:0;background:color-mix(in srgb,var(--st-secondary-background-color) 55%,var(--st-background-color))}
.preview-panel{position:relative;display:grid;contain:inline-size;white-space:normal;font-size:13px;font-weight:400;padding-bottom:6px}
.preview-items{grid-column:1/-1;display:grid;grid-template-columns:subgrid;list-style:none;margin:0;padding:0}.preview-items li{grid-column:1/-1;display:grid;grid-template-columns:subgrid;min-height:30px}
.tree-branch{position:relative;display:flex;align-items:center;min-width:0;padding:5px 12px 5px 32px}
.tree-branch::before{content:'';position:absolute;left:12px;top:0;bottom:0;border-left:1px solid color-mix(in srgb,currentColor 27%,transparent)}
.tree-branch::after{content:'';position:absolute;left:12px;top:50%;width:13px;border-top:1px solid color-mix(in srgb,currentColor 27%,transparent)}
.preview-items li:last-child .tree-branch::before{bottom:50%}.tree-label{grid-column:1}.tree-label span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tree-total-parent{padding-right:40px}.tree-amount{justify-content:flex-end;padding-left:calc(var(--tree-value-root,12px) + 20px);font-variant-numeric:tabular-nums;white-space:nowrap}
.tree-amount::before,.tree-amount::after{left:var(--tree-value-root,12px)}
.tree-share{padding:5px 12px;align-self:center;text-align:right;opacity:.75;white-space:nowrap;font-variant-numeric:tabular-nums;font-size:13px}
.preview-more{grid-column:1/-1;margin:2px 12px 0 32px;font-size:12px;opacity:.65}
.empty{font-size:14px;opacity:.65}.badges{display:flex;gap:5px;flex-wrap:wrap;max-width:340px}.badge{font-size:12px;white-space:normal;border-radius:4px;padding:3px 6px;background:color-mix(in srgb,var(--badge-color) 15%,transparent);color:var(--st-text-color);border:1px solid color-mix(in srgb,var(--badge-color) 45%,transparent)}
""".replace("__GAIN_COLOR__", GAIN_COLOR).replace("__LOSS_COLOR__", LOSS_COLOR)

def _list_captions(tr):
    return dict(open=tr('{action} for {name}'), details=tr('Details'), actions=tr('Actions'),
                    showSources=tr('Show sources for {name}'), hideSources=tr('Hide sources for {name}'),
                    sources=tr('Sources for {name}'), contributions=tr('Source contributions'),
                    unavailable=tr('Unavailable'), sort=tr('Activate to sort by {label}.'),
                    collapse=tr('Collapse {name}'), expand=tr('Expand {name}'),
                    showContracts=tr('Show contract details for {name}'), hideContracts=tr('Hide contract details for {name}'),
                    editName=tr('Edit {name}'), edit=tr('Edit'), ofAsset=tr('of asset'),
                    companyShare=tr('Share of this company’s total exposure'), assetShare=tr('Share of this asset’s total exposure'),
                    more=tr('+{count} more in Details'), page=tr('Page {page} of {total} · {count} {items}'), assets=tr('assets'),
                    empty=tr('No matching rows.'), pages=tr('Table pages'), filter=tr('Filter list'),
                    valuation=tr('Valuation details'), previous=tr('Previous'), next=tr('Next'),
                    hint=tr('See which holdings make up this exposure and, for eligible stocks, estimated gains from direct shares and ETFs.'))


JS = """
export default function({parentElement:root,data,setTriggerValue,setStateValue}) {
  if (!Array.isArray(data.rows)) {
    const {fields,values,idColumn}=data.rows;
    const rows=JSON.parse(values).map(cells=>{
      const row={};
      fields.forEach((name,index)=>{row[name]=cells[index];});
      row.id=String(row[idColumn]);
      return row;
    });
    data={...data,rows};
  }
  root.previewResizeObserver?.disconnect();
  root.tooltipEvents?.abort();
  const tooltipEvents=new AbortController();root.tooltipEvents=tooltipEvents;
  // Top-layer help cannot enlarge or be clipped by the table's scroll viewport.
  const hideHints=()=>root.querySelectorAll('.header-help:popover-open').forEach(hint=>hint.hidePopover());
  window.addEventListener('resize',hideHints,{signal:tooltipEvents.signal});
  const input=root.querySelector('input'), head=root.querySelector('thead tr'), body=root.querySelector('tbody');
  const section=root.querySelector('section'), viewport=root.querySelector('.scroll'), table=root.querySelector('table');
  section.dataset.interactive=String(data.interactive && !data.rowActions);
  section.classList.toggle('with-open-action',Boolean(data.openLabel));
  const hasActions=Boolean(data.editable || data.openLabel || data.previewColumn || data.rowActions);
  const detailHint=root.querySelector('#exposure-details-hint');
  const captions=data.captions || __ENGLISH_CAPTIONS__;
  const message=(template,values)=>template.replace(/[{]([a-z]+)[}]/g, (_,key)=>String(values[key]));
  detailHint.textContent=captions.hint;
  root.querySelector('.empty').textContent=captions.empty;
  root.querySelector('.pagination').setAttribute('aria-label',captions.pages);
  section.setAttribute('aria-label',data.title);table.setAttribute('aria-label',data.title);
  viewport.style.maxHeight=data.maxHeight?data.maxHeight+'px':'none';
  viewport.style.overflowY=data.maxHeight?'auto':'';
  input.hidden=!data.searchLabel;
  input.setAttribute('aria-label',data.searchLabel||captions.filter);
  input.placeholder=data.searchHint||(data.searchLabel||captions.filter)+'…';
  input.title=data.searchHint||'';
  if(data.searchHint)input.setAttribute('aria-description',data.searchHint);else input.removeAttribute('aria-description');
  const storageKey='portfolio-list-'+data.context;
  let saved={};try{saved=JSON.parse(sessionStorage.getItem(storageKey)||'{}');}catch{}
  const state=root.listContext===data.context?root.listState:{key:data.defaultSort,direction:-1,query:'',...saved};
  const defaultGroups=new Set(data.initialExpanded || []);
  // Keep explicit clicks across rerenders while newly funded branches follow the current plan.
  state.groupOverrides ??= Object.fromEntries((state.expandedGroups || []).map(id=>[id,true]));
  delete state.expandedGroups;
  root.listContext=data.context;root.listState=state;input.value=state.query;
  const persist=()=>{try{sessionStorage.setItem(storageKey,JSON.stringify(state));}catch{}};
  const columns=data.columns;
  const sized=columns.some(column=>column.width);
  table.classList.toggle('sized',sized);
  table.style.minWidth=sized?(columns.reduce((sum,column)=>sum+(column.width||160),data.previewColumn?80:0)+'px'):'';
  if (!columns.some(column => column.key === state.key)) {state.key=data.defaultSort;state.direction=-1;}
  const numeric=new Set(columns.filter(column=>column.numeric).map(column=>column.key));
  const element=(tag,text)=>{const node=document.createElement(tag);node.textContent=text;return node;};
  const open=(row,action='details')=>{
    if(!data.interactive)return;
    hideHints();
    state.focus=row.id;state.focusAction=action;persist();
    if(data.previewColumn)root.awaitingDialogClose=true;
    const host=section.getRootNode().host || section;
    const stale=Boolean(host.closest('[data-stale="true"]'));
    const event={id:row.id,action,revision:data.revision,context:data.context,stale};
    // Keep navigation in the next timer snapshot. A second visit to the same
    // row must also change the selection after Back returns to the statement.
    if(data.lastSelection!=null)setStateValue('open',{...event,selectedAt:performance.timeOrigin+performance.now()});
    else setTriggerValue('open',event);
  };
  let hintAnchor=null, activeHint=null;
  const placeHint=(button,hint)=>{
    const anchor=button.getBoundingClientRect(),box=hint.getBoundingClientRect();
    hint.style.left=Math.max(8,Math.min(anchor.left,window.innerWidth-box.width-8))+'px';
    hint.style.top=Math.max(8,anchor.bottom+6+box.height<=window.innerHeight-8
      ?anchor.bottom+6:anchor.top-box.height-6)+'px';
  };
  window.addEventListener('scroll',()=>{
    // Focusing an action can scroll it into view after its hint has opened.
    if(activeHint?.matches(':popover-open') && hintAnchor?.matches(':hover,:focus')){
      const rect=hintAnchor.getBoundingClientRect();
      if(rect.top<window.innerHeight && rect.bottom>0 && rect.left<window.innerWidth && rect.right>0){
        placeHint(hintAnchor,activeHint);return;
      }
    }
    hideHints();
  },{capture:true,signal:tooltipEvents.signal});
  const attachHint=(hoverTarget,button,hint)=>{
    const showHint=()=>{
      hideHints();hint.showPopover();
      hintAnchor=button;activeHint=hint;
      placeHint(button,hint);
    };
    hoverTarget.onmouseenter=showHint;button.onfocus=showHint;
    hoverTarget.onmouseleave=()=>{if(!hoverTarget.matches(':focus-within'))hint.hidePopover();};
    button.onblur=()=>hint.hidePopover();
    button.onkeydown=event=>{if(event.key==='Escape'){hint.hidePopover();event.stopPropagation();}};
  };
  const openButton=(row,label)=>{
    const button=element('button',label);
    button.type='button';button.dataset.openRow='true';
    button.setAttribute('aria-label',row.openLabel || message(captions.open,{action:data.openLabel || captions.details,name:row[columns[0].key]}));
    button.onclick=()=>open(row);
    return button;
  };
  const actionPaths={
    edit:'m4 16-.75 4.75L8 20 20 8l-4-4L4 16Zm9.5-9.5 4 4',
    skip:'M12 3a9 9 0 1 1 0 18 9 9 0 1 1 0-18ZM8 12h8',
    undo:'m8 5-5 5 5 5M3 10h10a5 5 0 0 1 0 10h-2'
  };
  const groupRows=row=>data.children?.[row.id]||[];
  const expanded=row=>Object.hasOwn(state.groupOverrides,row.id)?state.groupOverrides[row.id]:defaultGroups.has(row.id);
  const toggleGroup=row=>{
    const next=!expanded(row);
    if(next===defaultGroups.has(row.id))delete state.groupOverrides[row.id];
    else state.groupOverrides[row.id]=next;
    persist();render();
    body.querySelector('tr[data-position-id="'+CSS.escape(row.id)+'"] [data-group-toggle]')?.focus({preventScroll:true});
  };
  if (!data.rows.some(row=>row.id===state.detailId && row.details?.length)) state.detailId=null;
  const detailId=row=>'contract-details-'+encodeURIComponent(data.context+'-'+row.id);
  const toggleDetails=row=>{
    state.detailId=state.detailId===row.id?null:row.id;
    state.focus=row.id;state.focusAction='disclosure';persist();render();
    body.querySelector('tr[data-position-id="'+CSS.escape(row.id)+'"] [data-detail-toggle]')?.focus({preventScroll:true});
  };
  const detailRow=row=>{
    const tr=element('tr','');tr.className='contract-detail-row';tr.id=detailId(row);
    const td=element('td','');td.colSpan=columns.length+(hasActions?1:0);
    const details=element('dl','');details.className='contract-details';details.setAttribute('aria-label','Contract details for '+row.name);
    for(const detail of row.details){const item=element('div','');item.append(element('dt',detail.label),element('dd',detail.value));details.appendChild(item);}
    td.appendChild(details);tr.appendChild(td);tr.onclick=()=>open(row);return tr;
  };
  const cell=(row,column)=>{
        const field=column.key;
        let value=row[field];
        if(column.numeric)value=value==null?'—':Number(value).toLocaleString(data.region || undefined,{maximumFractionDigits:column.decimals,minimumFractionDigits:column.decimals===10?0:column.decimals});
        if(column.display && row[column.display]!=null)value=row[column.display];
        const td=element('td',value==null||value===''?'—':String(value));
        if(column.numeric)td.className='number';
        if(column.width && !column.numeric)td.title=String(row[field]??'');
        if(column.tooltip)td.title=String(row[column.tooltip]||'');
        if(column.signed || column.directional){
          td.title=String(row.note||column.help||'');
          const colored=column.color_signed!==false;
          if(row[field]>0 && colored)td.classList.add('positive');
          else if(row[field]<0 && colored)td.classList.add('negative');
          if(column.directional && row[field]!=null){
            const direction=row[field]>0?'▲ ':row[field]<0?'▼ ':'';
            td.textContent=direction+Math.abs(Number(row[field])).toLocaleString(data.region || undefined,{maximumFractionDigits:column.decimals,minimumFractionDigits:column.decimals});
          }else if(row[field]>0)td.textContent='+'+td.textContent;
        }
        if(column.badges && Array.isArray(row[field])){
          td.replaceChildren();const badges=element('div','');badges.className='badges';
          for(const label of row[field]){const badge=element('span',label);badge.className='badge';badge.style.setProperty('--badge-color',column.badges[label]||'#7b8493');badges.appendChild(badge);}
          td.appendChild(badges);
        } else if(row[field]!=null && column.prefix)td.textContent=column.prefix+td.textContent;
    if(column.secondary && row[column.secondary]){
      if(column.secondary_help && row[column.secondary_help]){
        const details=element('details','');details.className='secondary';
        const summary=element('summary',String(row[column.secondary]));details.appendChild(summary);
        if(column.secondary_compact && row[column.secondary_compact]){
          details.classList.add('compact');summary.setAttribute('aria-label',captions.valuation);
          summary.title=String(row[column.secondary_help]);
        }
        const explanation=element('span',String(row[column.secondary_help]));explanation.style.whiteSpace='normal';details.appendChild(explanation);
        details.addEventListener('click',event=>event.stopPropagation());
        details.addEventListener('keydown',event=>event.stopPropagation());td.appendChild(details);
      } else {
        const subtitle=element('span',String(row[column.secondary]));subtitle.className='secondary';td.appendChild(subtitle);
      }
    }
    if(column.share_bar && row[column.share_bar]>0){
      const track=element('span',''),fill=element('span','');
      track.className='share-track';track.setAttribute('aria-hidden','true');
      fill.className='share-fill';fill.style.width=Math.min(100,100*row[column.share_bar])+'%';
      track.append(fill);td.append(track);
    }
    return td;
  };
  if (!data.rows.some(row=>row.id===state.expandedId)) state.expandedId=null;
  const updateToggle=(tr,row)=>{
    const toggle=tr.querySelector('[data-preview-toggle]');
    if(!toggle)return;
    const expanded=row.id===state.expandedId;
    toggle.firstElementChild.textContent=expanded?'▾':'▸';
    toggle.setAttribute('aria-label',message(expanded?captions.hideSources:captions.showSources,{name:row[columns[0].key]}));
    toggle.setAttribute('aria-expanded',String(expanded));
  };
  const preview=row=>{
    state.focus=row.id;state.focusAction='preview';
    const previous=state.expandedId;
    state.expandedId=previous===row.id?null:row.id;persist();
    // Change only the expanded row, without rebuilding a potentially long table
    // or triggering a Streamlit rerun.
    body.querySelector('.preview-row')?.remove();
    for(const id of [previous,row.id]){
      const tr=body.querySelector('tr[data-position-id="'+CSS.escape(id??'')+'"]');
      const item=data.rows.find(item=>item.id===id);
      if(tr&&item){
        updateToggle(tr,item);
        if(id===state.expandedId && data.previews?.assets?.[id])tr.after(previewRow(item));
      }
    }
    body.querySelector('tr[data-position-id="'+CSS.escape(row.id)+'"] [data-preview-toggle]')?.focus({preventScroll:true});
  };
  const entity=data.previews?.entity || 'asset';
  const alignPreview=(panel,row)=>{
    panel.style.gridTemplateColumns=Array.from(head.children,th=>th.getBoundingClientRect().width+'px').join(' ');
    const parent=body.querySelector('tr[data-position-id="'+CSS.escape(row.id)+'"]');
    const value=parent?.children[columns.findIndex(column=>column.key===data.previewValueColumn)];
    if(value){
      const range=document.createRange();range.selectNodeContents(value);
      panel.style.setProperty('--tree-value-root',(range.getBoundingClientRect().left-value.getBoundingClientRect().left)+'px');
    }
  };
  const previewRow=row=>{
    const outer=element('tr','');outer.className='preview-row';
    const td=element('td','');td.colSpan=columns.length+(hasActions?1:0);
    const panel=element('section','');panel.className='preview-panel';panel.setAttribute('role','region');
    panel.setAttribute('aria-label',message(captions.sources,{name:row[columns[0].key]}));
    const [more,...sources]=data.previews.assets[row.id];
    alignPreview(panel,row);
    const items=element('ul','');items.className='preview-items';items.setAttribute('aria-label',captions.contributions);
    for(const [source,amountValue,shareValue] of sources){
      const sourceLabel=data.previews.labels[source];
      const amountNumber=amountValue?.toLocaleString(data.region || 'en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
      const amountText=amountValue==null?captions.unavailable:(data.region?amountNumber+' '+data.previews.symbol.trim():data.previews.symbol+amountNumber);
      const item=element('li','');
      const label=element('span','');label.className='tree-branch tree-label';label.title=sourceLabel;label.appendChild(element('span',sourceLabel));
      const amount=element('span','');amount.className='tree-branch tree-amount';
      amount.style.gridColumn=String(columns.findIndex(column=>column.key===data.previewValueColumn)+1);
      amount.appendChild(element('span',amountText));
      const share=element('span',(shareValue==null?'—':(data.region?shareValue.toLocaleString(data.region,{minimumFractionDigits:2,maximumFractionDigits:2})+' %':shareValue.toFixed(2)+'%'))+' '+(data.previews.shareLabel || captions.ofAsset));share.className='tree-share';share.title=entity==='company'?captions.companyShare:captions.assetShare;
      share.style.gridColumn=String(columns.findIndex(column=>column.key===data.previewShareColumn)+1);
      item.append(label,amount,share);
      items.appendChild(item);
    }
    panel.appendChild(items);
    if(more){const note=element('p',message(captions.more,{count:more}));note.className='preview-more';panel.appendChild(note);}
    td.appendChild(panel);outer.appendChild(td);return outer;
  };
  const freshnessKeys=new Set(['valuationLabel','valuationDetail','valuationCompact','note']);
  // Exposure supplies a content revision covering its rows and source facts.
  // Other lists can patch quote ages without replacing the mounted rows.
  const structure=data.previewColumn
    ?JSON.stringify([data.context,data.revision,data.region,data.captions,data.columns,data.maxHeight,data.pageSize,data.previews.symbol])
    :JSON.stringify({...data,rows:data.rows.map(row=>Object.fromEntries(
      Object.entries(row).filter(([key])=>!freshnessKeys.has(key))))});
  const retainRows=root.listStructure===structure;
  root.listStructure=structure;root.listData=data;
  const render=(retain=false)=>{
    // Old header/row listeners also read the latest display metadata.
    data=root.listData;
    if(retain){
      const lookup=new Map([...data.rows,...Object.values(data.children||{}).flat()].map(row=>[String(row.id),row]));
      for(const tr of body.querySelectorAll('tr[data-position-id]')){
        const row=lookup.get(tr.dataset.positionId);if(!row)continue;
        columns.forEach((column,index)=>{
          const td=tr.children[index];
          if(column.signed || column.directional){
            const title=String(row.note||column.help||'');if(td.title!==title)td.title=title;
          }
          if(column.secondary){
            const old=td.querySelector('.secondary'),next=cell(row,column).querySelector('.secondary');
            if(old && next && old.tagName===next.tagName){
              if(old.className!==next.className)old.className=next.className;
              if(old.tagName==='DETAILS'){
                for(const selector of ['summary','span']){
                  const a=old.querySelector(selector),b=next.querySelector(selector);
                  if(a.textContent!==b.textContent)a.textContent=b.textContent;
                  for(const attr of ['title','aria-label']){
                    if(a.getAttribute(attr)!==b.getAttribute(attr)){
                      if(b.hasAttribute(attr))a.setAttribute(attr,b.getAttribute(attr));else a.removeAttribute(attr);
                    }
                  }
                }
              }else if(old.textContent!==next.textContent)old.textContent=next.textContent;
            }else{
              const focused=old?.contains(document.activeElement);
              old?.remove();if(next)td.append(next);
              if(focused)(next?.querySelector('summary')||tr).focus({preventScroll:true});
            }
          }
        });
      }
      return;
    }
    const query=state.query.trim().toLocaleLowerCase();
    const matches=row=>data.searchFields.some(field=>String(row[field]??'').toLocaleLowerCase().includes(query));
    let rows=data.rows.filter(row=>!data.searchLabel || matches(row) || (row.openOnSelect && groupRows(row).some(matches)));
    const {key,direction}=state;
    const compare=(a,b)=>{
      if(a[key]==null)return b[key]==null?0:1;if(b[key]==null)return -1;
      return direction*(numeric.has(key)?a[key]-b[key]:String(a[key]||'').localeCompare(String(b[key]||'')));
    };
    if(!data.sortChildrenOnly)rows.sort(compare);
    if(data.children){
      const visible=[];
      const visit=(siblings,depth)=>{
        for(const row of siblings){
          visible.push({...row,treeDepth:depth});
          if(expanded(row))visit([...groupRows(row)].sort(compare),depth+1);
        }
      };
      visit(rows,0);rows=visible;
    }
    // A derivative follows its companion even when the list is sorted.
    for(const row of [...rows]){
      if(row.companionId && rows.some(other=>other.id===row.companionId)){
        rows.splice(rows.indexOf(row),1);
        rows.splice(rows.findIndex(other=>other.id===row.companionId)+1,0,row);
      }
    }
    head.replaceChildren();body.replaceChildren();
    for(const {key:field,label,width,help} of columns){
      const th=element('th',''),button=element('button',label+(key===field?(direction===1?' ↑':' ↓'):''));
      if(width)th.style.width=width+'px';
      th.scope='col';if(numeric.has(field))th.className='number';
      if(key===field)th.setAttribute('aria-sort',direction===1?'ascending':'descending');
      button.type='button';button.onclick=()=>{state.page=0;state.key=field;state.direction=key===field?-direction:1;persist();render();head.querySelectorAll('button')[columns.findIndex(c=>c.key===field)].focus();};
      const explanation=(help?help+' ':'')+message(captions.sort,{label});
      button.setAttribute('aria-description',explanation);
      const hint=element('span',explanation);hint.className='header-help';hint.setAttribute('role','tooltip');hint.setAttribute('aria-hidden','true');
      hint.setAttribute('popover','manual');
      attachHint(th,button,hint);
      th.append(button,hint);head.appendChild(th);
    }
    if(hasActions){
      const actions=element('th','');actions.scope='col';actions.setAttribute('aria-label',captions.actions);
      if(data.previewColumn)actions.className='exposure-action-cell';
      else if(!data.editable && !data.rowActions)actions.className='open-action-cell';
      head.appendChild(actions);
    }
    const pages=data.pageSize?Math.max(1,Math.ceil(rows.length/data.pageSize)):1;
    state.page=Math.min(Math.max(0,state.page||0),pages-1);
    const pageRows=data.pageSize?rows.slice(state.page*data.pageSize,(state.page+1)*data.pageSize):rows;
    const pager=root.querySelector('.pagination');pager.hidden=pages<=1;pager.replaceChildren();
    if(pages>1){
      const previous=element('button',captions.previous),next=element('button',captions.next);
      previous.type=next.type='button';previous.disabled=state.page===0;next.disabled=state.page===pages-1;
      previous.onclick=()=>{state.page--;persist();render();root.querySelector('.pagination button:not(:disabled)')?.focus();};
      next.onclick=()=>{state.page++;persist();render();[...root.querySelectorAll('.pagination button:not(:disabled)')].at(-1)?.focus();};
      pager.append(previous,element('span',' '+message(captions.page,{page:state.page+1,total:pages,count:rows.length,items:data.previews?.plural || captions.assets})+' '),next);
    }
    for(const row of pageRows){
      const group=groupRows(row).length>0;
      const tr=document.createElement('tr');tr.tabIndex=(data.interactive && !data.openLabel && !data.previewColumn && !data.rowActions)||group?0:-1;tr.dataset.positionId=row.id;
      tr.dataset.group=String(group);
      const act=()=>{
        if(group && !row.openOnSelect)toggleGroup(row);
        else if(data.previewColumn)preview(row);
        else if(!data.rowActions)open(row);
      };
      tr.onclick=event=>{if(!event.target.closest('button,details'))act();};
      tr.onkeydown=event=>{
        const fromName=data.previewColumn && event.target.matches('[data-preview-toggle]');
        if(event.target!==tr && !fromName)return;
        if(event.target===tr && (event.key==='Enter'||(group&&event.key===' '))){event.preventDefault();act();}
        if(group && ((event.key==='ArrowRight'&&!expanded(row))||(event.key==='ArrowLeft'&&expanded(row)))){event.preventDefault();toggleGroup(row);}
        if(event.key==='ArrowDown'||event.key==='ArrowUp'){event.preventDefault();let next=event.key==='ArrowDown'?tr.nextElementSibling:tr.previousElementSibling;while(next&&!next.dataset.positionId)next=event.key==='ArrowDown'?next.nextElementSibling:next.previousElementSibling;(fromName?next?.querySelector('[data-preview-toggle]'):next)?.focus();}
      };
      for(const column of columns){
        const td=cell(row,column);
        if(data.previewColumn && column===columns[0]){
          const toggle=element('button','');toggle.type='button';toggle.dataset.previewToggle='true';
          const arrow=element('span','');arrow.setAttribute('aria-hidden','true');
          toggle.append(arrow,element('span',row[column.key]));toggle.onclick=()=>preview(row);
          td.replaceChildren(toggle);
        }
        if(data.openLabel && column===columns[0]){
          const name=element('span','');name.className='wide-row-name';name.append(...td.childNodes);
          const compact=openButton(row,row[column.key]);compact.className='compact-open';
          td.append(name,compact);
          const secondary=name.querySelector('.secondary');if(secondary)td.append(secondary);
        }
        if(data.children && column===columns[0]){
          const label=element('span','');label.append(...td.childNodes);
          const wrapper=element('div','');wrapper.className='hierarchy-label';wrapper.style.paddingLeft=(row.treeDepth*20)+'px';
          const toggle=element(group?'button':'span',group?(expanded(row)?'▾':'▸'):'');
          if(group){
            toggle.type='button';toggle.dataset.groupToggle='true';
            if(row.groupLabel){
              toggle.className='leg-toggle';
              toggle.textContent+=' '+row.groupLabel;
            }
            toggle.setAttribute('aria-label',message(expanded(row)?captions.collapse:captions.expand,{name:row[column.key]}));
            toggle.setAttribute('aria-expanded',String(expanded(row)));
            toggle.onclick=()=>toggleGroup(row);
          }else toggle.className='group-spacer';
          wrapper.append(toggle,label);td.append(wrapper);
        }
        if(column.key===data.detailsColumn && row.details?.length){
          const expanded=state.detailId===row.id;
          const toggle=element('button',expanded?'▾':'▸');toggle.type='button';toggle.dataset.detailToggle='true';
          toggle.setAttribute('aria-label',message(expanded?captions.hideContracts:captions.showContracts,{name:row.name}));
          toggle.setAttribute('aria-expanded',String(expanded));toggle.setAttribute('aria-controls',detailId(row));
          toggle.onclick=event=>{event.stopPropagation();toggleDetails(row);};td.append(toggle);
        }
        if(column.key===data.previewValueColumn)td.classList.add('tree-total-parent');
        tr.appendChild(td);
      }
      if(hasActions){
        const td=element('td','');
        if(data.previewColumn){
          td.className='exposure-action-cell';
          const details=openButton(row,captions.details);details.className='exposure-details';
          details.setAttribute('aria-describedby',detailHint.id);
          attachHint(details,details,detailHint);td.appendChild(details);
        }
        if(data.rowActions){
          td.className='row-actions';
          const strip=element('div','');strip.className='action-strip';td.append(strip);
          for(const [action,label] of Object.entries(row.actions || {})){
            const pathData=actionPaths[action];
            const button=element('button',pathData?'':label);
            if(pathData){
              const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');
              icon.setAttribute('viewBox','0 0 24 24');icon.setAttribute('aria-hidden','true');
              const path=document.createElementNS(icon.namespaceURI,'path');
              path.setAttribute('d',pathData);path.setAttribute('fill','none');path.setAttribute('stroke','currentColor');
              path.setAttribute('stroke-width','1.75');path.setAttribute('stroke-linejoin','round');path.setAttribute('stroke-linecap','round');
              icon.append(path);button.append(icon);
              const hint=element('span',label);
              hint.className='header-help';hint.setAttribute('popover','manual');hint.setAttribute('aria-hidden','true');
              attachHint(button,button,hint);strip.append(hint);
            }
            button.dataset.rowAction=action;
            button.type='button';button.setAttribute('aria-label',label+' · '+row[columns[0].key]);
            button.onclick=()=>open(row,action);strip.append(button);
          }
        }
        if(data.openLabel)td.appendChild(openButton(row,data.openLabel));
        if(data.editable){
          const button=element('button','✎');button.type='button';
          button.setAttribute('aria-label',row.editLabel||message(captions.editName,{name:row.name||row.id}));
          button.title=captions.edit;button.onclick=()=>open(row,'edit');td.appendChild(button);
        }else if(!data.previewColumn && !data.rowActions)td.className='open-action-cell';
        tr.appendChild(td);
      }
      if(data.previewColumn)updateToggle(tr,row);
      body.appendChild(tr);
      if(row.id===state.detailId && row.details?.length)body.appendChild(detailRow(row));
      if(row.id===state.expandedId && data.previews?.assets?.[row.id])body.appendChild(previewRow(row));
    }
    root.querySelector('.empty').hidden=rows.length!==0;
  };
  input.oninput=()=>{state.page=0;state.query=input.value;persist();render();};render(retainRows);
  // Match the parent table's columns after resizing or toggling ticker display.
  // The preview remains local and does not cause a Streamlit rerun.
  const observer=new ResizeObserver(()=>{
    const panel=body.querySelector('.preview-panel');
    if(panel)alignPreview(panel,{id:state.expandedId});
  });
  observer.observe(table);root.previewResizeObserver=observer;
  const restoreFocus=()=>{
    const focused=body.querySelector('tr[data-position-id="'+CSS.escape(state.focus)+'"]');
    let target=focused;
    if(state.focusAction==='preview')target=focused?.querySelector('[data-preview-toggle]');
    else if(state.focusAction==='disclosure')target=focused?.querySelector('[data-detail-toggle]');
    else if(data.rowActions && focused && (Object.hasOwn(actionPaths,state.focusAction)||state.focusAction==='targets')){
      const buttonFor=action=>focused.querySelector('button[data-row-action="'+CSS.escape(action)+'"]');
      const alternate={skip:'undo',undo:'skip'}[state.focusAction];
      target=buttonFor(state.focusAction)||(alternate && buttonFor(alternate))||focused;
    }
    else if((data.openLabel || data.previewColumn) && focused)target=Array.from(focused.querySelectorAll('[data-open-row]')).find(button=>button.getClientRects().length);
    target?.focus({preventScroll:true});
  };
  if(!retainRows&&state.focus&&!document.querySelector('[role="dialog"]'))restoreFocus();
  // Mobile tab and period switches can temporarily unmount the dialog.
  // Keep the opener until the next interaction in the underlying application.
  const appRoot=document.getElementById('root');
  let dialogFocus;
  if(data.previewColumn && appRoot){
    const forgetOpener=()=>{root.awaitingDialogClose=false;};
    for(const type of ['pointerdown','keydown']){
      appRoot.addEventListener(type,forgetOpener,{capture:true,signal:tooltipEvents.signal});
    }
    dialogFocus=new MutationObserver(()=>{
      if(root.awaitingDialogClose && !appRoot.inert)requestAnimationFrame(()=>{
        if(root.awaitingDialogClose && !appRoot.inert && document.activeElement===document.body)restoreFocus();
      });
    });
    dialogFocus.observe(appRoot,{attributes:true,attributeFilter:['inert']});
  }
  return ()=>{dialogFocus?.disconnect();observer.disconnect();tooltipEvents.abort();hideHints();};
}
""".replace("__ENGLISH_CAPTIONS__", json.dumps(_list_captions(str)))


def frame_rows(table, *, id_column=None):
    """Serialize display rows with explicit nulls, preserving original columns."""
    rows = json.loads(table.to_json(orient='records', double_precision=15))
    for index, row in enumerate(rows):
        row['id'] = str(row[id_column]) if id_column else str(index)
    return rows


@dataclass(frozen=True)
class PackedFrameRows:
    payload: dict
    ids: frozenset[str]


def packed_frame_rows(table, *, id_column):
    """Pack a homogeneous table with string row IDs for client-side sorting and paging."""
    payload = {'fields': list(table.columns), 'idColumn': id_column,
               'values': table.to_json(orient='values', double_precision=15)}
    return PackedFrameRows(payload, frozenset(table[id_column]))


def render_list(rows, columns, *, key, context, title, on_open=None, open_label=None, editable=False, select_row=False,
                revision=None, max_height=None, search_label=None, search_hint=None, search_fields=(), default_sort=None,
                sort_children_only=False,
                preview_column=None, preview_value_column=None, preview_share_column=None, previews=None, details_column=None, page_size=None, children=None, initial_expanded=(), row_actions=False):
    packed = isinstance(rows, PackedFrameRows)
    client_rows = rows.payload if packed else rows
    revision = revision or sha256(repr((client_rows, children)).encode()).hexdigest()

    def contains_row(identity):
        if not isinstance(identity, str):
            return False
        found = identity in rows.ids if packed else any(row['id'] == identity for row in rows)
        return found or any(row['id'] == identity for siblings in (children or {}).values() for row in siblings)

    def handle_open():
        event = st.session_state.get(key, {}).get('open')
        if not event or not on_open:
            return
        if select_row:
            # Queued timer snapshots can repeat a selection after the list unmounts.
            selected_at = event.get('selectedAt', 0)
            receipt = key + '_last_selection'
            if selected_at <= st.session_state.get(receipt, 0):
                return
            st.session_state[receipt] = selected_at
        if (event.get('context') != context or event.get('revision') != revision
                or not contains_row(event.get('id'))):
            st.warning(tr('The list changed. Select the row again from the refreshed list.'))
            return
        action = event.get('action')
        if row_actions:
            siblings = [rows, *(children or {}).values()]
            if not event.get('stale') and any(action in row.get('actions', {}) for group in siblings
                                              for row in group if row['id'] == event['id']):
                on_open(event)
        elif action == 'details' or (editable and action == 'edit'):
            on_open(event)

    from portfolio_app.interface.shared.currency_display import money_label
    monetary = {'Value', 'Cost', 'Gain', 'Total', 'Direct', 'ETF-derived', 'Position', 'Contribution',
                'Exposure', 'Reserved', 'Invested', 'Unallocated', 'Trade', 'Current', 'After', 'Budget'}
    specs = [asdict(column) for column in columns]
    for spec in specs:
        currency_heading = spec['numeric'] and spec['label'] in monetary
        if spec.pop('translate_label'):
            spec['label'] = tr(spec['label'])
        if currency_heading:
            spec['label'] = money_label(spec['label'])
    component = st.components.v2.component('portfolio_data_list', html=HTML, css=CSS, js=JS)
    captions = _list_captions(tr)
    region = preferences().region
    # A selection can unmount the list while fragment polls age its browser cache.
    # Echo its receipt so Back sends a fresh table. Ordinary redraws still share it.
    last_selection = st.session_state.get(key + '_last_selection', 0) if select_row else None
    component(key=key, data={'captions': captions, 'region': None if region == 'current' else region, 'rows': client_rows, 'columns': specs,
        'revision': revision, 'context': context, 'title': title, 'interactive': bool(on_open),
        'lastSelection': last_selection, 'rowActions': row_actions, 'initialExpanded': initial_expanded, 'editable': editable, 'openLabel': open_label, 'maxHeight': max_height, 'pageSize': page_size, 'searchLabel': search_label, 'children': children,
        'searchHint': search_hint, 'searchFields': search_fields, 'defaultSort': default_sort, 'detailsColumn': details_column,
        'sortChildrenOnly': sort_children_only,
        'previewColumn': preview_column, 'previewValueColumn': preview_value_column, 'previewShareColumn': preview_share_column, 'previews': previews}, on_open_change=handle_open)

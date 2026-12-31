"""Debounced, keyboard-accessible listing search; provider text is never HTML."""

from hashlib import sha256
from uuid import uuid4

import streamlit as st

from portfolio_app.interface.shared.language import tr

SEARCH_KEY = "position_edit_search_box"
HTML = """
<section aria-label="Find an investment">
 <label for="query">Find an investment</label>
 <div class="input-wrap"><span aria-hidden="true">⌕</span><input id="query" type="search" placeholder="Company, ETF, ticker or ISIN…" autocomplete="off" maxlength="120" aria-describedby="status" /><kbd aria-hidden="true">↵</kbd></div>
 <p id="status" role="status" aria-live="polite"></p>
 <div class="results" aria-label="Search results"></div>
</section>
"""
CSS = """
:host{font-family:var(--st-font,system-ui,sans-serif);color:var(--st-text-color)}*{box-sizing:border-box}
section{padding:4px 0 12px}label{display:block;font-size:16px;font-weight:600;margin-bottom:10px}
.input-wrap{display:flex;align-items:center;gap:12px;background:var(--st-secondary-background-color);border:1px solid color-mix(in srgb,currentColor 20%,transparent);border-radius:5px;padding:4px 12px}
.input-wrap:focus-within{outline:2px solid var(--st-primary-color);outline-offset:1px}.input-wrap>span{font-size:24px;opacity:.65}
input{min-width:0;width:100%;border:0;outline:0;background:transparent;color:inherit;padding:10px 0;font:inherit}input::placeholder{color:inherit;opacity:.5}kbd{opacity:.6;font-size:12px}
#status{font-size:12px;opacity:.7;min-height:18px;margin:8px 0}
button{font:inherit;cursor:pointer;color:inherit}
.results{display:grid;gap:8px;max-height:430px;overflow-y:auto;padding:2px}.result{border:1px solid color-mix(in srgb,currentColor 20%,transparent);background:var(--st-background-color);border-radius:5px;padding:14px}
.head{display:flex;gap:10px;align-items:flex-start}.monogram{background:var(--st-secondary-background-color);border-radius:4px;min-width:34px;height:34px;display:grid;place-items:center;font-weight:600;font-size:12px}
h3{font-size:14px;line-height:1.45;font-weight:600;margin:0 0 5px}.meta{opacity:.7;font-size:11px;display:flex;flex-wrap:wrap;gap:8px}.badge{background:var(--st-secondary-background-color);padding:1px 6px;border-radius:3px;font-weight:600}
.listings{display:flex;gap:7px;flex-wrap:wrap;margin-top:10px}.listing{border:1px solid color-mix(in srgb,currentColor 20%,transparent);background:var(--st-secondary-background-color);border-radius:4px;padding:8px 10px;text-align:left;font-size:12px}
.sources{margin:12px 0 0;font-weight:600;font-size:13px}.listing strong{color:var(--st-primary-color)}.listing span{opacity:.7;padding-left:7px;font-size:11px}.listing:hover,.listing:focus-visible{border-color:var(--st-primary-color);outline:2px solid var(--st-primary-color);outline-offset:1px}
.suggested{margin-top:10px;display:inline-grid;gap:3px}
.suggested span{padding-left:0}.listing.selected{border-color:var(--st-primary-color)}@media(max-width:600px){.result{padding:12px}.listing{width:100%}.input-wrap{padding:2px 10px}}
"""
COMPACT_CSS = """
section{padding:0;min-width:min(380px,70vw)}label{font-size:14px;margin-bottom:6px}
.input-wrap{padding:2px 8px}.input-wrap>span{font-size:20px}input{padding:6px 0;font-size:14px}
#status:empty{display:none}.results{gap:4px;max-height:200px}
.compact-listing{display:grid;gap:3px;width:100%;padding:9px 10px;text-align:left;border:1px solid transparent;border-radius:5px;background:transparent}
.compact-listing:hover,.compact-listing:focus-visible{background:var(--st-secondary-background-color);border-color:var(--st-primary-color);outline:none}
.compact-listing[aria-pressed=true]{border-color:var(--st-primary-color)}
.compact-listing strong{font-size:14px}.compact-listing small{font-size:12px;opacity:.7}
"""
JS = """
export default function(component) {
 const {parentElement:root,data,setStateValue,setTriggerValue}=component;
 const input=root.querySelector('input'), results=root.querySelector('.results'), status=root.querySelector('#status');
 const labels=data.labels;
 const inputLabel=root.querySelector('label');
 inputLabel.textContent=labels.search;
 input.placeholder=labels.placeholder;
 root.querySelector('section').setAttribute('aria-label',labels.search);
 results.setAttribute('aria-label',labels.results);
 const normalize=text=>text.normalize('NFKC').trim().replace(/\\s+/g,' ').toLowerCase();
 if(input.dataset.context!==data.context){clearTimeout(input.searchTimer);input.value=data.query||'';input.dataset.context=data.context;if(data.compact)queueMicrotask(()=>input.focus());}
 const publish=()=>{clearTimeout(input.searchTimer);if(input.isConnected&&input.dataset.context===data.context)setStateValue('query',input.value);};
 input.oninput=event=>{clearTimeout(input.searchTimer);results.replaceChildren();status.textContent=input.value.trim().length<2?labels.minimum:labels.searching;if(!event.isComposing)input.searchTimer=setTimeout(publish,400);};
 input.oncompositionend=()=>{clearTimeout(input.searchTimer);input.searchTimer=setTimeout(publish,400);};
 input.onkeydown=event=>{
  if(event.key==='Enter'&&!event.isComposing){event.preventDefault();publish();}
  if(event.key==='ArrowDown'){event.preventDefault();results.querySelector('button')?.focus();}
  if(event.key==='Escape'&&!data.compact){input.value='';results.replaceChildren();publish();}
 };
 const element=(tag,text,cls)=>{const el=document.createElement(tag);if(text)el.textContent=text;if(cls)el.className=cls;return el;};
 // Suppress responses for an older query while the user is still typing.
 if(normalize(input.value)!==normalize(data.query||''))return;
 status.textContent=data.message;results.replaceChildren();
 if(data.compact){
  const add=(ticker,title,meta,receipt)=>{
   const button=element('button','','compact-listing');button.type='button';
   button.setAttribute('aria-label',ticker?labels.select+' '+[title,meta].filter(Boolean).join(' · '):title);
   button.setAttribute('aria-pressed',String(data.selected===ticker));
   button.appendChild(element('strong',title));if(meta)button.appendChild(element('small',meta));
   button.onclick=()=>{if(normalize(input.value)===normalize(data.query))setTriggerValue('selected',{ticker,query:data.query,receipt});};
   results.appendChild(button);
  };
  for(const group of data.groups)for(const listing of group.listings){
   add(listing.ticker,listing.ticker+' · '+group.name,[listing.currency,listing.exchange,group.isin].filter(Boolean).join(' · '),listing.receipt);
  }
  if(data.allowClear)add('',labels.clear,'',data.context);
  results.onkeydown=event=>{
   const buttons=Array.from(results.querySelectorAll('button')),index=buttons.indexOf(root.activeElement);
   if(event.key==='ArrowDown'){event.preventDefault();buttons[Math.min(index+1,buttons.length-1)]?.focus();}
   if(event.key==='ArrowUp'){event.preventDefault();if(index<=0)input.focus();else buttons[index-1]?.focus();}
  };
  return;
 }
 const priceButton=(group,listing,suggested)=>{
  const button=element('button','','listing');
  button.type='button';
  button.classList.toggle('selected',data.selected===listing.ticker);
  const currency=listing.currency||labels.noCurrency;
  const exchange=listing.exchange==='Exchange unavailable'?labels.noExchange:listing.exchange;
  const source=[listing.ticker,exchange,currency].join(' · ');
  if(suggested){
   button.classList.add('suggested');
   button.append(element('strong',labels.use),element('span',labels.price+' '+source));
   button.setAttribute('aria-label',labels.use+' · '+group.name+' · '+labels.price+' '+source);
  }else{
   button.append(element('strong',listing.ticker),element('span',[exchange,currency].join(' · ')));
   button.setAttribute('aria-label',listing.action);
  }
  button.onclick=()=>{
   if(normalize(input.value)===normalize(data.query))setTriggerValue('selected',{ticker:listing.ticker,query:data.query,receipt:listing.receipt});
  };
  return button;
 };
 for(const group of data.groups){
  const card=element('article','','result'),head=element('div','','head'),info=element('div'),meta=element('div','','meta');
  head.appendChild(element('div',group.name.split(' ').slice(0,2).map(w=>w[0]).join('').toUpperCase(),'monogram'));
  info.appendChild(element('h3',group.name));meta.appendChild(element('span',labels.kinds[group.kind]||group.kind));
  if(group.ucits)meta.appendChild(element('span','UCITS','badge'));
  if(group.isin)meta.appendChild(element('span',group.isin));
  info.appendChild(meta);head.appendChild(info);card.appendChild(head);
  const suggested=group.listings.find(listing=>listing.ticker===group.suggested_ticker);
  card.appendChild(priceButton(group,suggested,true));
  if(group.listings.length>1){
   card.appendChild(element('p',labels.alternatives+' ('+(group.listings.length-1)+')','sources'));
   const alternatives=element('div','','listings');
   for(const listing of group.listings){
    if(listing!==suggested)alternatives.appendChild(priceButton(group,listing,false));
   }
   card.appendChild(alternatives);
  }
  results.appendChild(card);
 }
 results.onkeydown=event=>{
  const buttons=Array.from(results.querySelectorAll('article button')),index=buttons.indexOf(root.activeElement);
  if(event.key==='ArrowDown'){event.preventDefault();buttons[Math.min(index+1,buttons.length-1)]?.focus();}
  if(event.key==='ArrowUp'){event.preventDefault();if(index<=0)input.focus();else buttons[index-1]?.focus();}
  if(event.key==='Escape')input.focus();
 };
}
"""

def listing_receipt(generation: str, listing) -> str:
    """Distinguish entries even when a ticker or a query is reused."""
    return sha256(repr((generation, listing)).encode()).hexdigest()


def render_search_box(query: str, groups: list[dict], message: str, selected: str = "", *, key: str = SEARCH_KEY,
                      compact: bool = False, allow_clear: bool = False, on_selected_change=None) -> dict | None:
    # Registration is idempotent for identical definitions, and must happen in
    # the current runtime (AppTest and server restarts use separate registries).
    _search_box = st.components.v2.component("listing_picker_search" if compact else "instrument_search",
                                           html=HTML, css=CSS+(COMPACT_CSS if compact else ''), js=JS)
    generation = st.session_state.setdefault(key+"_generation", uuid4().hex)
    labels = dict(search=tr('Search listings') if compact else tr('Find an investment'),
                  placeholder=tr('Name, ticker or ISIN…') if compact else tr('Company, ETF, ticker or ISIN…'),
                  results=tr('Search results'), minimum=tr('Type at least 2 characters to search.'),
                  searching=tr('Searching…'), select=tr('Select'), clear=tr('No price listing'),
                  noCurrency=tr('Currency unavailable'), noExchange=tr('Exchange unavailable'),
                  price=tr('Price source:'), use=tr('Use this investment'), alternatives=tr('Other price sources'),
                  kinds={'Equity': tr('Equity'), 'Crypto': tr('Crypto')})
    result = _search_box(key=key, data={"query": query, "groups": groups, "message": message, "selected": selected, "context": generation,
                                      "compact": compact, "allowClear": allow_clear,
                                      "labels": labels},
                         default={"query": query}, on_query_change=lambda: None, on_selected_change=on_selected_change or (lambda: None))
    return result.get("selected")

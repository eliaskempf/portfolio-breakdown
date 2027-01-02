"""Debounced listing search shared by investment, underlying and import pickers."""

from hashlib import sha256
from uuid import uuid4

import streamlit as st

from portfolio_app.interface.shared.language import tr

SEARCH_KEY = "position_edit_search_box"
HTML = """
<section>
 <label for="query"></label>
 <div class="input-wrap">
   <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
     <circle cx="10.5" cy="10.5" r="7.5"/><path d="M16 16l5 5"/>
   </svg>
   <input id="query" type="search" autocomplete="off" maxlength="120" aria-describedby="status"/>
 </div>
 <p id="status" role="status" aria-live="polite"></p>
 <div class="results"></div>
</section>
"""
CSS = """
:host{font-family:var(--st-font,system-ui,sans-serif);color:var(--st-text-color)}
*{box-sizing:border-box}
section{container-type:inline-size;--line:color-mix(in srgb,currentColor 14%,transparent);
 --tint:color-mix(in srgb,var(--st-primary-color) 8%,transparent)}
label{display:block;font-size:14px;font-weight:600;margin-bottom:7px}
.input-wrap{display:flex;align-items:center;gap:10px;border:1px solid var(--line);border-radius:8px;
 background:var(--st-secondary-background-color);padding:0 12px}
.input-wrap:focus-within{border-color:var(--st-primary-color);box-shadow:0 0 0 3px var(--tint)}
svg{opacity:.68}
input{min-width:0;width:100%;border:0;outline:0;background:transparent;color:inherit;height:42px;font:inherit;font-size:15px}
input::placeholder{color:inherit;opacity:.62}
#status{font-size:13px;opacity:.8;margin:8px 0 0}#status:empty{display:none}
.results{overflow:auto;overscroll-behavior:contain;max-height:clamp(182px,36dvh,370px);scroll-padding-top:34px}
.results:not(:empty){border-radius:8px;border:1px solid var(--line);margin-top:8px}
.results-heading{position:sticky;top:0;z-index:1;background:var(--st-secondary-background-color);
 font-size:12px;font-weight:600;padding:7px 14px;letter-spacing:.02em}
article+article{border-top:1px solid var(--line)}
button,summary{font:inherit;cursor:pointer;color:inherit}
button{display:grid;grid-template-columns:104px minmax(0,1fr) auto 14px;align-items:center;gap:14px;
 width:100%;text-align:left;background:transparent;font-size:14px;border:0;padding:11px 14px;overflow-wrap:anywhere}
button::after{content:"";width:6px;height:6px;transform:rotate(45deg);border:solid currentColor;
 border-width:1.5px 1.5px 0 0;opacity:.55}
button:hover,summary:hover,button[aria-pressed=true],button:focus-visible,summary:focus-visible{background:var(--tint)}
button:focus-visible,summary:focus-visible{outline:2px solid var(--st-primary-color);outline-offset:-2px}
strong{justify-self:start;color:var(--st-primary-color);background:var(--tint);padding:4px 8px;
 border-radius:5px;font-weight:650;font-size:13px;letter-spacing:.02em}
.name{font-weight:550;line-height:1.35}
small,.venue,summary{font-size:12px;font-weight:400;opacity:.8}
small{display:block;margin-top:3px}
summary{padding:5px 14px 9px 132px}
details button{padding-left:30px;border-top:1px solid var(--line)}
@container(max-width:600px){
 button,details button{grid-template-columns:80px minmax(0,1fr) 10px;gap:3px 8px;padding:10px}
 button::after{grid-column:3;grid-row:1}
 .venue{grid-column:2}
 summary{padding-left:98px}
 strong{padding:3px 5px}
}
"""
COMPACT_CSS = """
section{min-width:min(380px,70vw)}
input{height:34px;font-size:14px}
.results{max-height:200px;scroll-padding-top:0}
.results:not(:empty){border:0;margin:4px 0 0}
button{display:block;padding:9px 10px;border-radius:5px}
button::after{display:none}
strong{color:inherit;background:transparent;padding:0;font-size:14px}
"""

JS = r"""
export default function({parentElement:root,data,setStateValue,setTriggerValue}) {
 const input=root.querySelector('input'), results=root.querySelector('.results'), status=root.querySelector('#status');
 root.querySelector('label').textContent=data.label;
 input.placeholder=data.placeholder;
 const normalize=text=>text.normalize('NFKC').trim().replace(/\s+/g,' ').toLowerCase();
 if(input.dataset.context!==data.context){
   clearTimeout(input.searchTimer);input.value=data.query||'';input.dataset.context=data.context;
   if(data.compact||data.underlying)queueMicrotask(()=>input.focus());
 }
 const publish=()=>{
   clearTimeout(input.searchTimer);
   if(input.isConnected&&input.dataset.context===data.context)setStateValue('query',input.value);
 };
 input.oninput=event=>{
   clearTimeout(input.searchTimer);
   // Returning to the last query before the debounce expires produces no
   // Streamlit change event. Restore its results locally in that case.
   syncResults();
   if(!event.isComposing)input.searchTimer=setTimeout(publish,300);
 };
 input.oncompositionend=()=>{clearTimeout(input.searchTimer);input.searchTimer=setTimeout(publish,300);};
 input.onkeydown=event=>{
   if(event.isComposing)return;
   if(event.key==='Enter'){event.preventDefault();publish();}
   if(event.key==='ArrowDown'&&!results.hidden){event.preventDefault();results.querySelector('button')?.focus();}
   if(event.key==='Escape'&&!data.compact&&input.value){
     event.stopPropagation();event.preventDefault();input.value='';syncResults();publish();
   }
 };
 const element=(tag,text,cls)=>{const el=document.createElement(tag);if(text)el.textContent=text;if(cls)el.className=cls;return el;};
 function syncResults(){
   const current=normalize(input.value)===normalize(data.query||'');
   results.hidden=!current;
   status.textContent=current?data.message:(input.value.trim()?data.searching:'');
 }
 // Keep the latest response available while a different query is pending.
 syncResults();
 results.replaceChildren();
 if(data.resultsLabel&&data.groups.length)results.appendChild(element('div',data.resultsLabel,'results-heading'));
 const join=items=>items.filter(Boolean).join(' · ');
 const row=(group,listing,alternative=false)=>{
   const {ticker,exchange,currency}=listing;
   const button=element('button');button.type='button';
   button.setAttribute('aria-pressed',String(Boolean(ticker)&&data.selected===ticker));
   const title=join([ticker,group.name]);
   const meta=join([currency,exchange,group.isin,listing.held]);
   if(data.compact){
     button.appendChild(element('strong',title));
     if(meta)button.appendChild(element('small',meta));
   }else{
     const name=element('div',group.name,'name');
     const detail=join([listing.held,ticker?group.kind:'',group.ucits?'UCITS':'',group.isin]);
     if(detail)name.appendChild(element('small',detail));
     button.append(element('strong',ticker||group.kind),name,element('span',join([exchange,currency]),'venue'));
   }
   let label=join([data.select+' '+title,meta]);
   if(!ticker&&!listing.savedId)label=group.name;
   else if(alternative)label=join([data.select+' '+ticker+' '+data.on+' '+exchange,currency]);
   button.setAttribute('aria-label',label);
   button.onclick=()=>{
     if(normalize(input.value)===normalize(data.query))setTriggerValue('selected',{ticker,query:data.query,receipt:listing.receipt,...(listing.savedId?{savedId:listing.savedId}:{})});
   };
   return button;
 };
 for(const group of data.groups){
   if(data.compact||data.underlying){
     for(const listing of group.listings){
       const item=element('article');item.appendChild(row(group,listing));results.appendChild(item);
     }
     continue;
   }
   const item=element('article');
   const suggested=group.listings.find(listing=>listing.ticker===group.suggested_ticker);
   item.appendChild(row(group,suggested));
   if(group.listings.length>1){
     const chooser=element('details');
     chooser.appendChild(element('summary',data.more+' ('+(group.listings.length-1)+')'));
     for(const listing of group.listings)if(listing!==suggested)chooser.appendChild(row(group,listing,true));
     item.appendChild(chooser);
   }
   results.appendChild(item);
 }
 if(data.allowClear)results.appendChild(row({name:data.clear},{ticker:'',receipt:data.context}));
 results.onkeydown=event=>{
   const buttons=Array.from(results.querySelectorAll('article > button,summary,details[open] button,:scope > button'));
   const index=buttons.indexOf(root.activeElement);
   if(event.key==='ArrowDown'){event.preventDefault();buttons[Math.min(index+1,buttons.length-1)]?.focus();}
   if(event.key==='ArrowUp'){event.preventDefault();if(index<=0)input.focus();else buttons[index-1]?.focus();}
   if(event.key==='Escape'&&!data.compact){event.stopPropagation();input.focus();}
 };
}
"""

def listing_receipt(generation: str, listing) -> str:
    """Distinguish entries even when a ticker or a query is reused."""
    return sha256(repr((generation, listing)).encode()).hexdigest()


def render_search_box(query: str, groups: list[dict], message: str, selected: str = "", *, key: str = SEARCH_KEY,
                      compact: bool = False, allow_clear: bool = False, underlying: bool = False,
                      on_selected_change=None) -> dict | None:
    # Register per runtime (AppTest and server restarts use separate registries).
    search_box = st.components.v2.component("listing_picker_search" if compact else "instrument_search",
                                           html=HTML, css=CSS+(COMPACT_CSS if compact else ''), js=JS)
    generation = st.session_state.setdefault(key+"_generation", uuid4().hex)
    label = tr('Underlying') if underlying else tr('Search listings') if compact else tr('Find an investment')
    data = dict(query=query, groups=groups, message=message, selected=selected, context=generation,
                compact=compact, underlying=underlying, allowClear=allow_clear, label=label,
                resultsLabel='' if compact else tr('Search results'), placeholder=tr('Name, ticker or ISIN…'),
                searching=tr('Searching…'), more=tr('Other price sources'), clear=tr('No price listing'),
                select=tr('Select'), on=tr('on'))
    result = search_box(key=key, data=data, default={"query": query}, on_query_change=lambda: None,
                        on_selected_change=on_selected_change or (lambda: None))
    return result.get("selected")

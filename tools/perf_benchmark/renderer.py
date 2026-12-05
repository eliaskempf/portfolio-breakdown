"""Identical frame sampling in WebView2, Qt, WKWebView and the browser."""
import hashlib
import json
import subprocess
import sys
import time

CONTEXT = """const w = document.querySelector('iframe#portfolio-app')?.contentWindow || window;
const d = w.document;
const visible = e => e?.getBoundingClientRect().width > 0 && !e.closest('[data-stale=true]');
const history = () => [...d.querySelectorAll('.js-plotly-plot')].find(e =>
    e.data?.some(t => t.name === 'Value') && e.querySelector('.scatterlayer .js-line'));
const running = () => d.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') !== 'notRunning';
const allocation = () => d.querySelector('.st-key-overview_allocation .js-plotly-plot .main-svg path.surface');
const exception = () => !!d.querySelector('[data-testid=stException]');
"""


def wait(read, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = read()
        if value:
            return value
        time.sleep(.05)
    raise TimeoutError('Timed out waiting for the benchmark window')


def event_count(trial):
    # Both the native window and external Chromium driver see this trial's server log.
    return (trial / 'server.jsonl').read_bytes().count(b'\n')


def interact(evaluate, command, control, *, missing_costs=False):
    first_event = event_count(control)
    dispatched = time.monotonic_ns() / 1e6
    comparison = ('''const captions = d.querySelectorAll('.st-key-tour_performance [data-testid=stCaptionContainer]');
        return [...captions].some(e => visible(e) && e.textContent.includes('Gain unavailable'));''' if missing_costs else
        "return visible(d.querySelector('.st-key-tour_performance .js-plotly-plot .main-svg'));")
    evaluate('(() => {' + CONTEXT + 'const comparisonReady = () => {' + comparison + '}; const label=' + json.dumps(command) + """;
    const control = [...d.querySelectorAll('[role=radio],button')].find(e => visible(e) && e.textContent.trim() === label);
    if (!control) throw Error('Missing control ' + label);
    const start = w.performance.now();
    const previous = history()?.data[0]?.x[0];
    w.benchmarkResult = null;
    control.click();
    let first = null, confirmations = 0;
    function frame() {
        const elapsed = w.performance.now() - start, chart = history();
        const target = label === 'Performance' ? visible(chart) :
            label === 'Allocation' ? visible(allocation()) : visible(chart) && chart.data[0].x[0] !== previous;
        if (target && first === null) first = elapsed;
        const settled = target && !running() && (label !== 'Performance' || comparisonReady());
        confirmations = settled ? confirmations + 1 : 0;
        if (confirmations >= 2) w.benchmarkResult = {chart_ms:first, settled_ms:elapsed};
        else if (exception() || elapsed > 30000) {
            const active = [...d.querySelectorAll('[role=radio][aria-checked=true]')].map(e => e.textContent.trim());
            w.benchmarkResult = {error:'View failed to settle: ' + JSON.stringify({
                label, active, history:!!visible(chart), allocation:!!visible(allocation()), running:running(),
                exception:exception()})};
        }
        else w.requestAnimationFrame(frame);
    }
    w.requestAnimationFrame(frame);
    return true; })()""")
    result = wait(lambda: evaluate('(() => {' + CONTEXT + 'return w.benchmarkResult;})()'))
    if 'error' in result:
        raise RuntimeError(result['error'])
    result.update(event_range=[first_event, event_count(control)], dispatch_ms=dispatched)
    return result


def observe_chart_frames(evaluate):
    evaluate('(() => {' + CONTEXT + """
        const original = history(), closing = original.data[0].y.at(-1), firstDay = original.data[0].x[0];
        let faded = false, last = closing;
        const state = w.benchmarkRefresh = {changes:0, fades:0, replaced:false, preserved:true, delta:0};
        function frame() {
            const chart = history();
            if (chart) {
                if (chart !== original) state.replaced = true;
                const stale = !!chart.closest('[data-stale=true]');
                if (stale && !faded) state.fades++;
                faded = stale;
                const value = chart.data[0].y.at(-1);
                if (value !== last) { state.changes++; last = value; }
                state.delta = value - closing;
                if (chart.data[0].x[0] !== firstDay) state.preserved = false;
            } else {
                state.replaced = true;
            }
            if (!state.done) w.requestAnimationFrame(frame);
        }
        frame(); return true; })()""")


def chart_digest(evaluate):
    series = evaluate('(() => {' + CONTEXT + 'return JSON.stringify(history().data.map(t => [t.name,t.x,Array.from(t.y),t.customdata]));})()')
    return hashlib.sha256(series.encode()).hexdigest()


def await_allocation(evaluate):
    ready = '(!document.querySelector("#portfolio-app") || window.PortfolioSplash?.state === "first-view-rendered")'
    animation_done = None
    def is_ready():
        nonlocal animation_done
        try:
            state = evaluate('(() => {' + CONTEXT + 'return {intro:!!window.BreakdownIntro?.completed, ready:' +
                ready + ' && visible(allocation()) && !running()};})()')
            if state['intro'] and animation_done is None:
                animation_done = time.time()
            return state['ready']
        except Exception:
            return False  # The native startup document is replaced on Qt and Cocoa.
    wait(is_ready, timeout=100)
    return time.time(), animation_done


def exercise_cash_history(evaluate, trial, *, long_history=False):
    ready_at, _ = await_allocation(evaluate)
    actions = []
    for control in ('Performance', '3M', 'All', '1Y') if long_history else ('Performance', '3M', '1Y'):
        period = '1Y' if control == 'Performance' else control
        action = interact(evaluate, control, trial)
        points = evaluate('(() => {' + CONTEXT + """
            const trace = history().data.find(t => t.name === 'Value');
            return trace.x.map((date, i) => [date, trace.y[i]]);
        })()""")
        actions.append(dict(period=period, points=points, digest=chart_digest(evaluate), **action))
    return dict(ready_at=ready_at, actions=actions)


def exercise_correction(evaluate, trial):
    ready_at, _ = await_allocation(evaluate)
    interact(evaluate, 'Performance', trial)
    def read(script):
        return evaluate('(() => {' + CONTEXT + script + '})()')

    wait(lambda: read("""
        const control = [...d.querySelectorAll('summary')].find(e => visible(e) && e.textContent.includes('Correct market data'));
        if (!control) return false;
        control.click(); return true;
    """))
    selector = "const box = d.querySelector('[class*=data_action] [role=combobox]');"
    button = "const save = [...d.querySelectorAll('button')].find(e => visible(e) && e.textContent.trim() === 'Replace saved value');"
    wait(lambda: read(selector + "return visible(box) && !running();"))
    if not read(button + 'return !!save;'):
        read(selector + """box.focus();
            box.dispatchEvent(new w.KeyboardEvent('keydown', {key:'ArrowDown', code:'ArrowDown', bubbles:true})); return true;""")
        wait(lambda: read("""const option = [...d.querySelectorAll('[role=option]')].find(e => visible(e) && e.textContent.trim() === 'Correct a price');
            if (!option) return false;
            option.click(); return true;"""))
    wait(lambda: read(button + """
        const input = d.querySelector('input[aria-label^="Price ("]');
        return !!save && visible(input) && input.value === '237.12345' && !running();
    """))
    read(button + """
        if (!save) throw Error('Correction button disappeared');
        w.correctionStart = w.performance.now();
        save.click(); return true;
    """)
    def settled():
        state = read("""
            if (exception()) return {error:d.querySelector('[data-testid=stException]').textContent};
            const saved = [...d.querySelectorAll('[data-testid=stCaptionContainer]')].some(e =>
                visible(e) && e.textContent.includes('Saved:') && e.textContent.includes('237.12'));
            return saved && !running() ? {ms:w.performance.now() - w.correctionStart} : null;
        """)
        if state and 'error' in state:
            raise RuntimeError(state['error'])
        return state
    duration = wait(settled, timeout=120)['ms']
    return dict(ready_at=ready_at, settled_ms=duration, digest=chart_digest(evaluate))


def exercise_purchase_fx(evaluate, trial):
    ready_at, _ = await_allocation(evaluate)
    wait(lambda: (trial / 'fx-pending').exists())
    first = interact(evaluate, 'Performance', trial, missing_costs=True)
    before = chart_digest(evaluate)
    observe_chart_frames(evaluate)
    start = time.perf_counter()
    publication_start = event_count(trial)
    (trial / 'release-fx').touch()
    wait(lambda: (trial / 'fx-published').exists(), timeout=120)
    wait(lambda: evaluate('(() => {' + CONTEXT + 'return visible(history()) && !running() && !exception();})()'))
    publication_ms = (time.perf_counter() - start) * 1000
    time.sleep(5)  # Include two idle status polls after the completed valuation.
    state = evaluate('(() => {' + CONTEXT + """
        const chart = history(), value = chart?.data.find(t => t.name === 'Value');
        w.benchmarkRefresh.done = true;
        return {refresh:w.benchmarkRefresh, visible:!!visible(chart) && !running() && !exception(),
                points:value?.x.length, closing:value?.y.at(-1), end:value?.x.at(-1)};
    })()""")
    if not state['visible'] or chart_digest(evaluate) != before:
        raise AssertionError(f'Purchase-cost publication disturbed the historical series: {state}')
    return dict(ready_at=ready_at, first=first, digest=before, publication_start=publication_start,
                publication_ms=publication_ms, **state)


def exercise(evaluate, control, scenario, *, persistent):
    ready_at, animation_done = await_allocation(evaluate)
    background = {}
    if scenario == 'quote-pending':
        from portfolio_app.interface.shared.money import format_money
        quote = json.loads((control.parent / 'quote-check.json').read_bytes())
        read_total = '(() => {' + CONTEXT + """
            const metric = d.querySelector('.st-key-overview_value [data-testid=stMetricValue]');
            return visible(metric) && metric.textContent.trim();
        })()"""
        requests = quote['requests']
        wait(lambda: all((control / f'quote-pending-{i}').exists() for i in range(len(requests))))
        def release_quote(index):
            (control / f'release-quote-{index}').touch()
            wait(lambda: (control / f'quote-fetched-{index}').exists())
        def saved_quotes_match(field):
            path = control.parent / 'synthetic' / '.cache' / 'prices.json'
            saved = json.loads(path.read_bytes())
            return all(saved[r['key']]['quote']['price'] == r[field] for r in requests)
        initial = format_money(quote['initial_total'], quote['currency'])
        if wait(lambda: evaluate(read_total)) != initial:
            raise AssertionError(f'Expected cached portfolio value {initial}')
        background['start_event'] = event_count(control)
        release_quote(0)
    first = interact(evaluate, 'Performance', control)
    wait(lambda: (control / 'pending').exists())
    if scenario == 'quote-pending':
        interact(evaluate, 'Allocation', control)
        displayed = wait(lambda: evaluate(read_total))
        if displayed != initial:
            raise AssertionError(f'Navigation displayed {displayed} while the complete cached total was {initial}')
        release_quote(2)
        interact(evaluate, 'Performance', control)
    period = interact(evaluate, '3M', control)
    if (control / 'completed').exists():
        raise AssertionError('The date range must be usable during the blocked download')
    observe_chart_frames(evaluate)
    if scenario.startswith('etf-'):
        bell = CONTEXT + """
            const bell = [...d.querySelectorAll('.st-key-header_notifications [data-testid=stPopoverButton]')]
                .find(button => button.textContent.includes('Notifications'));
            if (!bell) throw Error('Notification bell is missing');
        """
        def bell_action(js):
            return evaluate('(() => {' + bell + js + '})()')
        def read_badge():
            return bell_action('return Number(w.getComputedStyle(bell,"::after").content.replace(/"/g,"")) || 0;')
        opened = scenario == 'etf-open-failed'
        wait(lambda: (control / 'etf-pending').exists())
        background['badge_before'] = read_badge()
        expected = 'failed' if scenario.endswith('-failed') else 'checked'
        status_path = control.parent / 'synthetic' / '.cache' / 'etf-refresh' / 'status.json'
        background['start_event'] = event_count(control)
        if opened:
            bell_action('bell.click(); return true;')
            wait(lambda: bell_action('return d.body.innerText.includes("Discovering and updating ETF holdings");'))
            if read_badge():
                raise AssertionError('Opening Notifications did not mark the displayed notices read')
        (control / 'release-etf').touch()
        wait(lambda: json.loads(status_path.read_bytes()).get('ZZF000000000', {}).get('status') == expected)
        if opened:
            wait(lambda: bell_action('return d.body.innerText.includes("1 refresh(es) failed; saved data retained")'
                                     ' && !d.body.innerText.includes("Discovering and updating ETF holdings");'))
            bell_action('bell.click(); return true;')
            wait(lambda: bell_action('return !d.body.innerText.includes("Review ETF sources");'))
        elif expected == 'failed':
            wait(lambda: read_badge() == background['badge_before'] + 1)
        # Observe ETF completion on its own before releasing historical prices.
        time.sleep(4.5)
        background['badge_after'] = read_badge()
        expected_badge = 0 if opened else background['badge_before'] + int(expected == 'failed')
        if background['badge_after'] != expected_badge:
            raise AssertionError(f'Incorrect ETF unread badge: {background}')
    refresh_started = time.perf_counter()
    (control / 'release').touch()
    wait(lambda: (control / 'completed').exists())
    held = 0
    if persistent and scenario == 'changed':
        wait(lambda: (control / 'recalculating').exists(), timeout=30)
        if not (control / 'contended').exists():
            raise AssertionError('Background preparation did not retry the busy queue')
        before = time.perf_counter()
        try:
            time.sleep(.4)
            stable = evaluate('(() => {' + CONTEXT + 'const s=w.benchmarkRefresh; return visible(history()) && !s.replaced && !s.fades && s.changes===0;})()')
            if not stable:
                raise AssertionError('Last complete chart disappeared during recalculation')
        finally:
            (control / 'finish-calc').touch()
            held = time.perf_counter() - before
    wait(lambda: evaluate('(() => {' + CONTEXT + """
        return !exception() && !running() && !d.body.innerText.includes('Loading historical prices and FX');
    })()"""))
    if scenario == 'changed':
        wait(lambda: evaluate('(() => {' + CONTEXT + 'return w.benchmarkRefresh?.delta === 25 && !running();})()'))
    refresh_ms = (time.perf_counter() - refresh_started - held) * 1000
    time.sleep(5)  # Observe more than two status-timer periods after completion.
    refresh = evaluate('(() => {' + CONTEXT + 'w.benchmarkRefresh.done=true; return w.benchmarkRefresh;})()')
    if not refresh['preserved'] or refresh['changes'] != int(scenario == 'changed') or refresh['delta'] != (25 if scenario == 'changed' else 0):
        raise AssertionError(f'Unexpected refresh result {refresh}')
    if scenario != 'changed' and (refresh['fades'] or refresh['replaced']):
        raise AssertionError(f'Unchanged refresh disturbed chart {refresh}')
    if scenario.startswith('etf-'):
        background['end_event'] = event_count(control)
    digest = chart_digest(evaluate)
    interact(evaluate, '1Y', control)
    warm = []
    for index in range(5):
        allocation = interact(evaluate, 'Allocation', control)
        if index == 0 and scenario.endswith('-failed'):
            background['post_notice_navigation'] = allocation
        warm.append(interact(evaluate, 'Performance', control))
    interact(evaluate, 'Allocation', control)  # Restore saved view for the next real process.
    if scenario == 'quote-pending':
        if wait(lambda: evaluate(read_total)) != initial:
            raise AssertionError('Cached value changed during navigation')
        background['end_event'] = event_count(control)
        for label in ('Positions', 'Overview'):
            tab = ('(() => {' + CONTEXT + 'const label = ' + json.dumps(label) +
                   '; const tab = [...d.querySelectorAll("[role=tab]")].find(t => t.textContent.trim() === label);')
            evaluate(tab + 'tab.click(); return true;})()')
            target = "d.querySelector('.st-key-tour_position_list')" if label == 'Positions' else 'allocation()'
            wait(lambda: evaluate(tab + "return tab?.getAttribute('aria-selected') === 'true' && visible(" +
                                  target + ") && !running() && !exception();})()"))
        if wait(lambda: evaluate(read_total)) != initial:
            raise AssertionError('Switching tabs exposed a partially updated portfolio')
        if not saved_quotes_match('initial'):
            raise AssertionError('A relaunch would load a partial quote refresh')
        background['publication_start_event'] = event_count(control)
        release_quote(1)
        corrected = format_money(quote['corrected_total'], quote['currency'])
        wait(lambda: evaluate(read_total) == corrected and evaluate('(() => {' + CONTEXT + 'return !running();})()'))
        if not saved_quotes_match('corrected'):
            raise AssertionError('The completed portfolio refresh was missing from the installed cache')
        background.update(initial_total=initial, corrected_total=corrected)
    return dict(digest=digest, ready_at=ready_at, post_intro_ms=(ready_at-animation_done)*1000 if animation_done else None,
                refresh_ms=refresh_ms, first=first, range_3m=period, warm=warm, refresh=refresh, **background)


def exercise_fundamentals(evaluate, trial, variant):
    def read(js):
        return evaluate('(() => {' + CONTEXT + js + '})()')

    first_event = event_count(trial)
    read("""
        const button = [...d.querySelectorAll('[role=radio],button')].find(e =>
            visible(e) && e.textContent.trim() === 'Analytics');
        const start = w.performance.now();
        w.fundamentalVisit = null;
        w.fundamentalValues = [];
        button.click();
        let drawn = null;
        function frame() {
            const elapsed = w.performance.now() - start;
            const metric = [...d.querySelectorAll('[data-testid=stMetric]')].find(e =>
                e.querySelector('[data-testid=stMetricLabel]')?.textContent.trim() === 'Direct-stock P/E');
            const value = metric?.querySelector('[data-testid=stMetricValue]')?.textContent.trim();
            if (visible(metric) && value && value !== w.fundamentalValues.at(-1)) {
                w.fundamentalValues.push(value);
                if (drawn === null) drawn = elapsed;
            }
            if (value === '20.00' && !running()) {
                const detail = [...d.querySelectorAll('[data-testid=stExpander]')].find(section =>
                    section.querySelector('summary')?.textContent.includes('Underlying company exposure'));
                if (!detail) {
                    if (elapsed > 60000) w.fundamentalVisit = {error:'Missing company detail'};
                    else w.requestAnimationFrame(frame);
                    return;
                }
                w.fundamentalVisit = {metric_ms:drawn, refreshed_ms:elapsed, values:w.fundamentalValues,
                    closed_company_grids:detail.querySelectorAll('[data-testid=stDataFrame]').length};
            } else if (elapsed > 60000 || exception()) w.fundamentalVisit = {error:'Fundamentals did not settle'};
            else w.requestAnimationFrame(frame);
        }
        w.requestAnimationFrame(frame); return true;
    """)
    if variant == 'candidate':
        try:
            wait(lambda: (trial / 'fundamental-waiting').exists())
            wait(lambda: read("return w.fundamentalValues?.includes('10.00');"))
            # A foreground rerender on each completed listing would publish a partial multiple.
            time.sleep(.7)
            if read('return w.fundamentalValues;') != ['10.00']:
                raise AssertionError('Analytics changed the cached multiple before the last listing completed')
        finally:
            (trial / 'release-fundamentals').touch()
    result = wait(lambda: read('return w.fundamentalVisit;'), timeout=65)
    result['event_range'] = [first_event, event_count(trial)]
    if 'error' in result:
        raise RuntimeError(result['error'])
    expected = ['10.00', '20.00'] if variant == 'candidate' else ['20.00']
    if result['values'] != expected:
        raise AssertionError(f"Unexpected displayed fundamentals: {result['values']}")
    if variant == 'candidate' and result['closed_company_grids']:
        raise AssertionError('Closed Analytics detail mounted company grids')
    return result


def exposure_dimension_visit(read, name):
    """Measure selection to painted chart and populated financial table."""
    wait(lambda: read("""
        const input = d.querySelector('.st-key-exposure_group [role=combobox]');
        if (!visible(input)) return false;
        input.focus();
        input.dispatchEvent(new w.KeyboardEvent('keydown', {key:'ArrowDown', code:'ArrowDown', bubbles:true}));
        return true;"""))
    wait(lambda: read("const name = " + json.dumps(name) + """;
        const option = [...d.querySelectorAll('[role=option]')].find(e => visible(e) && e.textContent.trim() === name);
        if (!option) return false;
        const start = w.performance.now();
        w.dimensionVisit = null;
        option.click();
        let drawn = null;
        function frame() {
            const area = d.querySelector('.st-key-exposure_theme_results');
            const plot = area?.querySelector('.js-plotly-plot');
            const trace = plot?._fullData?.[0], accounts = name === 'Account';
            const painted = visible(plot) && (accounts ?
                trace?.labels?.includes('Invented account 1') && plot.querySelector('path.surface') :
                trace?.type === 'bar' && plot.querySelector('.barlayer .point path'));
            const elapsed = w.performance.now() - start;
            if (painted && drawn === null) drawn = elapsed;
            const grid = area?.querySelector('canvas table[role=grid]');
            const rows = Number(grid?.getAttribute('aria-rowcount')) - 1;
            if (painted && !running() && (accounts ? rows === 4 : rows > 300) && grid.querySelector('[role=gridcell]')) {
                w.dimensionVisit = {name, chart_ms:drawn, settled_ms:elapsed, rows,
                    sample:accounts ? [Array.from(trace.labels), Array.from(trace.values)] :
                        [Array.from(trace.customdata), Array.from(trace.x)]};
            } else if (exception() || elapsed > 60000) w.dimensionVisit = {error:name + ' results did not settle'};
            else w.requestAnimationFrame(frame);
        }
        w.requestAnimationFrame(frame); return true;"""))
    result = wait(lambda: read("return w.dimensionVisit;"), timeout=65)
    if 'error' in result:
        raise RuntimeError(result['error'])
    return result


def measure_main_tabs(read, trial):
    """Measure a populated first frame and settled content after leaving a ready view."""
    visits = []
    for name in ('Positions', 'Rebalance', 'Overview') * 2:
        first_event = event_count(trial)
        read("const name = " + json.dumps(name) + """; const button = tab(name);
            w.tabVisit = null;
            const start = w.performance.now();
            button.click();
            let first = null;
            function frame() {
                const elapsed = w.performance.now() - start;
                const positions = name === 'Positions' && findTable('.st-key-tour_position_list', 'Positions');
                const rows = positions?.tBodies?.[0]?.querySelectorAll('tr[data-position-id]');
                const amount = d.querySelector('.st-key-planning_amount input');
                const calculate = d.querySelector('.st-key-planning_calculate button');
                const chart = d.querySelector('.st-key-overview_allocation .js-plotly-plot');
                const ready = tab(name)?.getAttribute('aria-selected') === 'true' && (
                    name === 'Positions' ? rows?.length === 120 :
                    name === 'Rebalance' ? visible(calculate) && visible(amount) : visible(allocation()));
                if (ready && first === null) first = elapsed;
                if (ready && !running()) {
                    const sample = name === 'Positions' ? Array.from(rows, row => [row.dataset.positionId, row.innerText]) :
                        name === 'Rebalance' ? [amount.value, calculate.innerText] :
                        [Array.from(chart.data[0].labels), Array.from(chart.data[0].values)];
                    w.tabVisit = {name, paint_ms:first, settled_ms:elapsed, sample};
                } else if (exception() || elapsed > 30000) w.tabVisit = {error:name + ' did not finish rendering'};
                else w.requestAnimationFrame(frame);
            }
            w.requestAnimationFrame(frame); return true;""")
        result = wait(lambda: read('return w.tabVisit;'))
        if 'error' in result:
            raise RuntimeError(result['error'])
        result['event_range'] = [first_event, event_count(trial)]
        visits.append(result)
    return visits


TABLE_CONTEXT = CONTEXT + """
        const tab = name => [...d.querySelectorAll('[role=tab]')].find(t => t.textContent.trim() === name);
        const findTable = (container, name) => {
            const host = d.querySelector(container + ' .stBidiComponent');
            if (!visible(host)) return null;
            const selector = 'table[aria-label="' + name + '"]';
            return host.querySelector(selector) || [host,...host.querySelectorAll('*')]
                .map(e=>e.shadowRoot?.querySelector(selector)).find(Boolean);
        };
"""


def market_chart_failure(trial, start_event, action):
    lines = (trial / 'server.jsonl').read_bytes().split(b'\n')[start_event:-1]
    events = [json.loads(line) for line in lines]
    detail = dict(**action, server_events=events)
    (trial / 'market-chart-failure.json').write_text(json.dumps(detail), encoding='utf-8')
    return RuntimeError(f"{action['error']}: {json.dumps(action['state'])}")


def exercise_market_chart(evaluate, trial):
    """Click through saved price ranges and verify every plotted trading date and close."""
    fixture = json.loads((trial / 'market-chart.json').read_text())
    context = TABLE_CONTEXT + """
        const dialog = () => d.querySelector('[role=dialog]');
        const option = (group, label) => [...(dialog()?.querySelectorAll('[aria-label="'+group+'"] [role=radio]') ?? [])]
            .find(e => visible(e) && e.textContent.trim() === label);
        const plotSelector = '.st-key-position_history_Price .js-plotly-plot';
        const chart = () => dialog()?.querySelector(plotSelector);
    """
    def read(js):
        return evaluate('(() => {' + context + js + '})()')
    def ready():
        try:
            return read("return visible(allocation()) && visible(tab('Positions')) && !running();")
        except Exception:
            return False  # The desktop startup document can be replaced.
    wait(ready, timeout=100)
    ready_at = time.time()
    read("tab('Positions').click(); return true;")
    wait(lambda: read("const position = " + json.dumps(fixture['position']) + """;
        const row = findTable('.st-key-tour_position_list','Positions')?.querySelector('tr[data-position-id="'+CSS.escape(position)+'"]');
        if (!row || running()) return false;
        row.cells[0].click(); return true;"""))
    wait(lambda: read("return !!option('History type','Price') && !running();"))
    actions = []
    for index, label in enumerate(('1Y', 'Max', '5Y', 'Max', '5Y', 'Max')):
        total = fixture['ranges']['Max']
        start = total - fixture['ranges'][label]
        omissions = [i for i in fixture['missing_fx'] if i >= start]
        config = dict(visit=index+1, label=label, points=total-start-len(omissions), first=index == 0,
                      end=fixture['end'], total=total, start=start, omissions=omissions)
        start_event = event_count(trial)
        read("const c = " + json.dumps(config) + """;
            const button = c.first ? option('History type','Price') : option('Period',c.label);
            if (!button || button.getAttribute('aria-checked') === 'true') throw Error('Expected a new chart selection');
            w.marketChartVisit = null;
            const start = w.performance.now();
            button.click();
            let paint = null, quiet = 0, sawRunning = false;
            function frame() {
                const plot = chart();
                const trace = plot?.data?.[0];
                const line = plot?.querySelector('.scatterlayer path.js-line');
                const elapsed = w.performance.now() - start;
                const firstStep = c.start * .0001;
                const displayed = visible(plot) && plot.data.length === 1 && trace?.x?.length === c.points && trace.y?.length === c.points &&
                    plot.calcdata?.[0]?.length === c.points && line?.getAttribute('d') &&
                    plot.layout?.yaxis?.tickprefix === '€' && trace.x[c.points-1] === c.end+'T00:00:00' &&
                    Math.abs(trace.y[0] - (100+firstStep)*(.8+firstStep)) <= 1e-9;
                if (displayed && paint === null) paint = elapsed;
                const activeRun = running();
                sawRunning ||= activeRun;
                quiet = displayed && !activeRun ? quiet+1 : 0;
                if (quiet >= 2) {
                    const last = new Date(c.end+'T00:00:00Z');
                    let point = c.points-1;
                    for (let i = c.total-1; i >= c.start; i--) {
                        if (!c.omissions.includes(i)) {
                            const day = last.toISOString().slice(0,10) + 'T00:00:00', step = i*.0001;
                            if (trace.x[point] !== day || !Number.isFinite(trace.y[point]) ||
                                Math.abs(trace.y[point] - (100+step)*(.8+step)) > 1e-9) {
                                w.marketChartVisit = {error:'Incorrect converted close or trading date at point '+point}; return;
                            }
                            point--;
                        }
                        do { last.setUTCDate(last.getUTCDate()-1); } while ([0,6].includes(last.getUTCDay()));
                    }
                    w.marketChartVisit = {action:c.first ? 'open-price' : 'select-period', period:c.label,
                        points:c.points, paint_ms:paint, settled_ms:elapsed}; return;
                }
                if (exception() || elapsed > 45000) {
                    const selected = [...(dialog()?.querySelectorAll('[aria-label="Period"] [aria-checked="true"]') ?? [])].find(visible);
                    const plots = [...(dialog()?.querySelectorAll(plotSelector) ?? [])];
                    w.marketChartVisit = {error:'Saved market chart did not settle', state:{
                        visit:c.visit, requested:c.label, selected:selected?.textContent?.trim(), running:activeRun, sawRunning, exception:exception(),
                        plots:plots.map(el => ({visible:visible(el), points:el.data?.[0]?.x?.length})),
                        expectedPoints:c.points, tracePoints:trace?.x?.length, renderedPoints:plot?.calcdata?.[0]?.length,
                        line:!!line?.getAttribute('d'), currency:plot?.layout?.yaxis?.tickprefix,
                        lastDate:trace?.x?.at(-1), stale:!!plot?.closest('[data-stale=true]'), paint
                    }};
                } else w.requestAnimationFrame(frame);
            }
            w.requestAnimationFrame(frame); return true;""")
        action = wait(lambda: read("return w.marketChartVisit;"), timeout=50)
        if 'error' in action:
            raise market_chart_failure(trial, start_event, action)
        action['event_range'] = [start_event, event_count(trial)]
        actions.append(action)
    return dict(ready_at=ready_at, actions=actions)


def exercise_checklist(evaluate, trial):
    """Measure the user's History click from a settled, populated Positions view."""
    context = TABLE_CONTEXT + """
        const table = name => findTable('.st-key-tour_position_list', name);
        const option = name => [...d.querySelectorAll('[aria-label="Position view"] [role=radio]')]
            .find(e => visible(e) && e.textContent.trim() === name);
    """
    def read(js):
        return evaluate('(() => {' + context + js + '})()')

    def ready():
        try:
            return read("return visible(allocation()) && visible(tab('Positions')) && !running();")
        except Exception:
            return False  # The packaged startup document can be replaced during this wait.

    wait(ready, timeout=100)
    ready_at = time.time()
    read("tab('Positions').click(); return true;")
    expected = json.loads((trial / 'checklist-ids.json').read_text())
    actions = []
    for visit in range(3):
        if visit:
            read("option('Holdings').click(); return true;")
        wait(lambda: read("return !!table('Positions')?.querySelector('tbody tr[data-position-id]') && !!option('History') && !running();"))
        first_event = event_count(trial)
        read("const count = " + str(len(expected)) + """; w.checklistVisit = null;
            const start = w.performance.now();
            option('History').click();
            let paint = null;
            function frame() {
                const elapsed = w.performance.now() - start;
                const rows = table('History status')?.querySelectorAll('tbody tr[data-position-id]');
                if (rows?.length === count && option('History')?.getAttribute('aria-checked') === 'true') {
                    if (paint === null) paint = elapsed;
                    if (!running()) {
                        const sample = Array.from(rows, row => [row.dataset.positionId,
                            Array.from(row.cells, cell => [cell.textContent, cell.title])]);
                        w.checklistVisit = {paint_ms:paint, settled_ms:elapsed, sample};
                        return;
                    }
                }
                if (exception() || elapsed > 60000) w.checklistVisit = {error:'History checklist did not populate'};
                else w.requestAnimationFrame(frame);
            }
            w.requestAnimationFrame(frame); return true;""")
        action = wait(lambda: read('return w.checklistVisit;'), timeout=65)
        if 'error' in action:
            raise RuntimeError(action['error'])
        sample = action.pop('sample')
        if sorted(row[0] for row in sample) != sorted(expected):
            raise AssertionError('Checklist omitted or added positions needing attention')
        action['digest'] = hashlib.sha256(json.dumps(sample).encode()).hexdigest()
        action['rows'] = len(sample)
        action['event_range'] = [first_event, event_count(trial)]
        actions.append(action)
    return dict(ready_at=ready_at, actions=actions)


COMPANY_CONTEXT = TABLE_CONTEXT + """
    const exposureControl = label => [...d.querySelectorAll('.st-key-exposure_results [role=radio], .st-key-exposure_results button')].find(e =>
        visible(e) && e.textContent.trim() === label);
    const filters = () => [...d.querySelectorAll('.st-key-exposure_toolbar button')].find(e =>
        visible(e) && e.querySelector('p')?.textContent.trim() === 'Filters');
    const companyToggle = () => [...d.querySelectorAll('[data-testid=stCheckbox] label')].find(e =>
        visible(e) && e.querySelector('p')?.textContent.trim() === 'Companies only')?.querySelector('input');
    const companyList = () => findTable('.st-key-exposure_results', 'Company exposure');
    const legacyGrid = () => d.querySelector('.st-key-exposure_results [data-testid=stDataFrame] canvas table[role=grid]');
"""


def prepare_company_control(read):
    """Expose the Assets filter, or use the Companies control in the reference binary."""
    if read("return !!exposureControl('Companies');"):
        return "exposureControl('Companies')"
    if not read("return !!companyToggle();"):
        read("filters().click(); return true;")
        wait(lambda: read("return !!companyToggle();"))
    return 'companyToggle()'


def dismiss_company_filters(read):
    read("if (companyToggle()) filters().click(); return true;")


def measure_company_list(read):
    control = prepare_company_control(read)
    read("const control = " + control + """; control.scrollIntoView({block:'center'});
        w.companyVisit = null;
        const legacy = control.type !== 'checkbox', start = w.performance.now();
        // The collection trial can revisit an already active filter after leaving Overview.
        if (legacy ? !legacyGrid() : !control.checked) control.click();
        let drawn = null;
        function frame() {
            const elapsed = w.performance.now() - start;
            const table = legacy ? legacyGrid() : companyList();
            const rows = table?.querySelectorAll(legacy ? 'tr:has([role=gridcell])' : 'tbody tr[data-position-id]');
            if (rows?.length && visible(legacy ? table.closest('canvas') : table)) {
                if (drawn === null) drawn = elapsed;
                if (rows.length >= 3 && !running()) {
                    w.companyVisit = {grid_ms:drawn, settled_ms:elapsed};
                    return;
                }
            }
            if (elapsed > 60000 || exception()) w.companyVisit = {error:'Company exposure table did not settle'};
            else w.requestAnimationFrame(frame);
        }
        w.requestAnimationFrame(frame); return true;
    """)
    result = wait(lambda: read('return w.companyVisit;'), timeout=65)
    if 'error' in result:
        raise RuntimeError(result['error'])
    result.update(read(r"""
        const list = companyList();
        if (!list) {
            const grid = legacyGrid();
            const first = Array.from(grid.querySelectorAll('tr:has([role=gridcell])')).slice(0,3);
            return {companies:Number(grid.getAttribute('aria-rowcount'))-1,
                sample:first.map(row => Array.from(row.querySelectorAll('[role=gridcell]'), cell => cell.textContent))};
        }
        // Use the unrounded fields underlying the three visible rows. The reference
        // canvas exposes those fields directly through its accessibility grid.
        let root = list;
        while (root && !root.listData) root = root.parentNode;
        const {columns, rows} = root.listData;
        const keys = ['Company','Direct','ETF-derived','Total','Selected stock-universe %','Whole-portfolio %'];
        const indices = keys.map(key => columns.findIndex(column => column.key === key));
        const first = Array.from(list.querySelectorAll('tbody tr[data-position-id]')).slice(0,3);
        const sample = first.map(tr => {
            const row = rows.find(candidate => candidate.id === tr.dataset.positionId);
            return keys.map((key,i) => {
                const value = row[key], column = columns[indices[i]];
                const display = column?.numeric ? value.toLocaleString(undefined, {
                    minimumFractionDigits:column.decimals, maximumFractionDigits:column.decimals}) : value;
                if (tr.cells[indices[i]]?.textContent.trim() !== display) throw Error('Incorrect company cell: ' + key);
                return value;
            });
        });
        const pages = list.closest('section').querySelector('.pagination');
        const companies = pages && !pages.hidden ? Number(pages.textContent.match(/(\d+) companies/)?.[1]) : list.tBodies[0].rows.length;
        return {companies, sample};
    """))
    dismiss_company_filters(read)
    return result


def exercise_exposure(evaluate, trial, variant, *, themes=False, company_accounts=False):
    """Time the first populated table frame and verify local source disclosure."""
    context = COMPANY_CONTEXT + """
        const table = () => findTable('.st-key-tour_exposure_assets', 'Exposure assets');
    """
    def read(js):
        return evaluate('(() => {' + context + js + '})()')

    def back_to_assets():
        if read("return !!companyList();"):
            prepare_company_control(read)
            read("companyToggle().click(); return true;")
            dismiss_company_filters(read)
        else:
            read("""const assets = exposureControl('Assets');
                assets.scrollIntoView({block:'center'}); assets.click(); return true;""")
        wait(lambda: read("return !!table()?.querySelector('tr[data-position-id]') && !running();"))

    def set_ticker_display(enabled):
        controls = """
            const settings = [...d.querySelectorAll('button')].find(e =>
                visible(e) && e.querySelector('p')?.textContent.trim() === 'Data & settings');
            const checkbox = d.querySelector('.st-key-display_tickers input[type=checkbox]');
        """
        read(controls + "settings.click(); return true;")
        wait(lambda: read(controls + "return visible(checkbox?.closest('label'));"))
        read(controls + "checkbox.click(); return true;")
        wait(lambda: read("""
            const t = table();
            return t?.querySelector('tr[data-position-id]') && !running() &&
                [...t.querySelectorAll('th button')].some(e => e.textContent.trim() === 'Ticker') ===
        """ + json.dumps(enabled) + ";"))
        read(controls + "if (visible(checkbox?.closest('label'))) settings.click(); return true;")

    def company_visit(*, check_sources):
        visit = measure_company_list(read)
        if check_sources:
            panel = """
                const section = [...d.querySelectorAll('.st-key-exposure_results [data-testid=stExpander]')].find(e =>
                    e.querySelector('summary')?.textContent.includes('Company exposure by source'));
                const summary = section?.querySelector('summary');
            """
            read(panel + "summary.scrollIntoView({block:'center'}); summary.click(); return true;")
            visit['source_rows'] = wait(lambda: read(panel + """
                const grid = section?.querySelector('canvas table[role=grid]');
                const rows = Number(grid?.getAttribute('aria-rowcount')) - 1;
                return !running() && grid?.querySelector('[role=gridcell]') && rows > 0 && rows;
            """))
        else:
            back_to_assets()
        return visit

    def theme_visit(*, dimensions=False):
        read("""
            const control = label => [...d.querySelectorAll('[role=radio], button')].find(e =>
                visible(e) && e.textContent.trim() === label);
            w.themeVisit = null;
            const start = w.performance.now();
            control('Themes & sectors').click();
            let drawn = null;
            function frame() {
                const plot = d.querySelector('.st-key-exposure_theme_results .js-plotly-plot');
                const trace = plot?._fullData?.[0], elapsed = w.performance.now() - start;
                const populated = visible(plot) && plot.querySelector('path.surface') &&
                    trace?.labels?.includes('Invented sector 0');
                if (populated && drawn === null) drawn = elapsed;
                if (populated && !running()) {
                    w.themeVisit = {chart_ms:drawn, settled_ms:elapsed,
                        sample:[Array.from(trace.labels), Array.from(trace.values)]};
                } else if (elapsed > 60000 || exception()) w.themeVisit = {error:'Sector chart did not settle'};
                else w.requestAnimationFrame(frame);
            }
            w.requestAnimationFrame(frame); return true;
        """)
        result = wait(lambda: read('return w.themeVisit;'), timeout=65)
        if 'error' in result:
            raise RuntimeError(result['error'])
        if dimensions:
            result['dimensions'] = [exposure_dimension_visit(read, name) for name in ('Account', 'Investment')]
        back_to_assets()
        return result

    def detail_visit():
        first_event = event_count(trial)
        read("""
            const row = table().querySelector('tbody tr[data-position-id]');
            w.detailVisit = null;
            const start = w.performance.now();
            row.querySelector('[data-open-row]').click();
            let requestedSources = false;
            let drawn = null;
            function frame() {
                const elapsed = w.performance.now() - start;
                const dialog = d.querySelector('[role="dialog"]');
                const tab = dialog && [...dialog.querySelectorAll('[role=tab]')].find(t => t.textContent.trim() === 'Sources');
                if (tab && !requestedSources && tab.getAttribute('aria-selected') !== 'true') {
                    requestedSources = true;
                    tab.click();
                }
                const hosts = dialog ? [...dialog.querySelectorAll('.stBidiComponent')] : [];
                const selector = 'table[aria-label="Exposure sources"]';
                const sources = hosts.map(h => h.querySelector(selector) || [h,...h.querySelectorAll('*')]
                    .map(e => e.shadowRoot?.querySelector(selector)).find(Boolean)).find(Boolean);
                const populated = visible(sources) && sources.tBodies[0]?.rows.length;
                if (populated && drawn === null) drawn = elapsed;
                if (populated && !running()) {
                    w.detailVisit = {sources_ms:drawn, sample:sources.tBodies[0].innerText};
                } else if (elapsed > 60000 || exception()) w.detailVisit = {error:'Asset sources did not settle'};
                else w.requestAnimationFrame(frame);
            }
            w.requestAnimationFrame(frame); return true;
        """)
        visit = wait(lambda: read('return w.detailVisit;'), timeout=65)
        if 'error' in visit:
            raise RuntimeError(visit['error'])
        read("""d.querySelector('[role="dialog"] button[aria-label="Close"]').click(); return true;""")
        wait(lambda: read("""return !visible(d.querySelector('[role="dialog"]')) && !!table() && !running();"""))
        time.sleep(.35)
        wait(lambda: read('return !!table() && !running() && !exception();'))
        visit['event_range'] = [first_event, event_count(trial)]
        return visit

    def ready():
        try:
            return read('return visible(allocation()) && !running() && !!tab("Exposure");')
        except Exception:
            return False  # Native splash documents are replaced during startup.

    wait(ready, timeout=100)
    ready_at = time.time()
    visits, theme_visits, details, companies = [], [], [], []
    visits_to_measure = 1 if company_accounts else 3
    for _ in range(visits_to_measure):
        read("""
            w.exposureVisit = null;
            const start = w.performance.now();
            tab('Exposure').click();
            let drawn = null;
            function frame() {
                const t = table(), elapsed = w.performance.now() - start;
                const rows = t?.querySelectorAll('tbody tr[data-position-id]');
                if (rows?.length && drawn === null) drawn = elapsed;
                if (rows?.length && tab('Exposure')?.getAttribute('aria-selected') === 'true' && !running()) {
                    const row = rows[0], toggle = row.querySelector('[data-preview-toggle]');
                    if (toggle.getAttribute('aria-expanded') === 'true') toggle.click();
                    toggle.click();
                    const preview = row.nextElementSibling?.querySelector('.preview-panel');
                    w.exposureVisit = {table_ms:drawn, settled_ms:elapsed, rows:rows.length,
                        sample: [row.innerText, preview?.innerText || '']};
                    toggle.click();
                } else if (elapsed > 60000 || exception()) w.exposureVisit = {error:'Exposure table did not settle'};
                else w.requestAnimationFrame(frame);
            }
            w.requestAnimationFrame(frame); return true;
        """)
        visit = wait(lambda: read('return w.exposureVisit;'), timeout=65)
        if 'error' in visit or not visit['sample'][1]:
            raise RuntimeError(visit)
        visits.append(visit)
        if themes and len(visits) == visits_to_measure:
            theme_visits = [theme_visit() for _ in range(2)]
            details = [detail_visit() for _ in range(2)]
        if (themes or company_accounts) and len(visits) == visits_to_measure:
            companies = [company_visit(check_sources=False), company_visit(check_sources=True)]
            if company_accounts:
                back_to_assets()
                theme_visits = [theme_visit()]
                set_ticker_display(True)
                theme_visits.append(dict(theme_visit(), show_tickers=True))
                set_ticker_display(False)
                theme_visits.append(theme_visit(dimensions=True))
        read("tab('Overview').click(); return true;")
        wait(lambda: ready() and read("return !table() && tab('Overview').getAttribute('aria-selected') === 'true';"))
    fundamentals = exercise_fundamentals(evaluate, trial, variant) if themes else None
    main_tabs = measure_main_tabs(read, trial) if company_accounts else []
    return dict(ready_at=ready_at, visits=visits, themes=theme_visits, details=details, companies=companies,
                fundamentals=fundamentals, main_tabs=main_tabs)


def exercise_risk(evaluate, trial, *, await_refresh=False):
    context = CONTEXT + """
        const button = name => [...d.querySelectorAll('button,[role=radio]')].find(e => visible(e) &&
            (e.querySelector('p')?.textContent.trim() === name || e.textContent.trim() === name));
        const matrix = () => d.querySelector('.st-key-risk_correlations .js-plotly-plot');
    """
    def read(js):
        return evaluate('(() => {' + context + js + '})()')
    def ready():
        try:
            return read("return visible(allocation()) && !!button('Analytics') && !running();")
        except Exception:
            return False  # The native startup document is replaced.
    wait(ready, timeout=100)
    ready_at = time.time()
    wait(lambda: read("""const analytics = button('Analytics');
        if (!analytics || running()) return false;
        analytics.click(); return true;"""))
    actions = []
    steps = ['calculate', 'expand', 'collapse']
    if await_refresh:
        steps.insert(1, 'complete')
    for action in steps:
        start_event = actions[-1]['event_range'][1] if action == 'complete' else None
        def try_dispatch(js):
            nonlocal start_event
            if action != 'complete':
                start_event = event_count(trial)
            return read(js)
        wait(lambda: try_dispatch("""
            const action = """ + json.dumps(action) + """;
            if (exception()) throw Error('Risk view failed before ' + action);
            const current = matrix();
            const control = action === 'calculate' ? button('Calculate risk') :
                d.querySelector('.st-key-risk_correlations [role=switch]');
            if (running() || (action !== 'calculate' && !(visible(current) && current.data?.[0]?.z)) ||
                (action !== 'complete' && (!visible(control) || control.disabled))) return false;
            const previous = current?.layout?.height;
            const previousMatrix = action === 'complete' ? JSON.stringify(current.data[0].z) : null;
            w.riskVisit = null;
            const start = w.performance.now();
            if (action !== 'complete') {
                control.scrollIntoView({block:'center'});
                control.click();
            }
            let drawn = null;
            function frame() {
                const chart = matrix(), elapsed = w.performance.now() - start;
                const metrics = [...d.querySelectorAll('.st-key-tour_risk_metrics [data-testid=stMetricValue]')]
                    .map(e => e.textContent.trim());
                const changed = action === 'complete' ? chart?.data?.[0]?.z &&
                    JSON.stringify(chart.data[0].z) !== previousMatrix : chart?.layout?.height !== previous;
                const painted = visible(chart) && changed &&
                    !!chart.querySelector('.heatmaplayer image') && metrics.length === 3;
                if (painted && drawn === null) drawn = elapsed;
                if (painted && !running()) {
                    const trace = chart.data[0];
                    const labels = [trace.x, trace.y, trace.customdata, trace.text, trace.hovertext,
                        trace.hovertemplate, ...[chart.layout.xaxis, chart.layout.yaxis].map(axis =>
                            [axis.tickvals, axis.ticktext, axis.labelalias])];
                    w.riskVisit = {chart_ms:drawn, settled_ms:elapsed, metrics, holdings:trace.x.length,
                        label_bytes:new w.TextEncoder().encode(JSON.stringify(labels)).length,
                        matrix:JSON.stringify(trace.z)};
                } else if (elapsed > 60000 || exception()) w.riskVisit = {error:'Risk matrix did not settle: ' + action};
                else w.requestAnimationFrame(frame);
            }
            w.requestAnimationFrame(frame); return true;
        """))
        if action == 'complete':
            (trial / 'release-risk').touch()
        result = wait(lambda: read('return w.riskVisit;'), timeout=65)
        if 'error' in result:
            raise RuntimeError(result['error'])
        result['digest'] = hashlib.sha256(result.pop('matrix').encode()).hexdigest()
        result['event_range'] = [start_event, event_count(trial)]
        actions.append(result)
    return dict(ready_at=ready_at, actions=actions)


def resident_bytes(pid):
    if sys.platform == 'win32':
        return int(subprocess.check_output(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
            f'(Get-Process -Id {int(pid)}).WorkingSet64'], text=True))
    return int(subprocess.check_output(['ps', '-o', 'rss=', '-p', str(pid)], text=True)) * 1024


def exercise_collection(evaluate, trial):
    def read(js):
        return evaluate('(() => {' + COMPANY_CONTEXT + """
            const named = (selector, name) => [...d.querySelectorAll(selector)].find(e =>
                visible(e) && e.textContent.trim() === name);
            const active = name => named('[role=tab]', name)?.getAttribute('aria-selected') === 'true';
        """ + js + '})()')

    def ready():
        try:
            return read("return active('Overview') && visible(allocation()) && !running();")
        except Exception:
            return False  # Native startup document is replaced as the application opens.

    def switch(view):
        action = interact(evaluate, view, trial)
        # A finished web frame can precede server cleanup. Match the run that
        # actually enqueued this click's chart before taking a memory sample.
        def complete():
            lines = (trial / 'server.jsonl').read_bytes().split(b'\n')[action['event_range'][0]:-1]
            for index, line in enumerate(lines, start=action['event_range'][0]):
                event = json.loads(line)
                if event['event'] == 'script_finished' and event['chart_ms'] >= action['dispatch_ms']:
                    return index + 1
            return None
        action['event_range'][1] = wait(complete)
        return dict(view=view, **action)

    wait(ready, timeout=100)
    ready_at = time.time()
    pid = int((trial / 'server-pid').read_text())
    memory, actions = [], []
    series_digest = None
    for _batch in range(5):
        read("named('[role=tab]', 'Exposure').click(); return true;")
        wait(lambda: read("return active('Exposure') && exposureControl('Assets') && !running();"))
        if measure_company_list(read)['companies'] != 8950:
            raise AssertionError('Collection experiment did not load the full company ranking')
        read("named('[role=tab]', 'Overview').click(); return true;")
        wait(ready)
        for _ in range(8):
            performance = switch('Performance')
            series = read("return JSON.stringify(history().data.map(t => [t.name,t.x,Array.from(t.y),t.customdata]));")
            digest = hashlib.sha256(series.encode()).hexdigest()
            if series_digest is not None and series_digest != digest:
                raise AssertionError('Performance series changed across switches')
            series_digest = digest
            actions.extend([performance, switch('Allocation')])
        memory.append(resident_bytes(pid))
    return dict(ready_at=ready_at, actions=actions, server_resident_bytes=memory, digest=series_digest)


def measure_view(evaluate, trial, variant, scenario, *, themes=False, company_accounts=False):
    if scenario in {'cash-history', 'long-history'}:
        return exercise_cash_history(evaluate, trial, long_history=scenario == 'long-history')
    if scenario == 'correction':
        return exercise_correction(evaluate, trial)
    if scenario == 'purchase-fx':
        return exercise_purchase_fx(evaluate, trial)
    if scenario == 'market-chart':
        return exercise_market_chart(evaluate, trial)
    if scenario == 'checklist':
        return exercise_checklist(evaluate, trial)
    if scenario == 'collection':
        return exercise_collection(evaluate, trial)
    if scenario.startswith('risk'):
        return exercise_risk(evaluate, trial, await_refresh=scenario == 'risk-stale' and variant == 'candidate')
    if scenario == 'exposure':
        return exercise_exposure(evaluate, trial, variant, themes=themes, company_accounts=company_accounts)
    return exercise(evaluate, trial, scenario, persistent=variant != 'baseline')

"""Annual ECB reference fixings via the National Bank of Belgium (NBB.Stat).

Pin the dataflow, its unit and the two dimensions from DSD_EXR. The sender
name identifies the dissemination software, not the underlying author.
"""
from datetime import date
from decimal import Decimal
import re
from xml.etree import ElementTree as ET

from portfolio_app.market.official_feeds import Fetch, _day
from portfolio_app.portfolio.holdings import DataError

HOST = 'nsidisseminate-stat.nbb.be'
ACCEPT = 'application/vnd.sdmx.genericdata+xml;version=2.1'
CODES = tuple('AUD BRL CAD CHF CNY CZK DKK GBP HKD HUF IDR ILS INR ISK JPY KRW '
              'MXN MYR NOK NZD PHP PLN RON SEK SGD THB TRY USD ZAR'.split())
_BASE = 'http://www.sdmx.org/resources/sdmxml/schemas/v2_1/'
_M = '{' + _BASE + 'message}'
_G = '{' + _BASE + 'data/generic}'
_C = '{' + _BASE + 'common}'
_NIL = '{http://www.w3.org/2001/XMLSchema-instance}nil'
_FLOW = 'BE2,DF_EXR,1.0'


class _BoundedTree(ET.TreeBuilder):
    """Bound allocation even for oddly structured documents under the byte limit."""
    def __init__(self):
        super().__init__()
        self.remaining = 90_000
        self.depth = 0

    def start(self, tag, attrib):
        self.depth += 1
        self.remaining -= 1
        if self.depth > 12 or self.remaining < 0:
            raise DataError('Unexpected NBB.Stat document size.')
        if tag != _G+'ObsValue' and attrib.get(_NIL, 'false') != 'false':
            raise DataError('Invalid nil field in NBB.Stat publication.')
        return super().start(tag, attrib)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)

    def doctype(self, *args):
        raise DataError('Unexpected document type in NBB.Stat data.')


def _one(parent, tag):
    children = parent.findall(tag)
    if len(children) != 1:
        raise DataError('Missing or repeated NBB.Stat field.')
    return children[0]


def _dataset(doc):
    if doc.tag != _M+'GenericData' or [node.tag for node in doc] != [_M+'Header', _M+'DataSet']:
        raise DataError('Expected a single NBB.Stat data set.')
    header, data = doc
    structure = _one(header, _M+'Structure')
    actions = header.findall(_M+'DataSetAction')
    if actions and (len(actions) != 1 or len(actions[0]) or actions[0].text != 'Replace'):
        raise DataError('Expected a complete NBB.Stat publication.')
    if (_one(header, _M+'Test').text != 'false'
            or _one(header, _M+'Sender').get('id') != 'disseminate_-_DotStat_v8'
            or structure.get('dimensionAtObservation') != 'TIME_PERIOD'
            or not data.get('structureRef') or data.get('structureRef') != structure.get('structureID')
            or data.get('action', 'Replace') != 'Replace'):
        raise DataError('Unexpected NBB.Stat publication.')
    reference = _one(structure, _C+'Structure')
    ref = _one(reference, 'Ref')
    if (len(structure) != 1 or len(reference) != 1 or len(ref) or ref.get('agencyID') != 'BE2'
            or ref.get('id') != 'DSD_EXR' or ref.get('version') != '1.0'
            or ref.get('class', 'DataStructure') != 'DataStructure'):
        raise DataError('Unknown NBB.Stat data structure.')
    return data


def _fields(group):
    result = {}
    for value in group:
        key = value.get('id')
        if (value.tag != _G+'Value' or len(value) or set(value.attrib) != {'id', 'value'}
                or not key or key in result):
            raise DataError('Invalid or repeated NBB.Stat key.')
        result[key] = value.get('value')
    return result


def _observation(obs):
    if obs.tag != _G+'Obs' or len(obs) not in (2, 3) or obs.attrib:
        raise DataError('Invalid NBB.Stat observation.')
    stamp, flags = obs[0], obs[-1]
    if (stamp.tag != _G+'ObsDimension' or set(stamp.attrib) != {'value'} or len(stamp)
            or flags.tag != _G+'Attributes'):
        raise DataError('Invalid NBB.Stat date or status.')
    fields = _fields(flags)
    # DECIMALS describes presentation. Some exact five-place observations
    # carry a value of 4. Never round, scale or reconstruct a published rate.
    if fields.keys() - {'DECIMALS', 'OBS_STATUS'} or fields.get('DECIMALS', '4') != '4':
        raise DataError('Unknown NBB.Stat attribute.')
    raw = None
    if len(obs) == 3:
        value = obs[1]
        if (value.tag != _G+'ObsValue' or len(value) or value.text
                or set(value.attrib) - {'value', _NIL}
                or value.get(_NIL, 'false') not in ('true', 'false')
                or value.get(_NIL) == 'true' and value.get('value')):
            raise DataError('Invalid NBB.Stat value.')
        raw = value.get('value')
    if not raw and fields.get('OBS_STATUS') in {'O', 'Q'}:
        return stamp.get('value'), None
    if (fields.get('OBS_STATUS') != 'A' or not re.fullmatch(r'[0-9]{1,9}(?:\.[0-9]{1,9})?', raw or '')
            or (rate := Decimal(raw)) <= 0):
        raise DataError('Expected a normal NBB.Stat reference rate.')
    return stamp.get('value'), rate


def parse(payload: bytes, start: date, end: date) -> dict[str, dict[str, Decimal]]:
    data = _dataset(ET.fromstring(payload, parser=ET.XMLParser(target=_BoundedTree())))
    rows, seen = {}, set()
    for series in data:
        if series.tag != _G+'Series' or len(series) < 2 or series[0].tag != _G+'SeriesKey':
            raise DataError('Unexpected NBB.Stat series.')
        keys = _fields(series[0])
        code = keys.get('EXR_CURRENCY')
        if (list(keys) != ['FREQ', 'EXR_CURRENCY'] or keys['FREQ'] != 'D'
                or code not in CODES or code in seen):
            raise DataError('Invalid or duplicate NBB.Stat series.')
        seen.add(code)
        days = set()
        for obs in series[1:]:
            stamp, rate = _observation(obs)
            if stamp in days or not start <= _day(stamp) <= end:
                raise DataError('Duplicate or unrelated NBB.Stat day.')
            days.add(stamp)
            if rate is not None:
                rows.setdefault(stamp, {})[code] = rate
    if seen != set(CODES):
        raise DataError('Incomplete NBB.Stat currency set.')
    return rows


def annual(start: date, end: date, fetch: Fetch):
    """One fixed basket for the tax year plus its seven-day lookback."""
    if (start != date(end.year - 1, 12, 25) or end.year < 2018 or end > date.today()):
        raise DataError('Unsupported NBB.Stat window.')
    url = (f'https://{HOST}/rest/data/{_FLOW}/D.' + '+'.join(CODES)
           + f'?startPeriod={start}&endPeriod={end}')
    return parse(fetch(url), start, end)

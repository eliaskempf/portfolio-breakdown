"""Narrow offline importer for VanEck's Semiconductor UCITS holdings XLSX."""

import argparse
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import pandas as pd

from portfolio_app.funds.etf import FundSnapshot, validate_constituents
from portfolio_app.funds.issuer_data import Holdings, IssuerDocuments
from portfolio_app.portfolio.holdings import DataError

SOURCE = "https://www.vaneck.com/no/en/investments/semiconductor-etf/downloads/holdings/"
_MAX_MEMBER = 8 * 1024**2


def _xml(archive, name):
    entries = [item for item in archive.infolist() if item.filename == name]
    if len(entries) != 1 or entries[0].file_size > _MAX_MEMBER:
        raise DataError('Missing, duplicate or oversized holdings worksheet.')
    with archive.open(entries[0]) as member:
        body = member.read(_MAX_MEMBER + 1)
    if len(body) > _MAX_MEMBER or b'<!DOCTYPE' in body:
        raise DataError('Unsupported holdings worksheet.')
    return ET.fromstring(body)


def parse_holdings(path: Path | BytesIO) -> tuple[str, pd.DataFrame]:
    """Read the known export without requiring a general-purpose Excel dependency."""
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with ZipFile(path) as archive:
        strings = ["".join(node.itertext()) for node in _xml(archive, "xl/sharedStrings.xml")]
        sheet = _xml(archive, "xl/worksheets/sheet1.xml")
    rows = []
    for row in sheet.findall(".//s:sheetData/s:row", ns):
        values = {}
        for cell in row:
            value = cell.find("s:v", ns)
            text = "" if value is None else value.text or ""
            column = re.sub(r"\d", "", cell.attrib["r"])
            if column in values or cell.get("t") == "s" and (not text.isdecimal() or int(text) >= len(strings)):
                raise DataError('Invalid holdings worksheet cell.')
            values[column] = strings[int(text)] if cell.get("t") == "s" else text
        rows.append(values)
    stamp = re.search(r"All Holdings\s+(\d{2}/\d{2}/\d{4})", rows[0].get("A", "")) if rows else None
    if not stamp or len(rows) < 4 or rows[2].get("G") != "% of Net Assets" or rows[2].get("D") != "ISIN":
        raise DataError("Unrecognized VanEck holdings export; expected the All Holdings XLSX format.")
    as_of = datetime.strptime(stamp.group(1), "%m/%d/%Y").date().isoformat()
    records = []
    for row in rows[3:]:
        if not row.get("B") or row["B"] == "Other/Cash":
            continue
        ticker = row.get("C", "").strip()
        if not ticker.endswith(" US") or not row.get("G", "").endswith("%"):
            raise DataError("Unexpected constituent format in VanEck holdings.")
        ticker = ticker.removesuffix(" US").upper()
        records.append({
            "constituent_id": "tsmc" if ticker == "TSM" else ticker.lower(),
            "name": row["B"], "ticker": ticker, "isin": row["D"],
            "instrument_type": "equity",
            "weight": float(Decimal(row["G"].removesuffix("%")) / 100),
        })
    return as_of, validate_constituents(pd.DataFrame(records))


def download_holdings(*, documents=None) -> bytes:
    return (documents or IssuerDocuments()).holdings(Holdings("IE00BMC38736", "VanEck", SOURCE), SOURCE)


def refresh_snapshot(
    fund: FundSnapshot,
    *,
    fetch: Callable[[], bytes] = download_holdings,
    today: date | None = None,
) -> FundSnapshot:
    """Validate first, then atomically switch the manifest to a new CSV snapshot.

    The previous CSV is retained. A failed download, parse, or manifest write
    therefore cannot destroy the last working snapshot.
    """
    if fund.isin != "IE00BMC38736" or fund.manifest_path is None:
        raise DataError("Online updates are supported only for a configured VanEck Semiconductor UCITS snapshot.")
    if fund.provider == 'manual':
        raise DataError('Keep the manual fund source until a new source is selected.')
    from portfolio_app.funds.etf_sources import capture_files, check_refresh_coverage, publish_snapshot
    prior = fund.manifest_path.read_bytes()
    captured = capture_files(fund, prior)
    documents = IssuerDocuments()
    content = fetch(documents=documents) if fetch is download_holdings else fetch()
    stamp, frame = parse_holdings(BytesIO(content))
    check_refresh_coverage(fund, date.fromisoformat(stamp), frame, fund.basket)
    return publish_snapshot(replace(fund, source=SOURCE, provider=fund.provider or 'VanEck'), frame, date.fromisoformat(stamp),
                            notes=fund.notes, basket=fund.basket, prior=prior, today=today,
                            retrieved_at=documents.retrieved_at, captured=captured)


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert the VanEck Semiconductor UCITS All Holdings XLSX to normalized CSV")
    parser.add_argument("xlsx", type=Path)
    parser.add_argument("output_csv", type=Path)
    args = parser.parse_args()
    as_of, frame = parse_holdings(args.xlsx)
    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(args.output_csv, index=False)
    print(f"Imported {len(frame)} constituents as of {as_of}; update the snapshot manifest as_of date to match.")


if __name__ == "__main__":
    main()

"""Operator-only, bounded acquisition of the explicitly supported official NRW archives."""

import argparse
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import tempfile
import time

import httpx

from .archive import ArchiveLimits
from .identity import file_digest
from .storage import Store, atomic_json, load_json, sync_dir

BASE = "https://www.opengeodata.nrw.de/produkte/infrastruktur_bauen_wohnen/boris/BRW/"
LICENSE_URL = "https://www.govdata.de/dl-de/zero-2-0"
MODEL = BASE + "BRW_Datenmodell.pdf"
PUBLISHER = "Der Obere Gutachterausschuss für Grundstückswerte im Land NRW"
SUPPORTED = (2023, 2024)
MAX_ATTEMPTS = 3
MAX_SECONDS = 240


def acquire(store, year, *, expected_sha256=None, transport=None):
    if type(year) is not int or year not in SUPPORTED:
        raise ValueError("unsupported_official_year")
    source_key = f"nrw-brw-{year}"
    url = BASE + f"BRW_{year}_EPSG25832_Shape.zip"
    start = time.monotonic()
    with store.writer():
        raw_dir = store.root / "raw"
        receipts = store.root / "receipts"
        raw_dir.mkdir(parents=True, exist_ok=True)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            tmp = None
            try:
                with httpx.Client(
                    timeout=httpx.Timeout(30, connect=10),
                    trust_env=False,
                    follow_redirects=False,
                    transport=transport,
                ) as client:
                    with client.stream(
                        "GET", url, headers={"Accept-Encoding": "identity"}
                    ) as response:
                        if response.status_code in (408, 429, 500, 502, 503, 504):
                            raise httpx.HTTPStatusError(
                                "retryable_status",
                                request=response.request,
                                response=response,
                            )
                        if response.status_code != 200 or response.url != httpx.URL(
                            url
                        ):
                            raise ValueError("unexpected_source_response")
                        if response.headers.get("content-type", "").split(";")[
                            0
                        ] not in ("application/zip", "application/octet-stream"):
                            raise ValueError("unexpected_source_media_type")
                        declared = int(response.headers.get("content-length", "0"))
                        if not 0 < declared <= ArchiveLimits().compressed:
                            raise ValueError("archive_compressed_limit")
                        if (
                            response.headers.get("content-encoding", "identity")
                            != "identity"
                        ):
                            raise ValueError("unexpected_content_encoding")
                        hasher = hashlib.sha256()
                        size = 0
                        with tempfile.NamedTemporaryFile(
                            dir=raw_dir, prefix=".nrw-", suffix=".part", delete=False
                        ) as out:
                            tmp = Path(out.name)
                            for chunk in response.iter_raw(chunk_size=1024 * 1024):
                                size += len(chunk)
                                if size > declared or size > ArchiveLimits().compressed:
                                    raise ValueError("archive_compressed_limit")
                                if time.monotonic() - start > MAX_SECONDS:
                                    raise ValueError("acquisition_deadline")
                                hasher.update(chunk)
                                out.write(chunk)
                            if size != declared:
                                raise httpx.ReadError("incomplete_download")
                            out.flush()
                            os.fsync(out.fileno())
                        checksum = hasher.hexdigest()
                        if expected_sha256 is not None and checksum != expected_sha256:
                            raise ValueError("archive_checksum_mismatch")
                        raw = raw_dir / (checksum + ".zip")
                        if raw.exists():
                            if file_digest(raw) != checksum:
                                raise ValueError("corrupt_raw_archive")
                        else:
                            os.replace(tmp, raw)
                            sync_dir(raw_dir)
                        receipt = dict(
                            source_key=source_key,
                            url=url,
                            publisher=PUBLISHER,
                            retrieved_at_utc=datetime.now(timezone.utc).isoformat(),
                            archive_sha256=checksum,
                            archive_bytes=size,
                            license_name="Datenlizenz Deutschland – Zero – Version 2.0",
                            license_url=LICENSE_URL,
                            attribution="© Der Obere Gutachterausschuss für Grundstückswerte im Land NRW / BORIS-NRW",
                            metadata_urls=[BASE, MODEL],
                        )
                        first = receipts / f"{source_key}-{checksum}.json"
                        if first.exists():
                            previous = load_json(first)
                            if any(
                                previous[k] != receipt[k]
                                for k in receipt
                                if k != "retrieved_at_utc"
                            ):
                                raise ValueError("source_receipt_mismatch")
                        else:
                            atomic_json(first, receipt)
                        history = (
                            receipts
                            / "history"
                            / f"{source_key}-{checksum}-{time.time_ns()}.json"
                        )
                        atomic_json(
                            history,
                            receipt
                            | {
                                "etag": response.headers.get("etag"),
                                "last_modified": response.headers.get("last-modified"),
                                "attempt": attempt,
                            },
                        )
                        return receipt
            except (httpx.TransportError, httpx.HTTPStatusError):
                if attempt == MAX_ATTEMPTS or time.monotonic() - start > MAX_SECONDS:
                    raise ValueError("source_retry_exhausted") from None
                time.sleep(min(2 ** (attempt - 1), 4))
            finally:
                if tmp:
                    tmp.unlink(missing_ok=True)
    raise RuntimeError("unreachable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data/v2-official")
    parser.add_argument("years", nargs="+", type=int, choices=SUPPORTED)
    args = parser.parse_args()
    for year in args.years:
        print(acquire(Store(args.root), year), flush=True)


if __name__ == "__main__":
    main()

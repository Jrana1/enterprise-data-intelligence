"""Download a public, real-world document corpus for RAG ingestion testing.

Reads knowledge_base/public_corpus/sources.json and writes documents to
knowledge_base/public_corpus/downloads/<department>/ with one metadata JSON per document in
downloads/metadata/. Standard library only, so it runs with any Python 3.12.

Usage (from the repository root):
    python knowledge_base/scripts/download_public_corpus.py --sec-contact you@example.com
    python knowledge_base/scripts/download_public_corpus.py --include-large --cuad-limit 100
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "public_corpus" / "sources.json"
DEFAULT_OUTPUT = ROOT / "public_corpus" / "downloads"
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
MAX_EXTRACTED_FILE_BYTES = 50 * 1024 * 1024
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
DEFAULT_UA = "EDI-Platform research (+https://github.com/Jrana1/enterprise-data-intelligence)"
SEC_ARCHIVE = "https://www.sec.gov/Archives/edgar/data"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
SEC_MIN_INTERVAL_S = 0.2  # SEC fair-access policy: at most 10 requests/second.


@dataclass
class Result:
    downloaded: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name).strip("._")
    return cleaned[:150] or "document"


def sniff_ok(path: Path, data_head: bytes) -> bool:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return data_head.lstrip().startswith(b"%PDF")
    if suffix == ".zip":
        return data_head.startswith(b"PK")
    if suffix in {".html", ".htm"}:
        return b"<" in data_head[:2048]
    if suffix in {".md", ".txt"}:
        try:
            data_head.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return b"<!doctype html" not in data_head[:200].lower()
    return False


def open_https(url: str, user_agent: str) -> Any:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError(f"only https URLs are allowed: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})  # noqa: S310
    return urllib.request.urlopen(request, timeout=60)  # noqa: S310


def fetch(url: str, dest: Path, user_agent: str, retries: int = 3) -> tuple[str, int, str]:
    """Stream url to dest atomically. Returns (sha256, size, content_type)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            with open_https(url, user_agent) as response, tmp.open("wb") as out:
                content_type = response.headers.get("Content-Type", "")
                digest = hashlib.sha256()
                size = 0
                head = b""
                while chunk := response.read(1024 * 256):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD_BYTES:
                        raise ValueError(f"exceeds {MAX_DOWNLOAD_BYTES} bytes")
                    if len(head) < 4096:
                        head += chunk[: 4096 - len(head)]
                    digest.update(chunk)
                    out.write(chunk)
            if not sniff_ok(dest, head):
                raise ValueError(f"content does not match {dest.suffix} (type {content_type!r})")
            tmp.replace(dest)
            return digest.hexdigest(), size, content_type
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            last_error = exc
            tmp.unlink(missing_ok=True)
            if isinstance(exc, ValueError) or (
                isinstance(exc, urllib.error.HTTPError) and exc.code in {403, 404}
            ):
                break
            time.sleep(2 * attempt)
    raise RuntimeError(f"{url}: {last_error}")


def write_metadata(output: Path, meta: dict[str, Any]) -> None:
    meta_dir = output / "metadata"
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / f"{meta['document_id']}.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def base_metadata(source: dict[str, Any], document_id: str, title: str, url: str) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "title": title,
        "department": source["department"],
        "required_permission": source["required_permission"],
        "source_url": url,
        "licence": source["licence"],
        "synthetic": False,
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def _already_converted(output: Path, document_id: str) -> bool:
    """True when the original was converted (e.g. HTML -> Markdown) and then removed."""
    meta_path = output / "metadata" / f"{document_id}.json"
    if not meta_path.exists():
        return False
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    return bool(meta.get("converter")) and (output / meta["file"]).exists()


def download_one(
    output: Path,
    source: dict[str, Any],
    document_id: str,
    title: str,
    url: str,
    filename: str,
    user_agent: str,
    force: bool,
    result: Result,
) -> None:
    dest = output / source["department"].lower() / safe_name(filename)
    if (dest.exists() or _already_converted(output, document_id)) and not force:
        result.skipped.append(document_id)
        return
    try:
        sha, size, content_type = fetch(url, dest, user_agent)
    except RuntimeError as exc:
        result.failed.append(f"{document_id}: {exc}")
        print(f"  FAILED {document_id}: {exc}", file=sys.stderr)
        return
    meta = base_metadata(source, document_id, title, url)
    meta.update(
        file=str(dest.relative_to(output)).replace("\\", "/"),
        sha256=sha,
        size_bytes=size,
        content_type=content_type,
    )
    write_metadata(output, meta)
    result.downloaded.append(document_id)
    print(f"  ok {document_id} ({size / 1024:.0f} KiB)")


def handle_sec(
    output: Path, source: dict[str, Any], contact: str, per_form: int, force: bool, result: Result
) -> None:
    user_agent = f"EDI-Platform research {contact}"
    cik = source["cik"].zfill(10)
    try:
        with open_https(SEC_SUBMISSIONS.format(cik=cik), user_agent) as response:
            submissions = json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        result.failed.append(f"{source['id']}: submissions lookup failed: {exc}")
        return
    recent = submissions["filings"]["recent"]
    counts = dict.fromkeys(source["forms"], 0)
    for form, accession, primary, filed in zip(
        recent["form"],
        recent["accessionNumber"],
        recent["primaryDocument"],
        recent["filingDate"],
        strict=False,
    ):
        if form not in counts or counts[form] >= per_form or not primary:
            continue
        counts[form] += 1
        url = f"{SEC_ARCHIVE}/{int(cik)}/{accession.replace('-', '')}/{primary}"
        document_id = f"{source['id']}-{form.lower()}-{filed}"
        title = f"{submissions['name']} - Form {form} filed {filed}"
        suffix = Path(primary).suffix or ".htm"
        download_one(
            output,
            source,
            document_id,
            title,
            url,
            f"{document_id}{suffix}",
            user_agent,
            force,
            result,
        )
        time.sleep(SEC_MIN_INTERVAL_S)


def handle_zip_pdfs(
    output: Path, source: dict[str, Any], limit: int, force: bool, result: Result
) -> None:
    cache = output / "_cache" / f"{source['id']}.zip"
    if not cache.exists() or force:
        print(f"  downloading archive {source['url']} (this can take a while)")
        try:
            fetch(source["url"], cache, DEFAULT_UA)
        except RuntimeError as exc:
            result.failed.append(f"{source['id']}: {exc}")
            return
    target_dir = output / source["department"].lower() / source["id"]
    extracted = 0
    with zipfile.ZipFile(cache) as archive:
        members = sorted(
            (m for m in archive.infolist() if m.filename.lower().endswith(".pdf")),
            key=lambda m: m.filename,
        )
        for member in members:
            if limit and extracted >= limit:
                break
            if member.file_size > MAX_EXTRACTED_FILE_BYTES:
                result.skipped.append(f"{member.filename} (too large)")
                continue
            # Never trust archive paths: flatten to a sanitized basename inside target_dir.
            member_hash = hashlib.sha256(member.filename.encode()).hexdigest()[:12]
            document_id = f"{source['id']}-{member_hash}"
            dest = target_dir / f"{Path(safe_name(member.filename)).stem[:100]}-{member_hash}.pdf"
            if dest.exists() and not force:
                extracted += 1
                result.skipped.append(document_id)
                continue
            target_dir.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as src:
                data = src.read(MAX_EXTRACTED_FILE_BYTES + 1)
            if len(data) > MAX_EXTRACTED_FILE_BYTES or not data.startswith(b"%PDF"):
                result.failed.append(f"{document_id}: not a PDF or too large")
                continue
            dest.write_bytes(data)
            extracted += 1
            meta = base_metadata(
                source, document_id, f"{Path(member.filename).stem} (CUAD contract)", source["url"]
            )
            meta.update(
                file=str(dest.relative_to(output)).replace("\\", "/"),
                archive_member=member.filename,
                sha256=hashlib.sha256(data).hexdigest(),
                size_bytes=len(data),
                content_type="application/pdf",
            )
            write_metadata(output, meta)
            result.downloaded.append(document_id)
    print(f"  extracted {extracted} PDFs into {target_dir}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--departments",
        nargs="+",
        choices=["SALES", "HR", "PURCHASING"],
        help="Only download these departments (default: all).",
    )
    parser.add_argument(
        "--include-large",
        action="store_true",
        help="Also download large sources (full FAR PDF ~13 MB, CUAD archive ~105 MB).",
    )
    parser.add_argument(
        "--cuad-limit", type=int, default=0, help="Max CUAD PDFs to extract (0 = all ~510)."
    )
    parser.add_argument(
        "--sec-contact",
        default=os.environ.get("SEC_CONTACT_EMAIL"),
        help="Contact email for the SEC User-Agent (required by SEC; env SEC_CONTACT_EMAIL).",
    )
    parser.add_argument("--sec-per-form", type=int, default=2, help="Filings per form per company.")
    parser.add_argument("--force", action="store_true", help="Re-download existing files.")
    args = parser.parse_args(argv)

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    result = Result()
    for source in manifest["sources"]:
        if args.departments and source["department"] not in args.departments:
            continue
        if source.get("large") and not args.include_large:
            result.skipped.append(f"{source['id']} (large; use --include-large)")
            continue
        print(f"[{source['department']}] {source['id']}")
        kind = source["kind"]
        if kind == "file":
            user_agent = BROWSER_UA if source.get("browser_user_agent") else DEFAULT_UA
            download_one(
                args.output,
                source,
                source["id"],
                source["title"],
                source["url"],
                source["filename"],
                user_agent,
                args.force,
                result,
            )
        elif kind == "sec_filings":
            if not args.sec_contact:
                result.skipped.append(f"{source['id']} (needs --sec-contact)")
                continue
            handle_sec(args.output, source, args.sec_contact, args.sec_per_form, args.force, result)
        elif kind == "zip_pdfs":
            handle_zip_pdfs(args.output, source, args.cuad_limit, args.force, result)
        else:
            result.failed.append(f"{source['id']}: unknown kind {kind!r}")

    print(
        f"\nDownloaded {len(result.downloaded)}, skipped {len(result.skipped)}, "
        f"failed {len(result.failed)}. Output: {args.output}"
    )
    for item in result.skipped:
        if "(" in item:
            print(f"  skipped: {item}")
    for item in result.failed:
        print(f"  failed: {item}", file=sys.stderr)
    return 1 if result.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

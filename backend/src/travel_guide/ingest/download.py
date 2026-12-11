"""Download the English Wikivoyage dump (pages-articles) into <DATA_DIR>/raw, checked by sha1.

python -m travel_guide.ingest.download [--date YYYYMMDD] [--force]

Reads the dump's published sha1 list, then fetches the dated file (never the `latest` alias, so a
new dump appearing mid-download can't mix files). A file already on disk with the right sha1 is
kept, including one saved earlier under the `latest` name. Uses the dump only, never the live site.
"""

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener

from travel_guide.config import get_settings

BASE_URL = "https://dumps.wikimedia.org/enwikivoyage"
# Wikimedia's User-Agent policy: a descriptive name plus a contact point (a website is accepted);
# generic library agents such as plain "Python-urllib" may be blocked.
USER_AGENT = (
    "TravelGuideIngestBot/0.1 (https://github.com/danielbrog/travel-rag-assistant) "
    f"Python-urllib/{sys.version_info.major}.{sys.version_info.minor}"
)
LEGACY_NAME = "enwikivoyage-latest-pages-articles.xml.bz2"
CHUNK_BYTES = 1 << 20
TIMEOUT_SECONDS = 60
_DATE = re.compile(r"\d{8}")
# "<sha1>  enwikivoyage-20261201-pages-articles.xml.bz2" (not -multistream, not the index)
_SUMS_LINE = re.compile(r"([0-9a-f]{40})\s+\*?enwikivoyage-(\d{8})-pages-articles\.xml\.bz2")


class DownloadError(Exception):
    pass


class _HttpsOnlyRedirects(HTTPRedirectHandler):
    """Refuse a redirect to plain HTTP before it is followed, not after."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise DownloadError(f"redirected to a non-HTTPS URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


urlopen = build_opener(_HttpsOnlyRedirects).open


@dataclass(frozen=True)
class DumpRef:
    date: str
    sha1: str

    @property
    def filename(self) -> str:
        return f"enwikivoyage-{self.date}-pages-articles.xml.bz2"

    @property
    def url(self) -> str:
        return f"{BASE_URL}/{self.date}/{self.filename}"


def sums_url(date: str | None = None) -> str:
    if date is None:
        return f"{BASE_URL}/latest/enwikivoyage-latest-sha1sums.txt"
    if not _DATE.fullmatch(date):
        raise DownloadError(f"dump date must be YYYYMMDD, got {date!r}")
    return f"{BASE_URL}/{date}/enwikivoyage-{date}-sha1sums.txt"


def parse_sums(text: str) -> DumpRef:
    """Pick the pages-articles line out of a sha1sums file."""
    refs = [
        DumpRef(date=m.group(2), sha1=m.group(1))
        for line in text.splitlines()
        if (m := _SUMS_LINE.fullmatch(line.strip()))
    ]
    if len(refs) != 1:
        raise DownloadError(f"expected one pages-articles line in the sha1 list, found {len(refs)}")
    return refs[0]


def _open(url: str):
    if not url.startswith("https://"):
        raise DownloadError(f"refusing a non-HTTPS URL: {url}")
    response = urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=TIMEOUT_SECONDS)
    if not response.geturl().startswith("https://"):
        response.close()
        raise DownloadError(f"redirected to a non-HTTPS URL: {response.geturl()}")
    return response


def fetch_ref(date: str | None = None) -> DumpRef:
    with _open(sums_url(date)) as response:
        return parse_sums(response.read(1_000_000).decode("utf-8"))


def file_sha1(path: Path) -> str:
    digest = hashlib.sha1(usedforsecurity=False)
    with path.open("rb") as f:
        while chunk := f.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_dump(raw_dir: Path, ref: DumpRef, force: bool = False) -> tuple[Path, str]:
    """Make sure raw_dir holds the dump `ref` names. Returns (path, what happened)."""
    target = raw_dir / ref.filename
    if not force:
        if target.is_file() and file_sha1(target) == ref.sha1:
            return target, "up to date"
        legacy = raw_dir / LEGACY_NAME
        if legacy.is_file() and file_sha1(legacy) == ref.sha1:
            legacy.replace(target)
            return target, f"adopted {LEGACY_NAME}"

    raw_dir.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha1(usedforsecurity=False)
    try:
        with _open(ref.url) as response, part.open("wb") as out:
            while chunk := response.read(CHUNK_BYTES):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != ref.sha1:
            raise DownloadError(f"sha1 mismatch for {ref.filename}; nothing was saved")
        part.replace(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return target, "downloaded"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", help="a dated dump (YYYYMMDD) instead of the latest one")
    parser.add_argument("--force", action="store_true", help="download even if the file is there")
    args = parser.parse_args(argv)
    try:
        ref = fetch_ref(args.date)
        print(f"dump {ref.date}: checking {get_settings().data_dir / 'raw'}", file=sys.stderr)
        path, outcome = ensure_dump(get_settings().data_dir / "raw", ref, force=args.force)
    except (DownloadError, OSError) as exc:  # URLError and HTTPError are OSErrors
        print(f"download failed: {exc}", file=sys.stderr)
        return 1
    print(f"{outcome}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

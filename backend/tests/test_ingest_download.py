import hashlib
import io
from urllib.error import URLError

import pytest

from travel_guide.config import get_settings
from travel_guide.ingest import download
from travel_guide.ingest.download import (
    LEGACY_NAME,
    DownloadError,
    DumpRef,
    ensure_dump,
    parse_sums,
    sums_url,
)

DUMP_BYTES = b"pretend this is a compressed dump" * 1000
DUMP_SHA1 = hashlib.sha1(DUMP_BYTES).hexdigest()
REF = DumpRef(date="20261201", sha1=DUMP_SHA1)
SUMS = (
    f"{DUMP_SHA1}  enwikivoyage-20261201-pages-articles.xml.bz2\n"
    f"{'1' * 40}  enwikivoyage-20261201-pages-articles-multistream.xml.bz2\n"
    f"{'2' * 40}  enwikivoyage-20261201-pages-articles-multistream-index.txt.bz2\n"
)


class FakeResponse(io.BytesIO):
    def __init__(self, body: bytes, final_url: str):
        super().__init__(body)
        self.final_url = final_url

    def geturl(self) -> str:
        return self.final_url


@pytest.fixture
def served(monkeypatch):
    """Serve fake bodies by URL; records every requested URL and User-Agent."""
    bodies: dict[str, bytes] = {
        sums_url(): SUMS.encode(),
        REF.url: DUMP_BYTES,
    }
    requests: list[tuple[str, str]] = []

    def fake_urlopen(request, timeout):
        requests.append((request.full_url, request.get_header("User-agent")))
        return FakeResponse(bodies[request.full_url], request.full_url)

    monkeypatch.setattr(download, "urlopen", fake_urlopen)
    return bodies, requests


def test_parse_sums_picks_the_pages_articles_line():
    assert parse_sums(SUMS) == REF


@pytest.mark.parametrize("text", ["", SUMS + SUMS.splitlines()[0]])
def test_parse_sums_needs_exactly_one_line(text):
    with pytest.raises(DownloadError):
        parse_sums(text)


def test_sums_urls():
    assert sums_url().endswith("/latest/enwikivoyage-latest-sha1sums.txt")
    assert sums_url("20261101").endswith("/20261101/enwikivoyage-20261101-sha1sums.txt")
    assert REF.url == (
        "https://dumps.wikimedia.org/enwikivoyage/20261201/"
        "enwikivoyage-20261201-pages-articles.xml.bz2"
    )


@pytest.mark.parametrize("date", ["2026-12-01", "latest", "../../etc", "202612011"])
def test_bad_dates_are_rejected(date):
    with pytest.raises(DownloadError, match="YYYYMMDD"):
        sums_url(date)


def test_downloads_the_dated_file(tmp_path, served):
    _, requests = served
    path, outcome = ensure_dump(tmp_path, REF)
    assert outcome == "downloaded"
    assert path == tmp_path / "enwikivoyage-20261201-pages-articles.xml.bz2"
    assert path.read_bytes() == DUMP_BYTES
    assert requests[0][0] == REF.url
    assert requests[0][1].startswith("TravelGuideIngestBot/0.1 (https://github.com/")
    assert list(tmp_path.iterdir()) == [path]


def test_existing_matching_file_is_kept(tmp_path, served):
    _, requests = served
    (tmp_path / REF.filename).write_bytes(DUMP_BYTES)
    assert ensure_dump(tmp_path, REF)[1] == "up to date"
    assert requests == []


def test_legacy_latest_file_is_adopted(tmp_path, served):
    _, requests = served
    (tmp_path / LEGACY_NAME).write_bytes(DUMP_BYTES)
    path, outcome = ensure_dump(tmp_path, REF)
    assert outcome.startswith("adopted")
    assert path.read_bytes() == DUMP_BYTES
    assert not (tmp_path / LEGACY_NAME).exists()
    assert requests == []


def test_stale_legacy_file_is_left_alone(tmp_path, served):
    (tmp_path / LEGACY_NAME).write_bytes(b"an older dump")
    assert ensure_dump(tmp_path, REF)[1] == "downloaded"
    assert (tmp_path / LEGACY_NAME).read_bytes() == b"an older dump"


def test_force_downloads_again(tmp_path, served):
    _, requests = served
    (tmp_path / REF.filename).write_bytes(DUMP_BYTES)
    assert ensure_dump(tmp_path, REF, force=True)[1] == "downloaded"
    assert len(requests) == 1


def test_checksum_mismatch_saves_nothing(tmp_path, served):
    bodies, _ = served
    bodies[REF.url] = b"corrupted"
    with pytest.raises(DownloadError, match="sha1 mismatch"):
        ensure_dump(tmp_path, REF)
    assert list(tmp_path.iterdir()) == []


def test_non_https_redirect_is_refused(tmp_path, monkeypatch):
    def fake_urlopen(request, timeout):
        return FakeResponse(DUMP_BYTES, "http://mirror.example/dump.xml.bz2")

    monkeypatch.setattr(download, "urlopen", fake_urlopen)
    with pytest.raises(DownloadError, match="non-HTTPS"):
        ensure_dump(tmp_path, REF)
    assert list(tmp_path.iterdir()) == []


def test_main_downloads_into_data_dir(data_dir, served, capsys):
    assert download.main([]) == 0
    assert (data_dir / "raw" / REF.filename).read_bytes() == DUMP_BYTES
    assert "downloaded" in capsys.readouterr().out


def test_main_reports_failures(capsys):
    assert download.main(["--date", "yesterday"]) == 1
    assert "YYYYMMDD" in capsys.readouterr().err


def test_redirect_to_http_is_refused_before_it_is_followed():
    handler = download._HttpsOnlyRedirects()
    request = download.Request(REF.url)
    with pytest.raises(DownloadError, match="non-HTTPS"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://mirror.example/x")
    followed = handler.redirect_request(request, None, 302, "Found", {}, "https://mirror.example/x")
    assert followed.full_url == "https://mirror.example/x"


def test_corrupt_existing_file_is_replaced(tmp_path, served):
    (tmp_path / REF.filename).write_bytes(b"half a dump")
    path, outcome = ensure_dump(tmp_path, REF)
    assert outcome == "downloaded"
    assert path.read_bytes() == DUMP_BYTES


class BrokenResponse(FakeResponse):
    def read(self, size=-1):
        if self.tell() > 0:
            raise ConnectionResetError("connection dropped")
        return super().read(size)


def test_failure_mid_download_leaves_no_part_file(tmp_path, monkeypatch):
    def fake_urlopen(request, timeout):
        return BrokenResponse(DUMP_BYTES * 100, request.full_url)

    monkeypatch.setattr(download, "urlopen", fake_urlopen)
    with pytest.raises(ConnectionResetError):
        ensure_dump(tmp_path, REF)
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def test_main_reports_a_network_error(data_dir, monkeypatch, capsys):
    def fake_urlopen(request, timeout):
        raise URLError("no route to host")

    monkeypatch.setattr(download, "urlopen", fake_urlopen)
    assert download.main([]) == 1
    assert "download failed" in capsys.readouterr().err


def test_main_passes_date_and_force(data_dir, served, capsys):
    bodies, requests = served
    bodies[sums_url("20261201")] = SUMS.encode()
    raw = data_dir / "raw"
    raw.mkdir()
    (raw / REF.filename).write_bytes(DUMP_BYTES)
    assert download.main(["--date", "20261201", "--force"]) == 0
    assert [url for url, _ in requests] == [sums_url("20261201"), REF.url]
    assert "downloaded" in capsys.readouterr().out

# 0011. Downloading the dump and selecting Canadian articles

- Status: Accepted
- Date: 2026-12-10

## Context

Ingestion starts from the English Wikivoyage dump ([0001](0001-wikivoyage-as-data-source.md)): one bz2-compressed XML file of about 130 MB holding about 81,000 pages, of which about 35,000 are articles in the main namespace. Only Canadian articles are kept. Wikivoyage has no "country" field: each article names its parent region with `{{IsPartOf|Parent}}`, so a page is Canadian when its chain of parents reaches `Canada`. Canada also has super-regions between the country and some provinces (Atlantic Canada, Prairies, Northern Canada), so a province is not always the second step of the path.

## Decision

- **Download:** `python -m travel_guide.ingest.download` reads the dump's published sha1 list, then fetches the **dated** file (`/enwikivoyage/<date>/…`) rather than the `latest` alias, so a new dump appearing mid-download can't mix files. The date must be eight digits and the file name is built from it. It streams to a `.part` file while hashing, renames it only when the sha1 matches, and keeps a file already on disk with the right sha1. HTTPS only. The User-Agent names the project and its public repository, as Wikimedia's User-Agent policy asks (generic library agents may be blocked). Standard library only.
- **Reading the dump:** the standard library's `xml.etree.ElementTree.iterparse` streams it page by page, clearing each page after use, so memory stays flat. The file comes from Wikimedia over HTTPS and is checked against its published sha1, and Python's expat parser does not fetch external entities and limits entity expansion, so `defusedxml` isn't added. `mwxml` isn't used: it adds several packages for about 40 lines of code.
- **Selection rules:**
  - The first `{{IsPartOf}}` on a page wins. HTML comments are ignored; underscores, `#anchors` and a trailing `/` in the target are normalised away; redirects are followed (at most 5 hops).
  - A chain counts only if it reaches `Canada`. Loops, missing parents and chains deeper than 12 are dropped.
  - `Canada` itself is included.
  - Pages without `{{IsPartOf}}` are out of scope for now. That includes Canada-wide travel topics such as "Driving in Canada", which use other templates.
  - One pass is enough to select: a cheap regex finds the parent, so the full wikitext parser (next slice) only runs on Canadian pages.
- **Province:** the first element of the region path after `Canada` that is one of the 13 provinces and territories, ignoring case and accents. `Canada`, the super-regions and national pages (for example a park that crosses a provincial border) get no province on purpose.
- **Article type vocabulary:** the status template's suffix as Wikivoyage writes it (`city`, `region`, `park`, `itinerary`, `topic`, …), so travel topics are `topic`.
- **Checking:** `python -m travel_guide.ingest.canada` prints counts per province, the articles with no province, Canadian-looking pages that were dropped and missing parents. The count is printed next to the count from the last dump checked by hand (2026-12-01: 1,245 Canadian articles) for a person to compare; there is no tolerance threshold. The only warning is a province or territory with no articles, which means the selection broke. Tests never check real-dump figures: they use a small synthetic fixture.

## Alternatives considered

- **Download `latest` directly:** simpler, but the alias can move to a new dump between reading the checksum and finishing the download.
- **Parse every page with mwparserfromhell to find its parent:** more robust to unusual markup, but much slower over 81,000 pages, for a field a regex finds reliably. A missed parent shows up in the summary.
- **Province as the second element of the path:** wrong for every province under a super-region.
- **Follow `{{PartOfTopic}}` and similar templates too:** would bring in Canada-wide topics, but their parents are topics, not places, and they need their own rules. Left for later.

## Consequences

- Selection is reproducible from a dated dump, and the summary shows quickly when Wikivoyage's structure changes.
- Canada-wide travel topics without `{{IsPartOf}}` are missing until a later change adds them.
- The parser slice builds on the same index, so a page's region path and province are decided in one place.

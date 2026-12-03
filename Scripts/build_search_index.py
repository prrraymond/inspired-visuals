#!/usr/bin/env python3
"""
Freeze the search index, and report what the library cannot yet answer.

    python3 Scripts/build_search_index.py                 # bundle only, offline
    python3 Scripts/build_search_index.py --coverage      # + read Notion for the report

Writes gallery/bundle/search_index.json -- one document per catalogued template,
each tag carrying its provenance (see gallery/search_index.py). Renders every
template's demo once to measure it, so it runs where the bundle is, in a second.

`--coverage` also reads the Viz library in Notion (746 reference designs, most
with no template) and writes docs/search-coverage.md: which chart families people
can be shown as references but cannot yet build. That is the queue for Stage C,
ordered by how much of the reference library each missing family represents. It
never puts a reference row into the search index: a reference is someone else's
published chart, not something this tool can draw.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gallery"))
sys.path.insert(0, str(ROOT / "gallery" / "bundle" / "lib"))

import bundle                                                    # noqa: E402
import catalog                                                   # noqa: E402
import search_index                                              # noqa: E402
import taxonomy                                                  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coverage", action="store_true",
                    help="read Notion and write docs/search-coverage.md")
    args = ap.parse_args()

    data = bundle.entries()
    chartids = [c for c in catalog.ORDER if bundle.template(c) is not None]
    index = search_index.build(
        chartids=chartids,
        template_of=bundle.template,
        preview_ok=lambda c: bundle.preview(c) is not None,
        notion_of=lambda c: data.get(c),
    )
    search_index.FROZEN.write_text(json.dumps(index, indent=1, sort_keys=True))
    ready = sum(1 for d in index["docs"] if d["readiness"]["key"] == "ready")
    print(f"wrote {search_index.FROZEN.relative_to(ROOT)}: {len(index['docs'])} documents, "
          f"{ready} ready, hash {index['source_hash']}")
    for d in index["docs"]:
        fam = (d["family"] or {}).get("key")
        print(f"  {d['id']:24s} {fam or '?':16s} intents={[t['key'] for t in d['intents']][:4]} "
              f"styles={[t['key'] for t in d['styles']]}")

    if args.coverage:
        write_coverage(index)
    return 0


def write_coverage(index: dict) -> None:
    import library
    import requests
    pages = library._query({"page_size": 100}, requests.Session())
    have = collections.Counter(f for d in index["docs"] for f in d["families"][:1])
    refs = collections.Counter()
    unmapped = collections.Counter()
    for p in pages:
        types = library._multi(p["properties"].get("Viz type"))
        fam = None
        for t in types:
            fam = _match(t)
            if fam:
                break
        if fam:
            refs[fam] += 1
        else:
            unmapped[", ".join(types) or "(none)"] += 1

    lines = [f"# Search coverage — {dt.date.today().isoformat()}", "",
             f"{len(pages)} reference designs in the Viz library; "
             f"{len(index['docs'])} usable templates.", "",
             "Families people may search for, by how many reference designs exist and "
             "how many templates can draw them. A family with references and no template "
             "is a search that can only say *not yet*.", "",
             "| Family | References | Templates |", "|---|---:|---:|"]
    for fam, n in refs.most_common():
        lines.append(f"| {taxonomy.label('family', fam)} | {n} | {have.get(fam, 0)} |")
    lines += ["", "Viz types the taxonomy does not map (non-charts, mostly):", ""]
    for t, n in unmapped.most_common(25):
        lines.append(f"- {t}: {n}")
    out = ROOT / "docs" / "search-coverage.md"
    out.write_text("\n".join(lines) + "\n")
    print(f"wrote {out.relative_to(ROOT)}")


def _match(viz_type: str) -> str | None:
    t = viz_type.lower().replace("graph", "chart").replace("plot", "chart")
    best = None
    for key, fam in taxonomy.FAMILIES.items():
        for alias in [fam["label"].lower()] + fam["aliases"]:
            alias = alias.replace("plot", "chart")
            if alias in t and (best is None or len(alias) > best[1]):
                best = (key, len(alias))
    return best[0] if best else None


if __name__ == "__main__":
    raise SystemExit(main())

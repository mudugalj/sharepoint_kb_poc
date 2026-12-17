"""Code-based identifier scanner.

1. Learns an identifier lexicon from the data itself (values of columns such as `report`).
2. Adds regex identifiers (validation rule ids, standard tags, incident ids, ...).
3. Counts identifier hits per file -> file_identifiers (the link table used for relations,
   exact-match boosts and the Browse facet).
"""
from __future__ import annotations

import re
from collections import Counter

from .config import SETTINGS
from .extract import Section

ID = SETTINGS["identifiers"]
VALUE_RX = re.compile(r"^[A-Z][A-Z0-9]{0,5}(?:_[A-Z0-9]{1,8}){0,4}$")


def learn_lexicon(conn, file_path: str, sections: list[Section]) -> int:
    added = 0
    cols = {c.lower(): t for t, names in ID["lexicon_columns"].items() for c in names}
    for sec in sections:
        if sec.kind != "table" or not sec.header:
            continue
        for ci, h in enumerate(sec.header):
            id_type = cols.get(h.strip().lower())
            if not id_type:
                continue
            values = set()
            for r in sec.rows:
                if ci < len(r):
                    for v in re.split(r"[,;\s]+", r[ci]):
                        if v and len(v) <= ID["max_lexicon_value_len"] and VALUE_RX.match(v) and any(ch.isdigit() for ch in v):
                            values.add(v)
            for v in values:
                cur = conn.execute("INSERT OR IGNORE INTO identifier_lexicon(identifier,id_type,source) VALUES (?,?,?)",
                                   (v, id_type, file_path))
                added += cur.rowcount
    return added


class Matcher:
    def __init__(self, lexicon: dict[str, str]):
        self.lexicon = lexicon
        vals = sorted(lexicon, key=len, reverse=True)
        self.lex_rx = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(map(re.escape, vals)) + r")(?![A-Za-z0-9])") if vals else None
        self.patterns = {t: re.compile(p) for t, p in ID["patterns"].items()}

    def find(self, text: str) -> Counter:
        c: Counter = Counter()
        if self.lex_rx:
            for m in self.lex_rx.finditer(text):
                c[(m.group(1), self.lexicon[m.group(1)])] += 1
        for t, rx in self.patterns.items():
            for m in rx.finditer(text):
                val = re.sub(r"\s+", " ", m.group(0))
                c[(val, t)] += 1
        return c


def load_matcher(conn) -> Matcher:
    # read-only: used on the question path too. Codes must contain a digit (learn_lexicon only adds those),
    # the GLOB also ignores generic words (XML, SQL, D) left by older scans.
    lex = {r["identifier"]: r["id_type"] for r in
           conn.execute("SELECT identifier, id_type FROM identifier_lexicon WHERE identifier GLOB '*[0-9]*'")}
    return Matcher(lex)


def scan_file_identifiers(conn, matcher: Matcher, file_id: int, name: str) -> list[tuple[str, str, int]]:
    c: Counter = Counter()
    # identifiers in the file name count heavily: MAS610_FS_B1_2.xlsx is *about* B1_2
    stem = name.rsplit(".", 1)[0]
    in_name = set(matcher.find(stem))
    for (text,) in conn.execute("SELECT text FROM chunks WHERE file_id=?", (file_id,)):
        c.update(matcher.find(text))
    conn.execute("DELETE FROM file_identifiers WHERE file_id=?", (file_id,))
    for k in in_name:
        c[k] += 0  # make sure name identifiers are present even with no content hits
    items = [(ident, t, n) for (ident, t), n in c.most_common()]
    conn.executemany("INSERT OR REPLACE INTO file_identifiers(file_id,identifier,id_type,hits,in_name) VALUES (?,?,?,?,?)",
                     [(file_id, i, t, n, int((i, t) in in_name)) for i, t, n in items])
    return items


def detect_in_query(conn, text: str) -> list[str]:
    m = load_matcher(conn)
    return [ident for (ident, _t), _n in m.find(text).most_common()]

"""Retrieval check on inputs/eval_questions.json: is the evidence in the top-k passages? (no Claude calls)"""
import json, re, sys
from kb.db import connect
from kb.identifiers import detect_in_query
from kb.qa import retrieve

conn = connect()
leak = [r[0] for r in conn.execute("SELECT id FROM files WHERE name='eval_questions.json'")]
qs = json.load(open("sample_docs/mas610_doc_workbench/inputs/eval_questions.json"))
hit = 0
for q in qs:
    plan = {"understood_question": q["question"], "identifiers": detect_in_query(conn, q["question"]),
            "search_queries": [], "candidate_files": [], "domains": [], "exclude_file_ids": leak}
    chunks, _ = retrieve(conn, plan)
    text = "\n".join(c["text"] for c in chunks)
    need = [m for m in q.get("must_have", [])]
    ok = all(re.search(m, text, re.I) for m in need)
    hit += ok
    print(f"{'OK ' if ok else 'MISS'} {q['id']:4} {q['category'][:14]:14} need={need} top={chunks[0]['name'] if chunks else '-'}")
print(f"\n{hit}/{len(qs)} questions have all must-have facts in the retrieved passages")

"""Command line (same engine as the web UI):

  python -m kb.cli status                      what is configured, counts, last scan, remote sync state
  python -m kb.cli scan [--inventory-only]     incremental rescan (polls OneDrive/SharePoint first when connected)
  python -m kb.cli login | logout | sync       remote sign-in (device code) and sync
  python -m kb.cli files [q] | search q        file search / content search
  python -m kb.cli ask "question" [--yes]      plan -> approve -> streamed answer with sources, reuse of liked answers
  python -m kb.cli feedback ID like|dislike    rate an answer (liked answers are reused)
  python -m kb.cli quality                     metadata quality checks
  python -m kb.cli serve [--port]              web UI

Profiles: set KB_PROFILE=org to use config/settings.org.yaml on top of config/settings.yaml."""
from __future__ import annotations

import argparse
import json
import sys

from .db import connect, init_db


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kb")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="inventory, extract, tag, dedupe and index the source root")
    s.add_argument("--inventory-only", action="store_true")
    s.add_argument("--retag", action="store_true", help="re-tag every file (uses the tag cache when content is unchanged)")
    s.add_argument("--reextract", action="store_true", help="re-read every file")
    s.add_argument("--root", help="override source root")
    f = sub.add_parser("files", help="file search (name, path, summary, tags)")
    f.add_argument("q", nargs="?", default="")
    f.add_argument("--domain"); f.add_argument("--doc-type"); f.add_argument("--relevance")
    c = sub.add_parser("search", help="content search")
    c.add_argument("q")
    c.add_argument("--limit", type=int, default=10)
    a = sub.add_parser("ask", help="plan -> approve -> answer in the terminal")
    a.add_argument("q")
    a.add_argument("--yes", action="store_true", help="approve the plan without asking")
    a.add_argument("--fresh", action="store_true", help="do not offer saved answers")
    sub.add_parser("quality", help="metadata quality summary")
    sub.add_parser("status", help="configuration, counts, last scan and remote sync state")
    sub.add_parser("login", help="sign in to OneDrive / SharePoint (device code)")
    sub.add_parser("logout", help="remove the saved OneDrive / SharePoint sign-in")
    y = sub.add_parser("sync", help="poll OneDrive / SharePoint, rescan changed files, pull edits, push metadata")
    y.add_argument("--full", action="store_true", help="list everything again instead of only changes")
    fb = sub.add_parser("feedback", help="like / dislike an answer (liked answers are reused for the same question)")
    fb.add_argument("qa_id", type=int); fb.add_argument("value", choices=["like", "dislike", "clear"]); fb.add_argument("--note", default="")
    v = sub.add_parser("serve", help="run the web UI")
    v.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    init_db()

    if args.cmd == "scan":
        from pathlib import Path
        from .scan import Progress, run_scan
        if _signed_in() and not args.inventory_only and not args.root:
            from .remote_sync import sync
            st = sync(progress=Progress(print), force_retag=args.retag, force_reextract=args.reextract)
            print(json.dumps(st, indent=1, default=str))
            return
        stats = run_scan(inventory_only=args.inventory_only, force_retag=args.retag, force_reextract=args.reextract,
                         root=Path(args.root).resolve() if args.root else None)
        print(json.dumps({k: v for k, v in stats.items() if k not in ("inventory_ids", "quality")}, indent=1, default=str))
    elif args.cmd == "status":
        from .config import PROFILE, SETTINGS, has_api_key, remote_mode, source_root
        from .scan import counts
        conn = connect()
        last = conn.execute("SELECT finished, stats FROM scans ORDER BY id DESC LIMIT 1").fetchone()
        print(f"profile      {PROFILE or 'default'}\nsource root  {source_root()}\ndatabase     {SETTINGS['db_path']}")
        print(f"remote       {remote_mode()}" + (f" (signed in)" if _signed_in() else ""))
        print(f"Claude       {'API key set' if has_api_key() else 'no API key (rules-only tagging, passages instead of answers)'}")
        print(f"last scan    {last['finished'] if last else 'never'}")
        print("counts       " + json.dumps(counts(conn).get("relevance", {})))
    elif args.cmd == "login":
        import time
        from .graph import auth
        flow = auth().start_device_flow()
        print(f"Open {flow['verification_uri']} and enter the code {flow['user_code']} (waiting...)")
        while auth().flow and not auth().flow_error:
            time.sleep(2)
        print("Signed in as", (auth().account() or {}).get("username") or f"- failed: {auth().flow_error}")
    elif args.cmd == "logout":
        from .graph import auth
        auth().sign_out()
        print("Signed out; the saved sign-in was removed from this computer.")
    elif args.cmd == "sync":
        from .remote_sync import sync
        from .scan import Progress
        if not _signed_in():
            print("Not signed in (or remote.mode is none). Run: python -m kb.cli login"); return
        print(json.dumps(sync(full=args.full, progress=Progress(print)), indent=1, default=str))
    elif args.cmd == "feedback":
        from .qa import set_feedback
        print(set_feedback(args.qa_id, "" if args.value == "clear" else args.value, args.note))
    elif args.cmd == "files":
        from .search import file_search
        res = file_search(connect(), args.q, {"domain": args.domain, "doc_type": args.doc_type, "relevance": args.relevance})
        print(f"{res['total']} files")
        for it in res["items"]:
            print(f"#{it['id']:<4} {it['kb_relevant'] or '-':6} {it['primary_domain'] or '':14} {it['doc_type'] or '':22} {it['path']}")
    elif args.cmd == "search":
        from .identifiers import detect_in_query
        from .search import content_search
        conn = connect()
        for h in content_search(conn, args.q, limit=args.limit, identifiers=detect_in_query(conn, args.q)):
            print(f"{h['score']:8.2f}  {h['path']}  [{h['locator']}]\n          {h['snip'][:220]}")
    elif args.cmd == "quality":
        from .quality import summary
        for r in summary(connect()):
            print(f"{r['count']:5}  {r['flag']:26} {r['help']}")
    elif args.cmd == "ask":
        from .qa import answer_events, plan_events
        from .qa import reuse
        plan, saved = None, None
        for ev in plan_events(args.q, skip_reuse=args.fresh):
            if ev["event"] == "thinking":
                sys.stdout.write(ev["data"]); sys.stdout.flush()
            elif ev["event"] == "step":
                print(f"\n- {ev['data']['label']}: {ev['data']['detail']}")
            elif ev["event"] == "plan":
                plan = ev["data"]
            elif ev["event"] == "reuse":
                saved = ev["data"]
            elif ev["event"] == "notice":
                print("\nNOTE", ev["data"])
            elif ev["event"] == "error":
                print("ERROR", ev["data"]); return
        if saved:
            print(f"\n\nA liked answer exists: #{saved['qa_id']} \"{saved.get('approved_question') or saved['question']}\" ({saved['method']})")
            if args.yes or input("Use the saved answer (no tokens)? [Enter = yes, n = answer fresh]: ").strip().lower() not in ("n", "no"):
                r = reuse(saved["qa_id"], args.q, saved["method"], saved.get("score"))
                print("\n" + "".join(s["text"] + "".join(f"[{c}]" for c in s["cites"]) for s in r["segments"]))
                print("\nSOURCES"); [print(f"  [{s_['n']}] {s_['path']} | {s_['locator']}") for s_ in r["sources"]]
                print(f"\n(answer #{r['qa_id']}, reused from #{r['reused_from']}; rate it: python -m kb.cli feedback {r['qa_id']} like|dislike)")
                return
            if not plan:
                return main(["ask", args.q, "--fresh"] + (["--yes"] if args.yes else []))
        print("\n\nPLAN\n  Question:", plan["understood_question"])
        for c in plan["candidate_files"]:
            print(f"  - #{c['file_id']} {c['path']}: {c['why']}")
        print("  Queries:", plan["search_queries"])
        if not args.yes:
            r = input("\nApprove? [Enter = yes, or type a corrected question]: ").strip()
            if r:
                return main(["ask", r])
        for ev in answer_events(plan, args.q):
            if ev["event"] == "text":
                sys.stdout.write(ev["data"]); sys.stdout.flush()
            elif ev["event"] == "step":
                print(f"- {ev['data']['label']}: {ev['data']['detail']}")
            elif ev["event"] == "final":
                print("\n\nSOURCES")
                for s_ in ev["data"]["sources"]:
                    print(f"  [{s_['n']}] {s_['path']} | {s_['locator']}")
                if ev["data"].get("qa_id"):
                    print(f"\n(answer #{ev['data']['qa_id']}; rate it: python -m kb.cli feedback {ev['data']['qa_id']} like|dislike)")
            elif ev["event"] == "notice":
                print("\nNOTE", ev["data"])
            elif ev["event"] == "metrics" and ev["data"].get("judge"):
                j = ev["data"]["judge"]; d = ev["data"].get("delivery", {})
                print(f"metrics: grounding {ev['data']['grounding']} · judge C{j['completeness']}/R{j['relevancy']}/G{j['groundedness']} · "
                      f"first token {d.get('time_to_first_answer_token_ms')} ms · {d.get('input_tokens')}+{d.get('output_tokens')} tokens · ${d.get('cost_usd')}")
            elif ev["event"] == "error":
                print("ERROR", ev["data"])
    elif args.cmd == "serve":
        import uvicorn
        uvicorn.run("kb.server:app", host="127.0.0.1", port=args.port)


def _signed_in() -> bool:
    from .config import remote_mode
    if remote_mode() not in ("onedrive", "sharepoint"):
        return False
    from .graph import auth, client_id
    return bool(client_id()) and auth().account() is not None


if __name__ == "__main__":
    main()

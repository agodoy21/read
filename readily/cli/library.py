"""Commands for the policy library and the web pages: load, search, commitments, tag, demo, serve."""

from __future__ import annotations

import argparse
import logging
import os
from collections import Counter
from pathlib import Path

from readily import wiring
from readily.cli.common import add_extras, progress, progress_done
from readily.core.ingest import POLICY_SECTIONS, PdfLoader, Sectioner, sentences
from readily.core.search import KeywordRetriever
from readily.core.tags import SentenceTagger
from readily.infra.store import Store

log = logging.getLogger(__name__)
THIS_MACHINE = ("127.0.0.1", "localhost", "::1")


def register(commands) -> None:
    parser = commands.add_parser("load", help="add a folder of policies to the library")
    parser.add_argument("folder", type=Path)
    parser.set_defaults(handler=load)

    parser = commands.add_parser("search", help="search current policies")
    parser.add_argument("query")
    parser.set_defaults(handler=search)

    parser = commands.add_parser("commitments", help="read every loaded policy into its commitments afresh, one sentence at a time (no model)")
    parser.set_defaults(handler=commitments)

    parser = commands.add_parser("tag", help="tag every policy sentence once with the decision model, and report what the heading rule leaves out")
    parser.add_argument("--limit", type=int, default=0, help="tag only this many policies; 0 means all")
    parser.set_defaults(handler=tag)

    parser = commands.add_parser("demo", help="add a small invented library and review, to try the web pages")
    parser.set_defaults(handler=demo)

    parser = commands.add_parser("serve", help="open the web pages")
    add_extras(parser)
    parser.add_argument("--host", default="127.0.0.1", help="the address to listen on; 0.0.0.0 on a server")
    parser.add_argument("--port", type=int, default=8787)
    parser.set_defaults(handler=serve)


def load(args: argparse.Namespace, store: Store) -> None:
    library, loader, outcomes, skipped = wiring.library(store), PdfLoader(), Counter(), []
    for path in sorted(args.folder.rglob("*.pdf")):
        document = loader.load(path)
        if document.policy is None:
            skipped.append(path.name)
        else:
            outcomes[library.add(document)] += 1
    current = library.current()
    print(", ".join(f"{count} {outcome}" for outcome, count in outcomes.items()) or "nothing added")
    print(f"{len(current)} current policies; {sum('Medi-Cal' in p.policy.programs for p in current)} apply to Medi-Cal; {sum(not p.policy.programs for p in current)} do not state a program")
    for name in skipped:
        print(f"skipped, no policy header: {name}")


def search(args: argparse.Namespace, store: Store) -> None:
    for passage in KeywordRetriever(store).search(args.query, limit=5):
        policy = store.document(passage.document_id).policy
        print(f"\n{policy.number} p{passage.page} [{passage.section}] {policy.title}\n  {passage.text[:300]!r}")


def commitments(args: argparse.Namespace, store: Store) -> None:
    read = wiring.library(store).fill_commitments(afresh=True)
    counts = store.commitment_counts()
    print(f"policies read now {read}   policies with commitments {len(counts)}   commitments {sum(counts.values())}")


def tag(args: argparse.Namespace, store: Store) -> None:
    """Tag the sentences of every current policy, then count the commitments the heading rule leaves out."""
    tagger = SentenceTagger(wiring.decision_model(), store)
    policies = store.current_policies()[: args.limit or None]
    kept, everything = Sectioner(keep=POLICY_SECTIONS), Sectioner()
    new = hidden = 0
    for done, policy in enumerate(policies, start=1):
        progress(f"tagging {done} of {len(policies)}")
        outside = [p for p in everything.passages(policy) if p.section not in POLICY_SECTIONS]
        new += tagger.tag([*kept.passages(policy), *outside])
        hidden += sum(1 for p in outside for s in sentences(p.text) if (t := tagger.of(s)) and t.commits >= 0.7)
    progress_done()
    print(f"policies {len(policies)}   sentences newly tagged {new}   tags on file {store.tagged()}")
    print(f"outside the three searched headings, sentences rated as a plan commitment: {hidden}")


def demo(args: argparse.Namespace, store: Store) -> None:
    from readily.demo import seed  # only this command needs the invented data

    form = seed(store, wiring.library(store))
    print(f"demo review ready: /reviews/{form.id}")


def serve(args: argparse.Namespace, store: Store) -> None:
    import uvicorn  # only this command needs the web server

    from readily.web.app import create_app

    password = os.environ.get("READILY_PASSWORD")
    if args.host not in THIS_MACHINE and not password:  # her choice to make, and worth one line in the log
        log.warning("serving on %s with no password: anyone with the address can read the policies and spend the model key. Set READILY_PASSWORD to ask for one", args.host)
    uvicorn.run(create_app(store, parts=args.parts, password=password), host=args.host, port=args.port)

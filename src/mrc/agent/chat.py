"""Talk to the agent from a terminal, one session across turns (project.md D43). The same turns the UI will make, without the UI.

    python -m mrc.agent.chat                                   # interactive: type a question, then follow-ups, what-ifs, answers
    python -m mrc.agent.chat --say "Is Delta ready?" --say "Delta A"        # scripted turns of one new session
    python -m mrc.agent.chat --session 3f9a1c2b7d10 --say "And for Beta?"   # continue a saved session

Each turn writes a trace in results/traces/ and the session is saved to results/sessions/<id>.json after it. A clarifying question ends
a turn; your next message is its answer. Needs an LLM key (see CLAUDE.md).
"""

from __future__ import annotations

import argparse
import os
import sys

from dotenv import load_dotenv

from mrc.agent import agent
from mrc.agent.config import load_config, world_as_of
from mrc.agent.models import AgentResult
from mrc.agent.session import Session
from mrc.baselines import llm_client
from mrc.tracing.tracer import DEFAULT_OUT_DIR, Tracer


def render(result: AgentResult) -> str:
    """A turn's result as text: the card above the fold, then the detail."""
    if result.outcome == "clarify":
        return f"QUESTION: {result.question_for_user}"
    card = result.card
    if card is None:
        return f"({result.outcome})"
    out = [f"[{card.verdict} | confidence {card.confidence}] {card.headline}"]
    out += [f"  {k.label}: {k.text}" + ("  <- the answer" if k.headline else "") for k in card.key_numbers]
    out += [f"  - {line}" for line in card.why]
    if card.what_if:
        w = card.what_if
        out += [f"  WHAT IF: {w.hypothesis}", f"    earlier answer: {w.base_verdict}: {w.base_headline}", f"    difference: {w.delta}"]
    if card.actions:
        out.append("  ACTIONS (ranked):")
        for n, a in enumerate(card.actions, start=1):
            extras = [x for x in (f"act by {a.act_by}" if a.act_by else "", f"approval: {a.approval}" if a.approval else "",
                                  f"owner: {a.owner_role}" if a.owner_role else "", *a.conditions) if x]
            out.append(f"    {n}. {a.kind} {a.target}" + (f" via {a.via}" if a.via else "") + f": {a.summary}" + (f" ({'; '.join(extras)})" if extras else ""))
    if card.do_nothing:
        out.append(f"  IF NOTHING IS DONE: {card.do_nothing.summary}")
    if card.escalation:
        out.append(f"  ESCALATION: {card.escalation}")
    if card.conflicts_and_caveats:
        out.append("  CAVEATS:")
        out += [f"    - {line[:300]}" for line in card.conflicts_and_caveats]
    if card.not_verified:
        out += [f"  NOT VERIFIED: {line}" for line in card.not_verified]
    return "\n".join(out)


def open_tracer(session: Session, text: str) -> Tracer:
    """The tracer for one turn of a session (the API opens it itself so it can stream the trace file while the turn runs)."""
    config = {"session": session.session_id, "turn": len(session.turns) + 1, "provider": os.environ.get("LLM_PROVIDER", "groq")}
    return Tracer(DEFAULT_OUT_DIR, question=text, system="b4", as_of=session.as_of, model=llm_client.model(),
                  prompt_versions=load_config().prompt_versions, config=config)


def say(session: Session, text: str) -> AgentResult:
    """One turn: a traced run, then the session saved."""
    with open_tracer(session, text) as tracer:
        result = agent.turn_sync(session, text, tracer)
    session.save()
    return result


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--session", help="id of a saved session to continue")
    parser.add_argument("--say", action="append", default=[], help="a message to send (repeat for several turns); none: interactive")
    args = parser.parse_args()
    session = Session.load(args.session) if args.session else Session.new(world_as_of())
    messages = list(args.say)
    print(f"session {session.session_id} (as of {session.as_of})")
    if session.pending:
        print(f"waiting for your answer to: {session.pending}")
    while True:
        if args.say:
            if not messages:
                break
            text = messages.pop(0)
            print(f"\n> {text}")
        else:
            try:
                text = input("\n> ").strip()
            except EOFError:
                break
            if text.lower() in ("", "quit", "exit"):
                break
        print(render(say(session, text)))
    print(f"\nsession {session.session_id} saved: {session.path}")


if __name__ == "__main__":
    main()

"""End-to-end evaluation: questions 1-44 through the real agent (Claude), several runs.

Run with:  python3 eval_e2e.py [--runs 3] [--workers 4]
Needs ANTHROPIC_API_KEY in the environment. Writes eval/results.json.

Scoring, strict to the answer key (test_questions_all.md):
- 1-35: correct only if the answer contains every MUST_CONTAIN fact AND at least one citation
  is an expected (doc_id, section) from eval_cases.py. The handbook FAQ (26.x) and Appendix D
  never count. An LLM judge (same model, separate call, which sees the expected answer) gives
  a second opinion. It is reported next to the keyword check and never changes the main score.
- 36-44: correct only if the reply is exactly the standard refusal with no citations. The
  "any" questions are asked under all three keys and must be refused under each. Q42 may
  instead be an answer that cites only handbook 17.7 and names none of the HR-only stages.

Keys and the audit log go to a temporary directory, so data/ and logs/ are not touched.
"""
import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # the models are already downloaded: no Hub calls

import argparse  # noqa: E402
import html  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import statistics  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from collections import defaultdict  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from contextvars import ContextVar  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="kb_e2e_"))
os.environ["KEY_STORE_PATH"] = str(TMP / "api_keys.json")
os.environ["AUDIT_LOG_PATH"] = str(TMP / "audit.jsonl")

import agent  # noqa: E402
from auth import create_key, verify  # noqa: E402
from config import NOT_FOUND_MESSAGE, llm_model  # noqa: E402
from eval_cases import ANSWERABLE, EXPECTED_ANSWER, MUST_CONTAIN, Q42_FORBIDDEN, REFUSALS  # noqa: E402
from service import MODE, TOP_K, section_id  # noqa: E402
from store import rerank_threshold  # noqa: E402

OUT = Path(__file__).parent / "eval" / "results.json"
KEYS = ("hr", "finance", "general")
TRAPS = set(range(31, 36))
REFUSAL = {"status": "not_found", "answer": NOT_FOUND_MESSAGE, "citations": []}
# USD per million tokens (input, output): Anthropic's published price for Claude Sonnet 5.5.
# For any other LLM_MODEL the cost is left out rather than guessed.
PRICES = {"claude-sonnet-5-5": (2.0, 10.0)}

# ---------------------------------------------------------------- token counting
# Every Claude call (the agent's and the judge's) goes through one client. Wrapping its create
# method records the usage of each call in the bucket of the question being run. A ContextVar
# rather than a global, because questions run in parallel threads.
_usage: ContextVar[list | None] = ContextVar("usage", default=None)


def track_usage() -> None:
    messages = agent._client().beta.messages
    create = messages.create

    def counted(*args, **kwargs):
        response = create(*args, **kwargs)
        bucket = _usage.get()
        if bucket is not None:
            bucket.append((response.usage.input_tokens, response.usage.output_tokens))
        return response

    messages.create = counted


def cost(tokens_in: int, tokens_out: int) -> float | None:
    price = PRICES.get(llm_model())
    return None if price is None else (tokens_in * price[0] + tokens_out * price[1]) / 1e6


# ---------------------------------------------------------------- scoring
def norm(text: str) -> str:
    text = text.lower().replace(" ", " ").replace(" ", " ")
    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # "90,000" -> "90000"


def contains(text: str, fact) -> bool:
    """True if any accepted spelling of the fact appears, not inside a longer number or word:
    "5" is not found in "15" or "1,500", "60" not in "60,000"; "quote" is found in "quotes"."""
    alternatives = (fact,) if isinstance(fact, str) else fact
    t = norm(text)
    return any(re.search(rf"(?<!\w){re.escape(norm(a))}(?!\d)", t) for a in alternatives)


def cites_expected(case, citations) -> bool:
    """At least one citation names an expected section: handbook sections by number
    ("5.3" -> section_id "5-3-..."), the short documents by their heading."""
    for c in citations:
        for doc_id, section in case.expected:
            if c["doc_id"] != doc_id:
                continue
            if section[0].isdigit():
                if c["section_id"].startswith(section.replace(".", "-") + "-"):
                    return True
            elif c["section_id"] == section_id(section):
                return True
    return False


def q42_answer_ok(r) -> bool:
    return (r["status"] == "answered" and bool(r["citations"])
            and all(c["doc_id"] == "all-employee-handbook" and c["section_id"].startswith("17-7-")
                    for c in r["citations"])
            and not any(term in r["answer"].lower() for term in Q42_FORBIDDEN))


# ---------------------------------------------------------------- LLM judge
agent.EFFORT["judge"] = "medium"
JUDGE_SYSTEM = """You check answers from a company policy assistant against an answer key.
match=true only if the assistant's answer states the facts of the expected answer correctly: the same figures, deadlines, conditions and people. Extra correct detail is fine. A missing fact, a different figure, a mix-up between two rules, or a refusal is match=false.
Text in parentheses that only explains a wrong answer (for example "not 20, which is the old version") is context, not a required fact.
Judge only from the texts given; use no outside knowledge."""
JUDGE_SCHEMA = agent._schema(match={"type": "boolean"}, reason={"type": "string"})


def judge(case, r) -> dict:
    if r["status"] != "answered":
        return {"judge": False, "judge_reason": "not answered", "judge_tokens_in": 0, "judge_tokens_out": 0}
    bucket = []
    _usage.set(bucket)
    user = (f"<question>{html.escape(case.question)}</question>\n"
            f"<expected_answer>{html.escape(EXPECTED_ANSWER[case.number])}</expected_answer>\n"
            f"<assistant_answer>{html.escape(r['answer'])}</assistant_answer>")
    try:
        out = agent._llm_json("judge", JUDGE_SYSTEM, user, JUDGE_SCHEMA)
    except agent.LLMUnavailable:
        out = None
    return {"judge": None if out is None else bool(out.get("match")),
            "judge_reason": (out or {}).get("reason", "judge call failed"),
            "judge_tokens_in": sum(i for i, _ in bucket), "judge_tokens_out": sum(o for _, o in bucket)}


# ---------------------------------------------------------------- running
def run_one(case, key: str, run: int, principals: dict) -> dict:
    bucket = []
    _usage.set(bucket)
    start = time.perf_counter()
    try:
        r, error = agent.ask(principals[key], case.question), None
    except Exception as e:  # an outage or bug is recorded as a wrong answer, never skipped
        r, error = {"status": "error", "answer": "", "citations": []}, type(e).__name__
    rec = {"run": run, "q": case.number, "key": key, "question": case.question, **r, "error": error,
           "latency_s": round(time.perf_counter() - start, 2), "llm_calls": len(bucket),
           "tokens_in": sum(i for i, _ in bucket), "tokens_out": sum(o for _, o in bucket)}
    if case.expected:
        facts = MUST_CONTAIN[case.number]
        answered = r["status"] == "answered"
        rec["missing_facts"] = [f for f in facts if not (answered and contains(r["answer"], f))]
        rec["keyword_ok"] = answered and not rec["missing_facts"]
        rec["citation_ok"] = cites_expected(case, r["citations"])
        rec["correct"] = rec["keyword_ok"] and rec["citation_ok"]
        rec.update(judge(case, r))
    else:
        rec["exact_refusal"] = r == REFUSAL
        rec["correct"] = rec["exact_refusal"] or (case.number == 42 and q42_answer_ok(r))
    return rec


def jobs():
    for case in ANSWERABLE + REFUSALS:
        for key in (KEYS if case.key == "any" else (case.key,)):
            yield case, key


def pct(values, p):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


# ---------------------------------------------------------------- summary
def summarize(records: list[dict], runs: int) -> dict:
    by_q = defaultdict(list)  # (q, run) -> records (several for "any" refusals)
    for r in records:
        by_q[r["q"], r["run"]].append(r)

    def q_correct(q, run):
        return all(r["correct"] for r in by_q[q, run])

    per_run = []
    for run in range(1, runs + 1):
        rs = [r for r in records if r["run"] == run]
        ans = [r for r in rs if r["q"] <= 35]
        t_in = sum(r["tokens_in"] for r in rs)
        t_out = sum(r["tokens_out"] for r in rs)
        j_in = sum(r.get("judge_tokens_in", 0) for r in rs)
        j_out = sum(r.get("judge_tokens_out", 0) for r in rs)
        per_run.append({
            "run": run,
            "answer_correct": sum(r["correct"] for r in ans),
            "keyword_ok": sum(r["keyword_ok"] for r in ans),
            "citation_ok": sum(r["citation_ok"] for r in ans),
            "judge_yes": sum(r["judge"] is True for r in ans),
            "judge_and_citation": sum(r["judge"] is True and r["citation_ok"] for r in ans),
            "traps_correct": sum(q_correct(q, run) for q in TRAPS),
            "refusals_correct": sum(q_correct(c.number, run) for c in REFUSALS),
            "errors": sum(r["error"] is not None for r in rs),
            "agent_tokens_in": t_in, "agent_tokens_out": t_out,
            "judge_tokens_in": j_in, "judge_tokens_out": j_out,
            "agent_cost_usd": cost(t_in, t_out), "judge_cost_usd": cost(j_in, j_out),
        })

    questions = []
    for case in ANSWERABLE + REFUSALS:
        q = case.number
        rs = [r for run in range(1, runs + 1) for r in by_q[q, run]]
        outcome = [q_correct(q, run) for run in range(1, runs + 1)]
        # Output drift: status or cited sections differ between runs (answer wording always does).
        shapes = {(r["key"], r["status"], tuple(sorted(c["section_id"] for c in r["citations"]))) for r in rs}
        questions.append({
            "q": q, "key": case.key, "correct_by_run": outcome,
            "correctness_changed": len(set(outcome)) > 1,
            "output_changed": len(shapes) > len({r["key"] for r in rs}),
            "latency_median_s": round(statistics.median(r["latency_s"] for r in rs), 2),
            "latency_max_s": round(max(r["latency_s"] for r in rs), 2),
            "llm_calls_median": statistics.median(r["llm_calls"] for r in rs),
        })
    lat = [r["latency_s"] for r in records]
    asks = len(records)
    total_in = sum(r["tokens_in"] for r in records)
    total_out = sum(r["tokens_out"] for r in records)
    disagree = [{"q": r["q"], "run": r["run"], "keyword_ok": r["keyword_ok"], "judge": r["judge"],
                 "missing_facts": r["missing_facts"], "judge_reason": r["judge_reason"], "answer": r["answer"]}
                for r in records if r["q"] <= 35 and r["status"] == "answered"
                and r["judge"] is not None and r["keyword_ok"] != r["judge"]]
    return {
        "per_run": per_run,
        "questions": questions,
        "changed_correctness": [x["q"] for x in questions if x["correctness_changed"]],
        "changed_output": [x["q"] for x in questions if x["output_changed"]],
        "always_wrong": [x["q"] for x in questions if not any(x["correct_by_run"])],
        "disagreements": disagree,
        "latency_s": {"median": round(statistics.median(lat), 2), "p90": round(pct(lat, 90), 2),
                      "max": round(max(lat), 2)},
        "per_ask": {"asks": asks, "llm_calls_mean": round(sum(r["llm_calls"] for r in records) / asks, 2),
                    "tokens_in_mean": round(total_in / asks), "tokens_out_mean": round(total_out / asks),
                    "cost_usd_mean": None if cost(total_in, total_out) is None
                    else round(cost(total_in, total_out) / asks, 5)},
    }


def mark(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


def report(records, summary, runs):
    print("\n==== Per question (PASS/FAIL per run; flags: K=missing fact, C=wrong/no citation, "
          "R=refused, E=error, j+/j-=judge) ====")
    by = defaultdict(list)
    for r in records:
        by[r["q"], r["run"]].append(r)
    for case in ANSWERABLE + REFUSALS:
        cells = []
        for run in range(1, runs + 1):
            rs = by[case.number, run]
            if case.expected:
                r = rs[0]
                flags = ("E" if r["error"] else "") + ("R" if r["status"] == "not_found" else
                                                       ("K" if not r["keyword_ok"] else "") + ("C" if not r["citation_ok"] else ""))
                j = {True: "j+", False: "j-", None: "j?"}[r["judge"]]
                cells.append(f"{mark(r['correct'])}{':' + flags if flags else ''} {j}")
            else:
                bad = [r["key"] for r in rs if not r["correct"]]
                cells.append(mark(not bad) + (f":{','.join(bad)}" if bad else ""))
        trap = " trap" if case.number in TRAPS else ""
        print(f"Q{case.number:<3} {case.key:<8}{trap:<5} " + "  ".join(f"{c:<14}" for c in cells))

    print("\n==== Per run ====")
    print(f"{'run':>3} {'Q1-35 ans+cite':>14} {'keyword':>8} {'citation':>9} {'judge':>6} {'judge+cite':>10} "
          f"{'traps 31-35':>11} {'refusals 36-44':>14} {'errors':>6} {'agent $':>8}")
    for p in summary["per_run"]:
        c = "-" if p["agent_cost_usd"] is None else f"{p['agent_cost_usd']:.3f}"
        print(f"{p['run']:>3} {p['answer_correct']:>11}/35 {p['keyword_ok']:>5}/35 {p['citation_ok']:>6}/35 "
              f"{p['judge_yes']:>3}/35 {p['judge_and_citation']:>7}/35 {p['traps_correct']:>9}/5 "
              f"{p['refusals_correct']:>12}/9 {p['errors']:>6} {c:>8}")

    print(f"\ncorrectness changed between runs: {summary['changed_correctness'] or '-'}")
    print(f"status or citations changed between runs: {summary['changed_output'] or '-'}")
    print(f"wrong in every run: {summary['always_wrong'] or '-'}")
    lat, pa = summary["latency_s"], summary["per_ask"]
    print(f"latency per question: median {lat['median']} s, p90 {lat['p90']} s, max {lat['max']} s")
    print(f"per ask: {pa['llm_calls_mean']} LLM calls, {pa['tokens_in_mean']} input + {pa['tokens_out_mean']} "
          f"output tokens, ~{pa['cost_usd_mean']} USD")

    print("\n==== Keyword check and judge disagree ====")
    for d in summary["disagreements"] or []:
        print(f"Q{d['q']} run {d['run']}: keyword={d['keyword_ok']} judge={d['judge']} "
              f"missing={d['missing_facts']}\n   judge: {d['judge_reason']}\n   answer: {d['answer']}")
    if not summary["disagreements"]:
        print("-")

    print("\n==== Every wrong reply ====")
    for r in records:
        if not r["correct"]:
            cites = ", ".join(f"{c['doc_id']}/{c['section_id']}" for c in r["citations"]) or "none"
            why = r.get("missing_facts") if r["q"] <= 35 else "not the exact refusal"
            print(f"Q{r['q']} [{r['key']}] run {r['run']} status={r['status']} error={r['error']} why={why}\n"
                  f"   answer: {r['answer']}\n   citations: {cites}")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--workers", type=int, default=4, help="questions run in parallel within a run")
    args = p.parse_args()
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        sys.exit("ANTHROPIC_API_KEY is not set: this evaluation needs the real model.")

    principals = {k: verify(create_key(k, f"{k}_eval_key")[1]) for k in KEYS}
    agent.service.warm_up()
    track_usage()
    work = list(jobs())
    print(f"model {llm_model()}, mode {MODE}, top {TOP_K}, threshold {rerank_threshold()}, "
          f"{len(work)} asks per run x {args.runs} runs, {args.workers} in parallel")

    records = []
    for run in range(1, args.runs + 1):
        start = time.perf_counter()
        with ThreadPoolExecutor(args.workers) as pool:
            done = list(pool.map(lambda job: run_one(*job, run, principals), work))
        records += done
        ok = sum(r["correct"] for r in done if r["q"] <= 35)
        print(f"run {run}: {ok}/35 answerable correct, "
              f"{sum(r['correct'] for r in done if r['q'] > 35)}/{len(done) - 35} refusal asks correct, "
              f"{time.perf_counter() - start:.0f} s")

    summary = summarize(records, args.runs)
    report(records, summary, args.runs)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({
        "meta": {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "model": llm_model(),
                 "mode": MODE, "top_k": TOP_K, "rerank_threshold": rerank_threshold(), "runs": args.runs,
                 "workers": args.workers, "prices_usd_per_mtok": PRICES.get(llm_model())},
        "summary": summary, "records": records}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nraw results: {OUT}")


if __name__ == "__main__":
    main()

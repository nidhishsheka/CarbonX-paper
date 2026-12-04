"""Held-out evaluation of the CarbonX agent (offline rule-based planner + documentation retrieval).

app/agent/eval.py scores questions written alongside the rules, so its 100% is an upper bound. These questions were written later,
without reading the planner's patterns, in the way users actually type: paraphrases, Indian English, typos, short fragments and
two-part questions. Scoring is the same as app/agent/eval.py: a routing answer is correct when the plan contains every expected tool
and none of the forbidden ones. The LLM mode (with an API key) is not evaluated here.

    python research/agent_heldout_eval.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.agent import planner, rag  # noqa: E402

NAMES = [(5, "Atlas Construction"), (12, "Green Cement Ltd")]
P = {"role": "company", "est_id": 5}

ROUTING = [
    # wallet / holdings
    ("how many carbon credits are in my account", {"get_wallet"}, set()),
    ("credit balance pls", {"get_wallet"}, set()),
    ("do i have enough credits to sell 40", {"get_wallet"}, set()),
    ("whats my availble balance", {"get_wallet"}, set()),
    # emissions / limit
    ("are we within our emission cap this year", {"get_emission_status"}, set()),
    ("how much co2 did my company emit", {"get_emission_status"}, set()),
    ("have we crossed the allowed emissions", {"get_emission_status"}, set()),
    ("emission status", {"get_emission_status"}, set()),
    # risk
    ("how risky is my company", {"get_risk_score"}, set()),
    ("give me my carbon risk", {"get_risk_score"}, set()),
    ("risk score of Green Cement Ltd", {"get_risk_score"}, set()),
    # portfolio
    ("am i making profit on my credits", {"get_portfolio"}, set()),
    ("show portfolio value", {"get_portfolio"}, set()),
    ("what is my average buy price", {"get_portfolio"}, set()),
    # trades
    ("list my last few transactions", {"my_trades"}, set()),
    ("what did i sell recently", {"my_trades"}, set()),
    # execution advice
    ("i need to buy 300 credits in 2 weeks, buy all now?", {"recommend_execution"}, set()),
    ("best way to sell 80 credits over the next month", {"recommend_execution"}, set()),
    # market
    ("current market rate of one credit", {"market_snapshot"}, set()),
    ("will the price go up tomorrow", {"market_snapshot"}, set()),
    ("whats the price trend", {"market_snapshot"}, set()),
    # listings / auctions
    ("who is selling credits right now", {"open_listings"}, set()),
    ("any credits for sale under 100 rupees", {"open_listings"}, set()),
    ("is there a live auction", {"active_auctions"}, set()),
    # anomalies / ledger
    ("flag any fraud in trading", {"top_anomalies"}, set()),
    ("unusual trades today?", {"top_anomalies"}, set()),
    ("has anyone tampered with the records", {"ledger_status"}, set()),
    ("check ledger integrity", {"ledger_status"}, set()),
    # platform
    ("which companies have the highest risk", {"platform_risk"}, set()),
    ("show all companies on the platform", {"list_establishments"}, set()),
    # two-part
    ("my balance and current price", {"get_wallet", "market_snapshot"}, set()),
    ("how much did we emit and how risky are we", {"get_emission_status", "get_risk_score"}, set()),
    # explanations -> documentation, not live data
    ("how do you calculate the risk score", {"search_knowledge"}, {"get_risk_score", "platform_risk"}),
    ("what does dutch auction mean", {"search_knowledge"}, {"active_auctions"}),
    ("explain the hash chain in the ledger", {"search_knowledge"}, {"ledger_status"}),
    ("how is the forecast made", {"search_knowledge"}, {"market_snapshot"}),
    ("what counts as a suspicious trade", {"search_knowledge"}, {"top_anomalies"}),
    # out of scope -> documentation search (which should find nothing)
    ("who is the prime minister of india", {"search_knowledge"}, {"get_wallet", "market_snapshot"}),
    ("write me a poem", {"search_knowledge"}, set()),
    ("what's 2+2", {"search_knowledge"}, set()),
]

RETRIEVAL = [
    ("what factors go into the risk score", "risk"),
    ("how does a falling price auction work", "dutch auction"),
    ("how is the reference price computed", "reference price"),
    ("how reliable are the price predictions", "forecast"),
    ("what makes a trade look anomalous", "anomal"),
    ("how can I tell if the ledger was changed", "ledger"),
    ("what happens to credits when I create a listing", "trading"),
    ("what is difference in differences used for", "causal"),
    ("is the neural model better than linear regression", "neural"),
    ("is this real market data", "synthetic"),
    ("best biryani in bangalore", None),
    ("ipl score today", None),
    ("how to bake a cake", None),
]


def main():
    ok, miss = 0, []
    for q, want, forbid in ROUTING:
        got = {n for n, _ in planner.plan(q, P, NAMES) if n != "_need"}
        if want <= got and not (forbid & got):
            ok += 1
        else:
            miss.append({"q": q, "expected": sorted(want), "got": sorted(got)})
    ix = rag.index()
    h1 = h3 = pos = oos = oos_ok = 0
    rmiss = []
    for q, want in RETRIEVAL:
        res = ix.search(q, k=3)
        if want is None:
            oos += 1
            oos_ok += not res
            if res:
                rmiss.append({"q": q, "expected": None, "got": res[0]["title"]})
            continue
        pos += 1
        labels = [(r["source"] + " " + r["title"]).lower() for r in res]
        h1 += bool(labels) and want in labels[0]
        hit3 = any(want in x for x in labels)
        h3 += hit3
        if not (labels and want in labels[0]):
            rmiss.append({"q": q, "expected": want, "got": labels[:3]})
    out = {"routing_n": len(ROUTING), "routing_correct": ok, "routing_accuracy": ok / len(ROUTING), "routing_misses": miss,
           "retrieval_n": pos, "hit@1": h1 / pos, "hit@3": h3 / pos, "out_of_scope_n": oos, "out_of_scope_rejected": oos_ok / oos,
           "retrieval_misses": rmiss}
    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_results"), exist_ok=True)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_results", "heldout.json"), "w") as f:
        json.dump(out, f, indent=2)
    print(f"routing   {ok}/{len(ROUTING)} = {ok / len(ROUTING):.1%}")
    for m in miss:
        print("   MISS", m)
    print(f"retrieval hit@1 {h1}/{pos} = {h1 / pos:.0%}  hit@3 {h3}/{pos} = {h3 / pos:.0%}  out-of-scope rejected {oos_ok}/{oos}")
    for m in rmiss:
        print("   MISS", m)


if __name__ == "__main__":
    main()

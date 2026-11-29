"""What the bots' small agents cost, from their turns (claudebots/N/brain/log.jsonl, the CLI's own total_cost_usd).

    python claudebot/agent_cost.py                  today
    python claudebot/agent_cost.py --since 21:30    from that time today
    python claudebot/agent_cost.py --hours 2        the last two hours

In the plan's terms (Max 5x): measured 11.10 on a Claude session, 4 % of the 5-hour window = $8.2 of API prices, so the
window is about $200; the week was about $1300 (rougher). Haiku 5.5 is $0.10 / $0.50 per million tokens (cache read
$0.01), the prices of the CLI's own model catalog.
"""
import collections
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402

WINDOW_USD = 200.0          # a 5-hour window of Max 5x, in API dollars (measured 11.10)
WEEK_USD = 1300.0           # the week, estimated 11.10 (±40 %)


def kind_of(r):
    t = " ".join(r.get("trigger") or [])
    for word, k in (("[дерево]", "дерево"), ("[распорядок]", "распорядок"), ("[характер]", "характер"),
                    ("[общение]", "общение"), ("[забота]", "забота"), ("[chat", "разговор"), ("[часы]", "часы"),
                    ("[deal", "сделка"), ("[gift]", "подарок")):
        if word in t:
            return k
    return "работа"


def main(argv):
    data = ctl.data_path()
    since = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    if "--since" in argv:
        hh, mm = argv[argv.index("--since") + 1].split(":")
        since = time.mktime(time.localtime()[:3] + (int(hh), int(mm), 0, 0, 0, -1))
    if "--hours" in argv:
        since = time.time() - float(argv[argv.index("--hours") + 1]) * 3600
    span_h = max((time.time() - since) / 3600, 1e-6)
    total = 0.0
    turns_all = 0
    print("с %s, %.1f ч" % (time.strftime("%d.%m %H:%M", time.localtime(since)), span_h))
    for e in ctl.bots_list():
        path = os.path.join(data, "claudebots", str(e["id"]), "brain", "log.jsonl")
        rows = []
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if r.get("t", 0) >= since:
                        rows.append(r)
        except OSError:
            pass
        if not rows:
            continue
        ok = [r for r in rows if r.get("ok")]
        cost = sum(r.get("cost") or 0 for r in rows)
        limited = sum(1 for r in rows if "limit" in str(r.get("result") or ""))
        tok = collections.Counter()
        for r in ok:
            tok.update({k: v or 0 for k, v in (r.get("tokens") or {}).items()})
        kinds = collections.Counter(kind_of(r) for r in rows)
        secs = [r.get("sec") or 0 for r in ok]
        n = max(len(ok), 1)
        print("%d %-8s ходов %3d (%.1f/ч)  $%.3f  ≈%.3f%% окна  %s  %.0f с/ход; на ход: кэш %.0fk, новых %.1fk, ответ %.0f%s" % (
            e["id"], e.get("name"), len(rows), len(rows) / span_h, cost, 100 * cost / WINDOW_USD,
            ", ".join("%s %d" % kv for kv in kinds.most_common()), statistics.median(secs) if secs else 0,
            tok["cache_read_input_tokens"] / n / 1000, (tok["cache_creation_input_tokens"] + tok["input_tokens"]) / n / 1000,
            tok["output_tokens"] / n, ("; упёрлись в лимит %d раз" % limited) if limited else ""))
        total += cost
        turns_all += len(rows)
    print("всего ходов %d, $%.3f за %.1f ч → $%.3f в час" % (turns_all, total, span_h, total / span_h))
    print("в лимитах Max 5x: ≈%.2f%% 5-часового окна в час; сутки так — ≈%.2f%% недели" % (
        100 * total / span_h / WINDOW_USD, 100 * total / span_h * 24 / WEEK_USD))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

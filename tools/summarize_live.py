"""Pool paced stream_live.py runs. Supply each .stats/.lines pair's common prefix."""

import argparse
import json
import math
import statistics
import unicodedata


def normalize(text):
    return "".join(
        c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum()
    )


def windows(stats, lines):
    """Join one run only. The last draft is the one visible before finalization."""
    events = {}
    for line in lines:
        if line.strip():
            event = json.loads(line)
            if event["state"] == "revision":
                continue  # Background blocks can span multiple foreground windows.
            events.setdefault(event["index"], {})[event["state"]] = event["text"]
    if not events:
        raise ValueError("empty subtitle log, run without --metrics-only")

    for line in stats:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # stderr also contains model diagnostics
        if not isinstance(row, dict) or "index" not in row:
            continue
        states = events.pop(row["index"], {})
        draft = states.get("draft", "")
        final = states.get("final", "")
        if bool(row["cues"]) != bool(final) or (
            states and not final and "clear" not in states
        ):
            raise ValueError("subtitle log missing final or clear")
        first_ms, final_ms = row.get("first_ms"), row.get("final_ms")
        if final and (first_ms is None or final_ms is None):
            raise ValueError("missing playback timings, run with --wav")
        changed = bool(draft) and (
            not final or not normalize(final).startswith(normalize(draft))
        )
        yield first_ms, final_ms, bool(draft), changed
    if events:
        raise ValueError("subtitle events without matching window stats")


def read_run(prefix):
    with (
        open(f"{prefix}.stats", encoding="utf-8") as stats,
        open(f"{prefix}.lines", encoding="utf-8") as lines,
    ):
        yield from windows(stats, lines)


def summarize(prefixes):
    first, final, drafts, changed = zip(*(row for p in prefixes for row in read_run(p)))
    count, shown, rewrites = len(first), sum(drafts), sum(changed)
    timed = sum(t is not None for t in final)
    result = {
        "windows": count,
        "timed_windows": timed,
        "timed_pct": round(100 * timed / count, 1),
        "drafts": shown,
        "coverage_pct": round(100 * shown / count, 1),
        "rewrites": rewrites,
        "rewrite_pct": round(100 * rewrites / shown, 1) if shown else None,
    }
    for key, values in (("first", first), ("final", final)):
        data = sorted(v for v in values if v is not None)
        result[f"{key}_ms_p50"] = round(statistics.median(data)) if data else None
        result[f"{key}_ms_p95"] = (
            round(data[math.ceil(len(data) * 0.95) - 1]) if data else None
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefixes", nargs="+")
    args = parser.parse_args()
    try:
        print(json.dumps(summarize(args.prefixes)))
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

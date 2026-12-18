#!/usr/bin/env python3
"""Small helpers used by the shell scripts to read Prometheus API JSON (stdin)."""
import json
import sys


def targets() -> int:
    data = json.load(sys.stdin)["data"]["activeTargets"]
    down = [t for t in data if t["health"] != "up"]
    for t in sorted(data, key=lambda t: (t["labels"].get("job", ""), t["labels"].get("instance", ""))):
        mark = "\033[32mUP  \033[0m" if t["health"] == "up" else "\033[31mDOWN\033[0m"
        err = "  <- " + t.get("lastError", "")[:90] if t["health"] != "up" else ""
        print("   {} {:22} {}{}".format(mark, t["labels"].get("job", ""), t["scrapeUrl"][:60], err))
    print("\n   {}/{} targets UP".format(len(data) - len(down), len(data)))
    return 1 if down else 0


def summary() -> int:
    try:
        result = json.load(sys.stdin)["data"]["result"]
    except Exception:
        print("")
        return 0
    parts = []
    for r in result[:6]:
        m = r["metric"]
        name = m.get("name") or m.get("service") or m.get("agent") or m.get("compose_service") or m.get("device") or m.get("status") or ""
        val = "{:.4g}".format(float(r["value"][1]))
        parts.append("{}={}".format(name, val) if name else val)
    print(", ".join(parts))
    return 0


if __name__ == "__main__":
    sys.exit({"targets": targets, "summary": summary}[sys.argv[1]]())

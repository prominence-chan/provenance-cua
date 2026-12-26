#!/usr/bin/env python3
"""Count tokens in bench/out/raw.json (tiktoken cl100k_base as a stand-in for the model's tokenizer) and write
bench/RESULTS.md + bench/results.json with numbers only (no screen text)."""
import json
import os
import sys

import tiktoken

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
from provenance_cua.capture import image_tokens  # noqa: E402

raw = json.load(open(os.path.join(HERE, "out", "raw.json")))
enc = tiktoken.get_encoding("cl100k_base")
tok = lambda texts: sum(len(enc.encode(t)) for t in texts)  # noqa: E731
w, h = raw["screen"]["w"], raw["screen"]["h"]
shot, xga = image_tokens(w * 2, h * 2), image_tokens(1024, 768)

rows, tot = [], {"pcua": 0, "stock": 0, "naive": 0, "xga": 0}
for r in raw["rows"]:
    p, s = r["pcua"], r.get("stock")
    n = r["naive_actions"] + 1
    row = {"id": r["id"], "title": r["title"], "pcua_ok": p["ok"], "background": p["background"],
           "pcua_calls": p["calls"], "pcua_seconds": p["seconds"], "pcua_chars": sum(map(len, p["texts"])),
           "pcua_tokens": tok(p["texts"]), "visions": p["visions"], "naive_screenshots": n,
           "naive_tokens": n * shot, "naive_xga_tokens": n * xga}
    if s:
        row |= {"stock_ok": s["ok"], "stock_error": s.get("error", ""), "stock_calls": s["calls"],
                "stock_chars": sum(map(len, s["texts"])), "stock_tokens": tok(s["texts"]), "stock_seconds": s["seconds"]}
        tot["stock"] += row["stock_tokens"]
    tot["pcua"] += row["pcua_tokens"]
    tot["naive"] += row["naive_tokens"]
    tot["xga"] += row["naive_xga_tokens"]
    rows.append(row)

json.dump({"screen": raw["screen"], "screenshot_tokens": shot, "xga_tokens": xga, "tokenizer": "cl100k_base",
           "rows": rows, "total": tot}, open(os.path.join(HERE, "results.json"), "w"), indent=1)

yn = lambda b: "yes" if b else "**no**"  # noqa: E731
L = ["# Token benchmark", "",
     "Tokens of the tool replies an agent reads per task (tiktoken cl100k_base). Stock axline: a real run of its MCP "
     f"server on the same tasks. Naive loop: one full-screen screenshot per action + 1 ({w}x{h} pt Retina screen = "
     f"~{shot} image tokens each at Claude's limits, ~{xga} if downscaled to 1024x768 first).", "",
     "| task | ok | ran in background | calls | provenance-cua tokens (chars) | stock axline: ok, calls, tokens (chars) | naive screenshots (XGA) |",
     "|---|---|---|---|---|---|---|"]
for r in rows:
    bg = "yes" if r["background"] else "no (one --foreground batch)"
    st = (f"{'ok' if r['stock_ok'] else '**failed**'}, {r['stock_calls']}, {r['stock_tokens']} ({r['stock_chars']})"
          if "stock_tokens" in r else "-")
    L.append(f"| {r['title']} | {yn(r['pcua_ok'])} | {bg} | {r['pcua_calls']} | **{r['pcua_tokens']}** ({r['pcua_chars']}) | "
             f"{st} | {r['naive_tokens']} ({r['naive_xga_tokens']}) |")
L.append(f"| **total** | {sum(r['pcua_ok'] for r in rows)} of {len(rows)} | {sum(r['background'] for r in rows)} of {len(rows)} | | "
         f"**{tot['pcua']}** | {tot['stock'] or '-'} | {tot['naive']} ({tot['xga']}) |")
L.append("")
if tot["stock"]:
    L.append(f"provenance-cua: {tot['stock'] / tot['pcua']:.1f}x fewer tokens than stock axline, "
             f"{tot['naive'] / tot['pcua']:.0f}x fewer than the naive screenshot loop ({tot['xga'] / tot['pcua']:.0f}x vs XGA).")
if tot["stock"]:
    L.append("Stock axline brings the app forward and uses the real cursor and keyboard for every task (0 of 5 in the "
             "background). Its TextEdit run needed one extra `observe` because its reply after cmd+shift+g didn't show "
             "the go-to sheet.")
v = sum(r["visions"] for r in rows)
if v:
    L.append(f"Vision crops offered (one `vision (why): file` line each; not opened by the scripted run): {v}.")
open(os.path.join(HERE, "RESULTS.md"), "w").write("\n".join(L) + "\n")
print("\n".join(L))

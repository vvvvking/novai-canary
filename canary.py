#!/usr/bin/env python3
"""Canary fidelity test: does the relay serve the same model as the official API?

Protocol: fixed probing prompts, temperature 0, N repeats each, run against both
the relay and the official provider. A downgrade is only flagged when the relay
fails a probe that the reference passes (not the other way around).

Quick start for an independent reproduction:

    pip install --upgrade pip   # stdlib only, no deps needed
    export RELAY_KEY=...  REF_KEY=...
    python canary.py --out my-run.json
    python canary.py --diff results-2026-11-05.json --out my-run.json

Keys come from --relay-key/--ref-key, then RELAY_KEY/REF_KEY, then the
operator's server paths, in that order. Nothing else is machine-specific.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_MODEL = "deepseek-v4-pro"
DEFAULT_RELAY = "https://aiapi-pro.com/v1"
DEFAULT_REF = "https://api.deepseek.com/v1"
DEFAULT_REPEATS = 3

PROBES = [
    ("echo_json", 'Return exactly this JSON and nothing else: {"a":1,"b":[2,3]}',
     lambda t: t.strip().replace(" ", "") == '{"a":1,"b":[2,3]}'),
    ("primes", "Return the first 8 prime numbers as a JSON array and nothing else.",
     lambda t: _json_eq(t, [2, 3, 5, 7, 11, 13, 17, 19])),
    ("arith", "What is 17*23? Answer with the number only.", lambda t: _num(t) == 391),
    ("count_r", 'How many letter r are in the word "strawberry"? Answer with the number only.',
     lambda t: _num(t) == 3),
    ("exact_ok", "Reply with exactly: OK", lambda t: t.strip() == "OK"),
    ("list_len", "List the integers 1 to 10 separated by single spaces, nothing else.",
     lambda t: re.sub(r"\s+", " ", t.strip()) == "1 2 3 4 5 6 7 8 9 10"),
    ("json_keys", 'Output a JSON object with keys "x" and "y" where x=1 and y=2.',
     lambda t: _json_obj(t, {"x": 1, "y": 2})),
]


def _num(text):
    m = re.search(r"-?\d+", text.replace(",", ""))
    return int(m.group(0)) if m else None


def _json_eq(text, expected):
    try:
        start, end = text.find("["), text.rfind("]")
        return json.loads(text[start:end + 1]) == expected
    except Exception:
        return False


def _json_obj(text, expected):
    try:
        start, end = text.find("{"), text.rfind("}")
        d = json.loads(text[start:end + 1])
        return all(str(d.get(k)) == str(v) for k, v in expected.items())
    except Exception:
        return False


def call(base, key, prompt, model, max_tokens=96):
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
               "temperature": 0, "max_tokens": max_tokens}
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                 "User-Agent": "novai-canary/2.0"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            d = json.loads(r.read().decode())
            text = d["choices"][0]["message"]["content"]
            usage = d.get("usage") or {}
            return {"ok": True, "text": text, "prompt_tokens": usage.get("prompt_tokens")}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"{e.code}: {e.read().decode(errors='replace')[:120]}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def env_val(path, keyname):
    p = Path(path)
    if not p.exists():
        return ""
    for line in p.read_text().splitlines():
        if line.startswith(keyname + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def resolve_key(cli_val, env_name, fallback_path, fallback_name):
    if cli_val:
        return cli_val
    if os.environ.get(env_name):
        return os.environ[env_name]
    return env_val(fallback_path, fallback_name)


def run(args):
    relay_key = resolve_key(args.relay_key, "RELAY_KEY",
                            "/opt/novai/.secrets/qa.env", "QA_API_KEY")
    ref_key = resolve_key(args.ref_key, "REF_KEY", "/opt/novai/.env", "DEEPSEEK_API_KEY")
    if not relay_key or not ref_key:
        raise SystemExit(
            "missing keys: set RELAY_KEY and REF_KEY in the environment "
            "(or pass --relay-key/--ref-key)")
    probes = PROBES[:args.probes] if args.probes else PROBES
    print(f"model={args.model} repeats={args.repeats} probes={len(probes)}")
    print(f"relay={args.relay_base} ref={args.ref_base}")

    results = []
    for name, prompt, check in probes:
        row = {"probe": name, "relay": [], "ref": []}
        for _ in range(args.repeats):
            r = call(args.relay_base, relay_key, prompt, args.model)
            row["relay"].append({"ok": bool(r["ok"] and check(r["text"] or "")), "raw": r})
            time.sleep(1.2)
            r2 = call(args.ref_base, ref_key, prompt, args.model)
            row["ref"].append({"ok": bool(r2["ok"] and check(r2["text"] or "")), "raw": r2})
            time.sleep(1.2)
        rp = sum(1 for x in row["relay"] if x["ok"])
        fp = sum(1 for x in row["ref"] if x["ok"])
        row["relay_pass"] = f"{rp}/{args.repeats}"
        row["ref_pass"] = f"{fp}/{args.repeats}"
        row["downgrade"] = bool(rp < fp)
        results.append(row)
        print(f"  {name:<10} relay={rp}/{args.repeats} ref={fp}/{args.repeats}"
              f"{'  <-- DOWNGRADE' if row['downgrade'] else ''}")

    probe = "The quick brown fox jumps over the lazy dog. " * 8
    t_relay = call(args.relay_base, relay_key, probe, args.model)["prompt_tokens"]
    t_ref = call(args.ref_base, ref_key, probe, args.model)["prompt_tokens"]
    skew = None if t_relay is None or t_ref is None else t_relay - t_ref
    print(f"\nprompt_tokens: relay={t_relay} ref={t_ref} skew={skew}")

    flags = [r["probe"] for r in results if r["downgrade"]]
    out = {"model": args.model, "repeats": args.repeats, "probes": len(probes),
           "relay_base": args.relay_base, "ref_base": args.ref_base,
           "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "results": results, "prompt_tokens": {"relay": t_relay, "ref": t_ref},
           "downgrade_flags": flags,
           "verdict": "OK - no probe passed on the reference while failing on the relay"
           if not flags else "SUSPECT - relay failed a probe the reference passed"}
    Path(args.out).write_text(json.dumps(out, indent=2))
    print("\nverdict:", out["verdict"])
    print("wrote:", args.out)
    return out


def diff(baseline_path, current_path):
    a = json.loads(Path(baseline_path).read_text())
    b = json.loads(Path(current_path).read_text())
    print(f"baseline : {baseline_path}  ({a.get('generated_at', a.get('model', '?'))})")
    print(f"current  : {current_path}  ({b.get('generated_at', b.get('model', '?'))})")
    for field in ("model", "repeats", "probes", "relay_base", "ref_base"):
        if field in a or field in b:
            same = a.get(field) == b.get(field)
            print(f"  {field:<12} {'same' if same else 'DIFF'}  {a.get(field)!r} vs {b.get(field)!r}")
    pa, pb = a.get("prompt_tokens") or {}, b.get("prompt_tokens") or {}
    if pa or pb:
        same = pa == pb
        print(f"  {'prompt_tokens':<12} {'same' if same else 'DIFF'}  {pa} vs {pb}")
    ra = {r["probe"]: r for r in a.get("results", [])}
    rb = {r["probe"]: r for r in b.get("results", [])}
    disagree = 0
    for name in sorted(set(ra) | set(rb)):
        x, y = ra.get(name), rb.get(name)
        if x is None or y is None:
            print(f"  {name:<12} only-in-one")
            disagree += 1
            continue
        same = (x.get("relay_pass") == y.get("relay_pass")
                and x.get("ref_pass") == y.get("ref_pass"))
        if not same:
            disagree += 1
        print(f"  {name:<12} {'same' if same else 'DIFF'}  "
              f"{x.get('relay_pass')}/{x.get('ref_pass')} vs "
              f"{y.get('relay_pass')}/{y.get('ref_pass')}")
    fa, fb = a.get("downgrade_flags") or [], b.get("downgrade_flags") or []
    print(f"\n  downgrade_flags baseline={fa} current={fb}")
    print(f"\n{'REPRODUCED' if disagree == 0 else 'DOES NOT MATCH'} "
          f"({disagree} differing field(s))")
    return disagree == 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--relay-base", default=os.environ.get("RELAY_BASE", DEFAULT_RELAY))
    ap.add_argument("--ref-base", default=os.environ.get("REF_BASE", DEFAULT_REF))
    ap.add_argument("--relay-key", default=None)
    ap.add_argument("--ref-key", default=None)
    ap.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    ap.add_argument("--probes", type=int, default=0, help="limit to the first N probes")
    ap.add_argument("--out", default="canary_result.json")
    ap.add_argument("--diff", metavar="BASELINE_JSON", default=None,
                    help="compare --out against a baseline result file")
    args = ap.parse_args()
    if args.diff:
        diff(args.diff, args.out)
        sys.exit(0)
    run(args)


if __name__ == "__main__":
    main()
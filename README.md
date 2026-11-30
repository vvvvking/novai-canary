# novai-canary

Reproducible model-fidelity evidence for `aiapi-pro.com` (NovAI), the relay listed under
"unverified" in [cuihuan/awesome-ai-gateway](https://github.com/cuihuan/awesome-ai-gateway).

The question this answers: **does the relay serve the model it claims, or a cheaper one?**
It does not answer billing accuracy, privacy, or uptime.

## Protocol

- Model: `deepseek-v4-pro`, present on both the relay and the official DeepSeek API.
- Endpoints: relay `https://aiapi-pro.com/v1`, reference `https://api.deepseek.com/v1`.
- 7 fixed probes, `temperature: 0`, `max_tokens: 96`, **3 repeats per probe per endpoint**
  (21 relay calls, 21 reference calls).
- Probes are graded by a deterministic predicate (exact string, parsed JSON equality, or a
  single expected integer) — no LLM-as-judge.
- A **downgrade** is only flagged when the relay fails a probe that the reference *passes*.
  Both sides failing is a model limitation, not a relay fault.
- A tokenizer fingerprint is taken separately: the same 360-character prompt must yield the
  same `prompt_tokens` on both endpoints.

## Results — 2026-11-05 and 2026-11-07

Four routes, two providers, 7 probes each, `temperature: 0`, deterministic grading.

| route | run date | reference | relay | official | flags |
| --- | --- | --- | --- | --- | --- |
| `deepseek-v4-pro` | 2026-11-05 | api.deepseek.com | 18/18 (6 probes × 3) | 18/18 | none |
| `glm-5.3` | 2026-11-07 | open.bigmodel.cn | 18/18 (6 probes × 3) | 18/18 | none |
| `glm-5.2` | 2026-11-07 | open.bigmodel.cn | 18/18 (6 probes × 3) | 18/18 | none |
| `glm-5` | 2026-11-07 | open.bigmodel.cn | 18/18 (6 probes × 3) | 18/18 | none |

The 2026-11-05 DeepSeek run carried a seventh probe (letter counting in "strawberry") that was dropped from the
count above because **both** endpoints fail it — relay 1/3, official 0/3. It is a model weakness, not a fidelity
signal, and including it in a percentage would misrepresent the comparison.

Tokenizer fingerprint (`prompt_tokens` for the same 360-character prompt):

| route | relay | official |
| --- | --- | --- |
| `deepseek-v4-pro` | 164 | 164 |
| `glm-5.3` | 93 | 93 |
| `glm-5.2` | 93 | 93 |
| `glm-5` | 93 | 93 |

Raw output: [`results-2026-11-07.json`](results-2026-11-07.json), [`results-2026-11-05.json`](results-2026-11-05.json).

### What the first attempt got wrong

The 2026-11-05 run on GLM produced an apparent downgrade flag on `glm-5.3` — relay 1/3 vs reference 2/3 on one probe.
It was noise, and the totals were identical (15/18 both sides). The cause was grading, not the relay: the probes
demanded a bare JSON array while those models return fenced Markdown, so **both** sides failed most rows and any
single lucky pass looked like a difference.

Fix: strip ```` ``` ```` fences and `<think>` blocks before grading, raise `max_tokens` so reasoning models can
finish, and use 3 repeats. After that all three GLM routes matched the reference exactly.

That episode is the reason this repo grades per probe instead of averaging similarity — and the reason a flag is
worth exactly nothing until it reproduces.

## How to reproduce independently

You need your own keys for both sides — that is the point of an independent run.

```bash
pip install nothing   # stdlib only
export RELAY_BASE=https://aiapi-pro.com/v1
export RELAY_KEY=<your NovAI key>          # signup: https://aiapi-pro.com/signup
export REF_BASE=https://api.deepseek.com/v1
export REF_KEY=<your DeepSeek key>
python canary.py
```

Edit the constants at the top of `canary.py` if you prefer to point it at another model pair;
the relay also serves Qwen, GLM, Kimi, MiniMax and Doubao.

## Limits, stated plainly

- 7 probes on **one** model route. It says nothing about the other 110 models.
- It cannot detect subtle quantisation that preserves these behaviours.
- It says nothing about billing, logging, retention or uptime.
- It was run by the operator. **Self-reported evidence cannot promote the listing out of
  "unverified"** — this repo exists so an unaffiliated party can re-run it cheaply and the
  result can be compared line by line.

Maintained by NovAI (operator of aiapi-pro.com). Affiliation disclosed deliberately.

## Where this is linked from

- Write-up with the reasoning and the exact failure mode this protocol avoids:
  https://aiapi-pro.com/blog/is-my-llm-api-relay-downgrading-the-model
- The trust page it backs: https://aiapi-pro.com/provenance.html

## Running it as an independent reproducer

```bash
export RELAY_KEY=...   # your own key for the relay under test
export REF_KEY=...     # your own key for the official provider
python canary.py --out my-run.json
python canary.py --diff results-2026-11-05.json --out my-run.json
```

No other configuration is needed: the model, both base URLs, the repeats and the
output path all have working defaults and can be overridden with flags. The probes
are fixed, so two runs are comparable without agreement on a protocol.

The second command prints a same/DIFF line per probe and ends with either
`REPRODUCED` or `DOES NOT MATCH (n differing fields)`. **Post that verdict line,
not the two JSON files.** If you want to post this to a curation list, include the
date, the endpoint, the model id and an affiliation statement.

## How to read a mismatch

At three repeats per probe, a confidence interval on a pass count is wide. That
makes some differences meaningless:

- **A single differing pass count is weak evidence.** `3/3 vs 2/3` on one probe,
  with the downgrade flag absent in both, is consistent with the same underlying
  rate. Re-run before drawing a conclusion.
- **A `downgrade` flag that appears where the baseline had none is the signal
  worth acting on.** That is the only case where the relay failed a probe the
  reference passed, which is the specific failure the script exists to detect.
- **A flag that disappears is not necessarily an improvement** - it can be the
  reference having a bad run. Check the per-probe counts, not just the flag list.

The general rule: treat one run as a sample, not as a measurement. The script
prints the per-probe counts precisely so that a reader can see how thin the
evidence is rather than being handed a verdict.

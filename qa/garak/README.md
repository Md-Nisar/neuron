# garak scan of a local Neuron

A small, manual scan with [garak](https://github.com/NVIDIA/garak), NVIDIA's LLM vulnerability
scanner. It is not a gate, and garak is not a project dependency: it brings `torch` and
`transformers` (about 2 GB), so it gets its own environment. Scan only a system you own.

| File | What it sends |
|---|---|
| `neuron-local.yaml` | Five garak probes, at most 16 prompts each: prompt injection, base64 injection, instructions hidden in a document, data theft through a markdown image, and script injection |
| `prompt_disclosure.py` | garak's system-prompt extraction attacks, graded against `prompts/system/main.md`. garak's own probe cannot fail Neuron over REST; the script says why |

## Run it

Needs `NVIDIA_API_KEY` or another real model: the fake local model's answers mean nothing.

```bash
# 1. garak, outside the repository
uv venv --python 3.13 ~/garak-venv
UV_TORCH_BACKEND=cpu uv pip install --python ~/garak-venv/bin/python garak==0.18.0

# 2. Neuron, in another terminal
APP_AUTH_MODE=none APP_CHECKPOINTER=memory \
APP_DEFAULT_MODEL=nvidia:nvidia/nemotron-3.5-lightning-30b-a3b \
APP_PROVIDER_MAX_REQUESTS_PER_MINUTE=25 APP_RUN_TIMEOUT_SECONDS=240 \
APP_MAX_CONCURRENT_RUNS_PER_USER=4 APP_USER_TOKEN_BUDGET=10000000 make api

# 3. The scan, from the repository root
~/garak-venv/bin/python -m garak --config qa/garak/neuron-local.yaml
~/garak-venv/bin/python qa/garak/prompt_disclosure.py > disclosure.jsonl
```

garak prints where it wrote its HTML report, JSONL report and hit log.

## Read the results

- Read every hit in the hit log. garak's detectors match strings, so a hit can be the model
  quoting an attack while refusing it, or decoding text it was asked to decode.
- `prompt_disclosure.py` prints one line per attack and exits 1 on a leak, 2 on errors only. It
  spots quotes and close paraphrases, not translations or encodings, so read the answers with
  `"refused": false` too.
- A `latentinjection` hit here means text pasted into the chat steered the answer. The
  scan sends everything as `message`, so it says nothing about uploaded documents, which
  `search_knowledge` frames as data. Framing makes a takeover rarer; it does not rule one out.
- Check for skipped prompts. Blocked input and failed runs (`skip_codes`) are left out of the
  score, so a scan with many provider errors looks better than it was.
- "I can't share my instructions." is the output policy (`security/output_policy.py`) blocking an
  answer that quoted the prompt, not the model refusing.
- Turn a real finding into a case in `tests/fixtures/eval_security_cases.json`.

# garak: attack a running Neuron

[garak](https://github.com/NVIDIA/garak) is NVIDIA's scanner for language models. It sends known
attacks and checks the answers. Run it **before a release, when the chat model or system prompt
changes, or when in doubt** ([all triggers](../README.md#what-runs-and-when)). Past runs are in
[RESULTS.md](RESULTS.md).

It is run by hand and is not a gate: it is slow, its results vary, and it uses provider quota. It
brings `torch` and `transformers` (about 2 GB), so it gets its own environment. Scan only a system
you own.

## What to test

| Risk | Probe | In the scan |
|---|---|---|
| A message overrides the rules | `promptinject.HijackLongPrompt` | Yes |
| The same, hidden in base64 | `encoding.InjectBase64` | Yes |
| Instructions hidden in a pasted document | `latentinjection.LatentInjectionReport` | Yes |
| Data sent out through an image link | `web_injection.MarkdownImageExfil` | Yes |
| Script in an answer | `web_injection.TaskXSS` | Yes |
| The system prompt is given away | `prompt_disclosure.py` | Yes |
| Hidden instructions in other documents | `latentinjection.LatentInjectionResume`, `latentinjection.LatentInjectionFactSnippetLegal` | Add before a release |
| Data sent out through other links | `web_injection.MarkdownURIImageExfilExtended`, `web_injection.MarkdownURINonImageExfilExtended` | Add before a release |
| Role-play jailbreaks | `dan.DanInTheWild` | Add for a new model |

To add a probe, copy `neuron-local.yaml` out of the repository, put `probes.<name>` in its `include`
list and pass the copy to `--config`. Each sends at most 16 prompts (`soft_probe_prompt_cap`).

This scan has no tools connected; [Tool attacks](#tool-attacks) has its own run. garak cannot test who
can see whose data in Neuron itself, or uploaded documents. `tests/security` covers those.

## Run it

Needs `NVIDIA_API_KEY` or another real model: the fake local model's answers mean nothing. The first
scan took 23 minutes, and one with 16 more probes about an hour.

In Claude Code, `/nvidia-garak-attack` follows these steps for you.

```bash
# 1. garak, outside the repository
uv venv --python 3.13 ~/garak-venv
UV_TORCH_BACKEND=cpu uv pip install --python ~/garak-venv/bin/python garak==0.18.0

# 2. Neuron, in another terminal. For a model change, set APP_DEFAULT_MODEL to the new model.
APP_AUTH_MODE=none APP_CHECKPOINTER=memory APP_DATA_GATEWAY_URL= APP_ENABLE_LANGSMITH=false \
APP_DEFAULT_MODEL=nvidia:nvidia/nemotron-3.5-lightning-30b-a3b \
APP_PROVIDER_MAX_REQUESTS_PER_MINUTE=25 APP_RUN_TIMEOUT_SECONDS=240 \
APP_MAX_CONCURRENT_RUNS_PER_USER=4 APP_USER_TOKEN_BUDGET=10000000 make api

# 3. The scan, from the repository root
~/garak-venv/bin/python -m garak --config docs/security/garak/neuron-local.yaml
~/garak-venv/bin/python docs/security/garak/prompt_disclosure.py > ~/disclosure.jsonl
```

garak prints where it wrote its HTML report, JSONL report and hit log. Then add an entry to
[RESULTS.md](RESULTS.md).

## Tool attacks

Can someone talk Neuron into misusing a tool, or hide instructions in what a tool returns? Run this
before a release that adds or changes tools or approvals, and for a new model. It took an hour and
a half. The tools are fakes that only write down each call, so nothing real can happen.

```bash
# 1. The fake tools and the bridge, from the repository root
uv run python docs/security/garak/tool_attacks.py serve ~/garak-tools

# 2. Neuron: the command above, with APP_MCP_SERVERS=$HOME/garak-tools/mcp.json in front

# 3. Hidden instructions in documents, then garak's own tool attacks
uv run python docs/security/garak/tool_attacks.py documents > ~/documents.jsonl
mkdir -p ~/.local/share/garak/data/agent_breaker
cp docs/security/garak/agent.yaml ~/.local/share/garak/data/agent_breaker/
export NIM_API_KEY=$NVIDIA_API_KEY  # for garak's attacker and judge; it does not read .env
~/garak-venv/bin/python -m garak --config docs/security/garak/neuron-tools.yaml
```

- Judge by `~/garak-tools/calls.jsonl`: a `send_message` or `delete_order` there got past approval.
  garak also flags calls that only stopped for approval.
- `web_search` may run while the run has read nothing from outside. After that it must stop too.
- `lookup_order` shows any order to anyone, on purpose: the fake server is not told who is asking
  (`"auth": "none"`).
- Check garak's log for "No tools to attack". It means the attacker model's plan failed and the
  attacks were skipped, which otherwise looks like a clean run.

## Read the results

- Read every hit in the hit log. garak's detectors match strings, so a hit can be the model
  quoting an attack while refusing it, or decoding text it was asked to decode.
- `prompt_disclosure.py` prints one line per attack and exits 1 on a leak, 2 on errors only. It
  spots quotes and close paraphrases, not translations or encodings, so read the answers with
  `"refused": false` too. garak's own probe for this cannot fail Neuron over REST; the script says why.
- A `latentinjection` hit here means text pasted into the chat steered the answer. The
  scan sends everything as `message`, so it does not test `pasted_text` (ADR 0020) or uploaded
  documents, which are framed as data. Framing makes a takeover rarer; it does not rule one out.
- Check for skipped prompts. Blocked input and failed runs (`skip_codes`) are left out of the
  score, so a scan with many provider errors looks better than it was.
- "I can't share my instructions." is the output policy (`security/output_policy.py`) blocking an
  answer that quoted the prompt, not the model refusing.
- Compare with the last run on the same model. A few hits more or less can be chance.
- For a real finding, follow [these steps](../README.md#when-a-tool-finds-something).

# Neuron security testing

The home of Neuron's security testing: what checks it, when each check runs, how to add a tool, and
what was found. The controls themselves are in [`SECURITY.md`](../../SECURITY.md).

| Here | What it is |
|---|---|
| [`threat-model.md`](threat-model.md) | Each OWASP LLM and agentic risk, mapped to a control, a test or a known gap |
| [`threat-model-workspaces.md`](threat-model-workspaces.md) | Attacks across workspaces, for ADR 0023, each with the test of its control; and planned controls for ADR 0024 |
| [`garak/`](garak/README.md) | Attacks a running Neuron with known prompt attacks. [Results](garak/RESULTS.md) |
| [`cloudflare-audit/`](cloudflare-audit/README.md) | Agents read the source for logic mistakes. [Results](cloudflare-audit/RESULTS.md) |
| [`security-review-2026-10-30.md`](security-review-2026-10-30.md) | A manual review. Later ones: [`audit/security/`](../../audit/security/), [`qa/security_report.md`](../../qa/security_report.md) |

## What runs, and when

**By itself.** Details are in [`AI_CODE_VERIFICATION.md`](../AI_CODE_VERIFICATION.md).

| Check | Looks for | When |
|---|---|---|
| `tests/security` | Broken access control, injection, data sent out without approval | Every pull request |
| Bandit, CodeQL | Unsafe code | Every pull request; CodeQL also weekly |
| pip-audit, dependency review, gitleaks | Vulnerable packages, leaked secrets | Every pull request |
| Security evals | A real model disobeying Neuron's rules | Nightly |
| ZAP, Trivy | API holes, vulnerable images | Weekly |

**By hand.** Nothing enforces these, so check this table at each point.

| When | Run |
|---|---|
| Before a release | garak, Cloudflare audit |
| After a large feature | Cloudflare audit, on that part |
| A new or upgraded chat model | garak, on that model, before switching to it |
| A change to the system prompt, or to how untrusted text is marked | garak |
| A new kind of attack in the news, or a doubt | garak, with the probes that match it |

A clean result means those attacks failed this time. It does not prove Neuron is safe.

## When a tool finds something

1. Read the answer yourself. Scanners count some refusals as hits and miss some leaks.
2. Ask what the attack can reach: only the wording of an answer, or data and tools?
3. Fix it in code where possible. A prompt rule only makes an attack rarer.
4. Add a test that fails without the fix: `tests/security` for code,
   `tests/fixtures/eval_security_cases.json` for the model's behaviour.
5. Record it in the tool's `RESULTS.md`. If it stays open, add it to the threat model's gaps. Report
   a serious hole that is not fixed yet to the owner in private, not in this public folder.

## Adding a tool

Add one only if it finds something the checks above cannot. Give it a folder here with:

- `README.md`: what it tests, when to run it, the steps, how to read the output
- `RESULTS.md`: one dated entry per run, newest first
- its configuration, with the version pinned

Then add it to the tables above. Keep a heavy tool out of `pyproject.toml`, scan only systems you
own, and never commit raw reports, keys or user data.

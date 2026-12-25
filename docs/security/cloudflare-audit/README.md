# Cloudflare security audit: read the source for logic mistakes

[security-audit](https://github.com/cloudflare/security-audit-skill) is Cloudflare's skill for coding
agents (MIT). One agent reads each part of the code, others look across parts, and a second one tries
to disprove each finding. It finds what the [automatic checks](../README.md#what-runs-and-when)
cannot: a route without the check its neighbours have, or access that ended and still works. Run it
**before a release and after a large feature**. Past runs are in [RESULTS.md](RESULTS.md).

It is run by hand and is not a gate: it takes hours of model use, and two runs find different things.
Its findings are leads from reading, not proof.

## Run it

In Claude Code, `/cloudflare-security-audit` follows these steps for you.

```bash
# 1. The skill, pinned, outside the repository. Read the changes before raising the commit.
git clone https://github.com/cloudflare/security-audit-skill.git ~/security-audit-skill
git -C ~/security-audit-skill checkout ff8913ca900023b4b50b7d0db54fb9c321d7d29f
SKILL_DIR=~/security-audit-skill/skills/security-audit

# 2. What it would run, for free. Give --scope for each part, or none for everything.
node $SKILL_DIR/advise.cjs --repo . --scope src/neuron_agent/security --scope src/neuron_agent/api
```

3. Look at the number of agents and hours, and choose the steps. Leave out the dependency steps unless
   there is a reason: pip-audit and dependency review do that on every pull request, and those steps
   send package names to a public database.
4. Let the agent follow `$SKILL_DIR/UNIT-REVIEW.md` for the chosen steps. Use a disposable container
   or a cloud session, and an output folder outside the repository.

The estimate on 2026-12-25 was 72 agents and 1.4 hours for the workspace code (76 files), and 148
agents and 2.8 hours for everything.

## Read the results

Follow "[When a tool finds something](../README.md#when-a-tool-finds-something)". Confirm each finding
in the code, with a failing test where possible, before fixing it. Never commit the report or its
baseline: they list holes that are not fixed yet. Give a serious one to the owner in private.

"""The Data Gateway's module boundaries (ADR 0016 consequences; DG-01.02, #679).

The gateway is a separate process that holds database credentials, so the agent process must
never load it, and it must never depend on the agent's layers or the Knowledge Engine.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "neuron_agent"
GATEWAY = PACKAGE / "data_gateway"
# ADR 0016, consequences: `data_gateway/` imports nothing from these.
_FORBIDDEN = {"api", "services", "graphs", "agents", "models", "knowledge"}
# Neuron's data tools (DG-01.12) may share the contract's models, and nothing else.
# The service that manages a workspace's own source (DG-05.09) may share the models of that.
_ALLOWED_FROM_OUTSIDE = {
    "tools": {"neuron_agent.data_gateway.contract"},
    "services/data_sources.py": {"neuron_agent.data_gateway.source_contract"},
}


def _imports(path: Path) -> set[str]:
    """Absolute `neuron_agent...` modules a file imports (a `from x import y` may name module y)."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return {name for name in names if name.startswith("neuron_agent.")}


def gateway_violations(package: Path) -> set[str]:
    gateway = package / "data_gateway"
    return {
        f"{path.relative_to(package).as_posix()} imports {module}"
        for path in gateway.rglob("*.py")
        for module in _imports(path)
        if module.split(".")[1] in _FORBIDDEN
    }


def outside_violations(package: Path) -> set[str]:
    found = set()
    for path in package.rglob("*.py"):
        name = path.relative_to(package)
        layer = name.parts[0]
        if layer == "data_gateway":
            continue
        allowed = _ALLOWED_FROM_OUTSIDE.get(
            name.as_posix(), _ALLOWED_FROM_OUTSIDE.get(layer, set())
        )
        for module in _imports(path):
            if not module.startswith("neuron_agent.data_gateway"):
                continue
            # `from neuron_agent.data_gateway import contract` names the package and the module.
            if module == "neuron_agent.data_gateway" or any(
                module == a or module.startswith(f"{a}.") for a in allowed
            ):
                continue
            found.add(f"{path.relative_to(package).as_posix()} imports {module}")
    return found


def test_the_gateway_package_exists() -> None:
    assert (GATEWAY / "__init__.py").is_file()


def test_gateway_never_imports_the_agent_layers_or_knowledge() -> None:
    assert not gateway_violations(PACKAGE), sorted(gateway_violations(PACKAGE))


def test_nothing_outside_imports_the_gateway_except_tools_and_the_contract() -> None:
    assert not outside_violations(PACKAGE), sorted(outside_violations(PACKAGE))


def test_a_forbidden_import_is_reported_by_name(tmp_path: Path) -> None:
    (tmp_path / "data_gateway").mkdir()
    (tmp_path / "data_gateway" / "executor.py").write_text(
        "from neuron_agent.knowledge import retrieval\n", encoding="utf-8"
    )
    (tmp_path / "services").mkdir()
    (tmp_path / "services" / "svc.py").write_text(
        "import neuron_agent.data_gateway.executor\n"
        "import neuron_agent.data_gateway.source_contract\n",
        encoding="utf-8",
    )
    (tmp_path / "services" / "data_sources.py").write_text(
        "from neuron_agent.data_gateway.source_contract import Problem\n"
        "import neuron_agent.data_gateway.contract\n",
        encoding="utf-8",
    )
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "data.py").write_text(
        "from neuron_agent.data_gateway.contract import Envelope\n"
        "from neuron_agent.data_gateway.executor import run\n",
        encoding="utf-8",
    )
    assert gateway_violations(tmp_path) == {
        "data_gateway/executor.py imports neuron_agent.knowledge",
        "data_gateway/executor.py imports neuron_agent.knowledge.retrieval",
    }
    assert outside_violations(tmp_path) == {
        "services/data_sources.py imports neuron_agent.data_gateway.contract",
        "services/svc.py imports neuron_agent.data_gateway.executor",
        "services/svc.py imports neuron_agent.data_gateway.source_contract",
        "tools/data.py imports neuron_agent.data_gateway.executor",
        "tools/data.py imports neuron_agent.data_gateway.executor.run",
    }


def test_project_docs_state_the_boundary() -> None:
    for name in ("AGENTS.md", "CLAUDE.md", "ARCHITECTURE.md", "SECURITY.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "0016-structured-data-gateway.md" in text, name
        assert "data_gateway/" in text, name
    for name in ("AGENTS.md", "CLAUDE.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "tests/unit/test_data_gateway_boundaries.py" in text, name

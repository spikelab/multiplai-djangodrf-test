"""The import graph of the tenant-foundation apps, read with `ast` (no import-linter dependency).

Layers: tenancy <- customers, catalog <- audit <- invoicing <- payments <- subscriptions <-
webhooks. Any app may import `audit.services` for its `record_event` calls. The one upward edge
is `audit` -> `webhooks.services` (design D7): `record_event` imports `enqueue_deliveries` inside
its body to fan events out to webhook endpoints.
"""

import ast
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
PACKAGES = (
    "tenancy",
    "customers",
    "catalog",
    "audit",
    "invoicing",
    "payments",
    "subscriptions",
    "webhooks",
)
FIRST_PARTY = PACKAGES
SANCTIONED = "audit.services"
# The single sanctioned upward edge (design D7): audit -> webhooks.services.
FANOUT_IMPORTER = "audit"
FANOUT = "webhooks.services"

# Other first-party packages each package may import, besides itself and audit.services.
ALLOWED = {
    "tenancy": set(),
    "customers": {"tenancy"},
    "catalog": {"tenancy"},
    "audit": {"tenancy", "customers", "catalog"},
    "invoicing": {"tenancy", "customers", "catalog", "audit"},
    "payments": {"tenancy", "customers", "catalog", "audit", "invoicing"},
    "subscriptions": {"tenancy", "customers", "catalog", "audit", "invoicing", "payments"},
    "webhooks": {
        "tenancy",
        "customers",
        "catalog",
        "audit",
        "invoicing",
        "payments",
        "subscriptions",
    },
}


def _modules(package: str) -> list[Path]:
    root = BASE_DIR / package
    return sorted(
        path for path in root.rglob("*.py") if "migrations" not in path.relative_to(root).parts
    )


def _imported_names(path: Path) -> list[str]:
    """Dotted names each import statement brings in; relative imports stay inside the package."""
    names = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _first_party_edges(package: str) -> list[tuple[str, str]]:
    edges = []
    for path in _modules(package):
        for name in _imported_names(path):
            top = name.split(".", 1)[0]
            if top in FIRST_PARTY:
                edges.append((str(path.relative_to(BASE_DIR)), name))
    return edges


def _violates(package: str, name: str) -> bool:
    top = name.split(".", 1)[0]
    if top == package or top in ALLOWED[package]:
        return False
    if package == FANOUT_IMPORTER and (name == FANOUT or name.startswith(FANOUT + ".")):
        return False
    return not (name == SANCTIONED or name.startswith(SANCTIONED + "."))


def test_each_package_has_modules_outside_migrations():
    for package in PACKAGES:
        assert _modules(package), f"{package} has no module outside migrations"


def test_scan_sees_the_imports_the_apps_already_make():
    # Guards against a scanner that passes because it reads nothing.
    customers_edges = {name for _, name in _first_party_edges("customers")}
    assert any(name.startswith("tenancy.") for name in customers_edges), customers_edges
    assert "audit.services" in customers_edges, customers_edges


def test_import_graph_follows_the_layers():
    violations = [
        (module, name)
        for package in PACKAGES
        for module, name in _first_party_edges(package)
        if _violates(package, name)
    ]
    assert violations == []


def test_scan_sees_the_audit_to_webhooks_fanout_edge():
    audit_edges = {name for _, name in _first_party_edges("audit")}
    assert "webhooks.services.enqueue_deliveries" in audit_edges, audit_edges

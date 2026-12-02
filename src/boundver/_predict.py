"""Conservative routing from a captured configuration and proposed paths."""


from ._consumer_graph import affected_consumer_groups, resolve_slice_components
from ._utils import FACETS, ConfigError, GuardrailError, _PathGlobOperation, _is_glob, _normalize_declared_path
from ._version_paths import version_file_repo_path


MAX_PREDICTED_PATHS = 1000
MAX_PREDICTION_REASONS = 10000


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root + "/")


def _selects(path: str, declaration: str, work: _PathGlobOperation) -> bool:
    work.spend()
    selector = _normalize_declared_path(declaration)
    if _is_glob(selector):
        return work.matches(path, selector, allow_descendants=True, allow_ancestors=True)
    return _under(path, selector) or _under(selector, path)


def _literal_prefix(selector: str) -> str:
    prefix = []
    for segment in _normalize_declared_path(selector).split("/"):
        if _is_glob(segment):
            break
        prefix.append(segment)
    return "/".join(prefix)


def _may_overlap(left: str, right: str) -> bool:
    left_prefix, right_prefix = _literal_prefix(left), _literal_prefix(right)
    return (
        not left_prefix or not right_prefix
        or _under(left_prefix, right_prefix) or _under(right_prefix, left_prefix)
    )


def _derived_outputs(path: str, derivations: dict, work: _PathGlobOperation) -> list:
    pending = [path]
    visited = {path}
    reasons = set()
    while pending:
        current = pending.pop()
        for name, definition in sorted(derivations.items()):
            work.spend()
            for field in ("inputs", "outputs", "evidence"):
                selectors = definition.get(field, [])
                if isinstance(selectors, str):
                    selectors = [selectors]
                for selector in selectors:
                    if _is_glob(current):
                        work.spend()
                        matches = _may_overlap(current, selector)
                    else:
                        matches = _selects(current, selector, work)
                    if not matches:
                        continue
                    for declaration in definition["outputs"]:
                        work.spend()
                        output = _normalize_declared_path(declaration)
                        reasons.add((name, field, selector, output))
                        if output not in visited:
                            visited.add(output)
                            pending.append(output)
    return sorted(reasons)


def predict_paths(config: dict, config_path: str, paths: list[str], *, transitive: bool) -> dict:
    """Use declaration matches to predict routing, without reading proposed paths."""
    if not 1 <= len(paths) <= MAX_PREDICTED_PATHS:
        raise ConfigError(f"Supply between 1 and {MAX_PREDICTED_PATHS} proposed paths")
    proposed = set()
    for raw in paths:
        try:
            path = _normalize_declared_path(raw)
        except ValueError as exc:
            raise ConfigError(f"Invalid proposed path: {exc}") from exc
        if path != raw or ":" in path or _is_glob(path):
            raise ConfigError("Proposed paths must be literal canonical repository-relative paths")
        proposed.add(path)

    components = config["components"]
    work = _PathGlobOperation("Hypothetical path impact", max_steps=500_000)
    matches = []
    possible = set()

    def record(path, name, field, declaration, facets):
        if len(matches) >= MAX_PREDICTION_REASONS:
            raise GuardrailError("Hypothetical impact exceeds the complete reason limit")
        possible.add(name)
        matches.append({
            "path": path, "component": name, "field": field,
            "declaration": declaration, "facets": list(facets),
        })

    for path in sorted(proposed):
        derived = _derived_outputs(path, config.get("derivations", {}), work)
        config_outputs = [reason for reason in derived if _may_overlap(reason[3], config_path)]
        version_roots = {}
        for name, component in sorted(components.items()):
            work.spend()
            root = _normalize_declared_path(component["path"])
            version = version_file_repo_path(root, component.get("version_source") or {})
            if _under(config_path, path):
                record(path, name, "config", config_path, FACETS)
            for derivation, field, selector, _output in config_outputs:
                work.spend()
                record(path, name, f"derivations.{derivation}.{field}", selector, FACETS)
            if version is not None:
                reasons = [("version_source", version)] if _under(version, path) else []
                for derivation, field, selector, output in derived:
                    work.spend()
                    if _may_overlap(output, version):
                        reasons.append((f"derivations.{derivation}.{field}", selector))
                if reasons:
                    version_roots[name] = sorted(set(reasons))
            provider = component.get("boundary", {}).get("provider")
            if isinstance(provider, str) and provider.startswith("custom."):
                record(path, name, "boundary.custom-provider-uncertainty", provider, FACETS)
            for vendor in component.get("vendored_copies", []):
                if _selects(path, vendor, work):
                    record(path, name, "vendored_copies", vendor, ("exact",))
                for derivation, field, selector, output in derived:
                    work.spend()
                    if _may_overlap(output, vendor):
                        record(path, name, f"derivations.{derivation}.{field}", selector, ("exact",))
            if _under(root, path):
                record(path, name, "path", root, FACETS)
            elif _under(path, root):
                record(path, name, "path", root, ("exact",))
                relative = path[len(root) + 1:]
                for facet, fields in (("behavior", ("behavior",)), ("boundary", ("behavior", "boundary", "compat"))):
                    declaration = component.get(facet, {})
                    selectors = declaration.get("paths", [])
                    if facet == "behavior" and "behavior" not in component:
                        record(path, name, "behavior.default", root, fields)
                    for selector in selectors:
                        if _selects(relative, selector, work):
                            record(path, name, f"{facet}.paths", selector, fields)
            for derivation, field, selector, output in derived:
                work.spend()
                if _may_overlap(output, root):
                    record(path, name, f"derivations.{derivation}.{field}", selector, FACETS)

        for name in sorted(components):
            current = name
            seen = set()
            while current in components and current not in seen:
                seen.add(current)
                work.spend()
                if current in version_roots:
                    for field, declaration in version_roots[current]:
                        record(path, name, field, declaration, FACETS)
                    break
                parent = (components[current].get("version_source") or {}).get("component")
                if parent is None:
                    break
                current = parent

    impacted = set()
    external = set()
    consumer_impact = []
    edge_count = sum(len(c.get("consumers", [])) + len(c.get("external_consumers", [])) for c in components.values())
    for name in sorted(possible):
        work.spend(len(components) + edge_count)
        groups = affected_consumer_groups(components, name, transitive=transitive)
        impacted.update(groups["components"])
        external.update(groups["external_consumers"])
        consumer_impact.append({"component": name, **groups})

    selected = possible | impacted
    slices = []
    for name, definition in sorted(config.get("slices", {}).items()):
        work.spend(len(components) + edge_count)
        members = sorted(selected.intersection(resolve_slice_components(definition, components)))
        if members:
            slices.append({"name": name, "components": members})

    return {
        "paths": sorted(proposed),
        "reasons": matches,
        "consumer_impact": consumer_impact,
        "slice_impact": slices,
        "selection": {
            "changed_components": [],
            "possible_components": sorted(possible),
            "impacted_components": sorted(impacted),
            "external_consumers": sorted(external),
            "test_components": sorted(selected),
            "test_slices": [entry["name"] for entry in slices],
        },
    }

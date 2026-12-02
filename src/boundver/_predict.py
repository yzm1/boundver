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
    return work.matches(path, selector) if _is_glob(selector) else _under(path, selector) or _under(selector, path)


def _output_may_belong_to(output: str, root: str) -> bool:
    prefix = []
    for segment in _normalize_declared_path(output).split("/"):
        if _is_glob(segment):
            break
        prefix.append(segment)
    literal_prefix = "/".join(prefix)
    return not literal_prefix or _under(literal_prefix, root) or _under(root, literal_prefix)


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
        derived = set()
        for name, definition in sorted(config.get("derivations", {}).items()):
            for field in ("inputs", "outputs", "evidence"):
                selectors = definition.get(field, [])
                if isinstance(selectors, str):
                    selectors = [selectors]
                for selector in selectors:
                    if _selects(path, selector, work):
                        for output in definition["outputs"]:
                            work.spend()
                            derived.add((name, field, selector, output))
        version_roots = {}
        for name, component in sorted(components.items()):
            work.spend()
            root = _normalize_declared_path(component["path"])
            version = version_file_repo_path(root, component.get("version_source") or {})
            if _under(config_path, path):
                record(path, name, "config", config_path, FACETS)
            if version is not None and _under(version, path):
                version_roots[name] = version
            provider = component.get("boundary", {}).get("provider")
            if isinstance(provider, str) and provider.startswith("custom."):
                record(path, name, "boundary.custom-provider-uncertainty", provider, FACETS)
            for vendor in component.get("vendored_copies", []):
                if _selects(path, vendor, work):
                    record(path, name, "vendored_copies", vendor, ("exact",))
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
            for derivation, field, selector, output in sorted(derived):
                work.spend()
                if _output_may_belong_to(output, root):
                    record(path, name, f"derivations.{derivation}.{field}", selector, FACETS)

        for name in sorted(components):
            current = name
            seen = set()
            while current in components and current not in seen:
                seen.add(current)
                work.spend()
                if current in version_roots:
                    record(path, name, "version_source", version_roots[current], FACETS)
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

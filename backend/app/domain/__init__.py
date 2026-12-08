"""Domain layer: scientific entities, value objects, invariants and ports.

Pure Python. It must not import web, database, workflow or telemetry frameworks; this is
enforced by import-linter (see ``[tool.importlinter]`` in pyproject.toml). The canonical model
is specified in docs/research/scientific-ontology.md and is implemented here.
"""

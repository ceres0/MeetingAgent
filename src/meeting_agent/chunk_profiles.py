"""Load trusted numeric chunking profiles without importing arbitrary builders."""

import json

from meeting_agent.chunking import ChunkingConfig
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.semantic_chunking import SemanticChunkingConfig

_OVERRIDES = {
    "child_chunking": "child_strategy", "parent_chunking": "parent_strategy",
    "chunking_backend": "semantic_backend", "child_max_chars": "max_child_chars",
    "parent_max_chars": "max_parent_chars", "parent_window_radius": "window_radius",
    "semantic_child_min_chars": "min_child_chars",
    "semantic_child_threshold": "child_similarity_threshold",
    "semantic_parent_min_chars": "min_parent_chars",
    "semantic_parent_target_chars": "target_parent_chars",
    "semantic_parent_cohesion_weight": "parent_cohesion_weight",
    "semantic_parent_boundary_penalty": "parent_boundary_penalty",
    "semantic_parent_size_weight": "parent_size_weight",
    "semantic_context_unit_chars": "context_unit_chars",
}
_BUILDERS = {
    "meeting_agent.semantic_chunking.build_semantic_hierarchy": SemanticChunkingConfig,
    "meeting_agent.refined_semantic_chunking.build_refined_semantic_hierarchy": RefinedSemanticChunkingConfig,
}


def resolve_chunking_config(settings):
    if settings.chunking_profile is not None:
        try:
            record = json.loads(settings.chunking_profile.read_text(encoding="utf-8"))
            selected = record["winner_config"]
            constructor = _BUILDERS[selected["builder"]]
            if selected.get("source_assisted"):
                raise ValueError("Source annotations must be ingested explicitly")
            values = dict(selected["config"])
        except (OSError, KeyError, TypeError, ValueError):
            raise ValueError("Invalid frozen chunking selection profile") from None
    elif settings.chunking_engine in {"v3", "v31"}:
        constructor = RefinedSemanticChunkingConfig if settings.chunking_engine == "v31" else SemanticChunkingConfig
        values = {}
    else:
        return ChunkingConfig(
            child_strategy=settings.child_chunking, parent_strategy=settings.parent_chunking,
            semantic_backend=settings.chunking_backend, max_child_chars=settings.child_max_chars,
            max_parent_chars=settings.parent_max_chars, window_radius=settings.parent_window_radius,
            similarity_threshold=settings.chunking_similarity_threshold,
            min_semantic_chars=settings.chunking_min_semantic_chars,
            overlap_turns=settings.parent_overlap_turns,
            protect_dialogue_pairs=settings.parent_protect_dialogue_pairs,
        )
    # A selected embedding profile must not silently become lexical because of a
    # Settings default. Only explicitly supplied options override the profile.
    for option, field in _OVERRIDES.items():
        if option in settings.model_fields_set:
            values[field] = getattr(settings, option)
    try:
        return constructor(**values)
    except (TypeError, ValueError):
        raise ValueError("Invalid semantic chunking profile parameters") from None

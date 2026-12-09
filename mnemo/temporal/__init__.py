"""Módulo Temporal - Versionamento, Branching, Time-Travel."""

from mnemo.temporal.git_like import GitLikeStore
from mnemo.temporal.branching import BranchManager, MergeStrategy
from mnemo.temporal.time_travel import TimeTravel
from mnemo.temporal.diff_semantico import SemanticDiff

__all__ = [
    "GitLikeStore",
    "BranchManager",
    "MergeStrategy",
    "TimeTravel",
    "SemanticDiff",
]
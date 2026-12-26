"""Modular domain repository mixins for StudioStore."""

from runtime.db.repos.avatars import AvatarsRepoMixin
from runtime.db.repos.backgrounds import BackgroundsRepoMixin
from runtime.db.repos.bake_jobs import BakeJobsRepoMixin
from runtime.db.repos.devices import DevicesRepoMixin
from runtime.db.repos.knowledge import KnowledgeRepoMixin
from runtime.db.repos.model_configs import ModelConfigsRepoMixin
from runtime.db.repos.roles import RolesRepoMixin
from runtime.db.repos.settings import SettingsRepoMixin
from runtime.db.repos.voices import VoicesRepoMixin

__all__ = [
    "AvatarsRepoMixin",
    "BackgroundsRepoMixin",
    "BakeJobsRepoMixin",
    "DevicesRepoMixin",
    "KnowledgeRepoMixin",
    "ModelConfigsRepoMixin",
    "RolesRepoMixin",
    "SettingsRepoMixin",
    "VoicesRepoMixin",
]

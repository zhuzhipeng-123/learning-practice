"""Small plugin contribution contract; no generic command bus or sibling imports."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from fastapi import APIRouter

from app.core.model_budget import OUTPUT_TOKEN_MAX, OUTPUT_TOKEN_MIN
from app.core.plugin_manifest import PluginError, PluginManifest


@dataclass(frozen=True)
class ModelTaskSettings:
    label: str
    prompt: str
    contract: str
    purpose: str
    recommended_tokens: int
    token_rationale: str

    def __post_init__(self):
        for name, limit in (('label', 200), ('prompt', 16_000), ('contract', 16_000),
                            ('purpose', 2000), ('token_rationale', 2000)):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise PluginError(f'invalid model task setting: {name}')
        if (type(self.recommended_tokens) is not int
                or not OUTPUT_TOKEN_MIN <= self.recommended_tokens <= OUTPUT_TOKEN_MAX):
            raise PluginError('invalid model task token recommendation')


@dataclass(frozen=True)
class PluginContext:
    manifest: PluginManifest
    _capabilities: Mapping[str, Any]

    def capability(self, name):
        if name not in (*self.manifest.requires, *self.manifest.optional):
            raise PluginError(f'{self.manifest.id} did not declare dependency: {name}')
        value = self._capabilities.get(name)
        if value is None and name in self.manifest.requires:
            raise PluginError(f'{self.manifest.id} requires unavailable capability: {name}')
        return value


@dataclass(frozen=True)
class PluginSpec:
    capabilities: Mapping[str, Any] = field(default_factory=dict)
    routers: tuple[APIRouter, ...] = ()
    templates: Path | None = None
    static: Path | None = None
    model_tasks: Mapping[str, Callable] = field(default_factory=dict)
    startup: Callable | None = None
    exceptions: Mapping[type[Exception], Callable] = field(default_factory=dict)

    def __post_init__(self):
        for name in ('capabilities', 'model_tasks', 'exceptions'):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))
        object.__setattr__(self, 'routers', tuple(self.routers))

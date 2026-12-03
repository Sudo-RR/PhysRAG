"""Named policy modules that decide which tags of a source may be built (SPECIFICATION §4.1,
§9.1). Each applies to one repository. Adding or changing one is a human decision (§9.2)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from physrag.policy.base import TagPolicy
from physrag.policy.tauceti_security import TAUCETI_SECURITY

POLICIES: Final[Mapping[str, TagPolicy]] = MappingProxyType(
    {TAUCETI_SECURITY.name: TAUCETI_SECURITY}
)

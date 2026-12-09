"""Where each declaration of an index sits, at several levels at once (docs/lookup.md,
"Routing by hierarchy").

Every label comes from what the index or its sources already hold; none is guessed:

- **library**: the library of the lookup order whose roots hold the declaration's file;
- **role**: its kind, in five roles: a ``structure`` or ``inductive`` is a structure, a
  ``class`` an interface, an ``instance`` an instance, a ``def``, ``abbrev``, ``opaque`` or
  ``axiom`` a definition, and a ``theorem`` or ``lemma`` a property;
- **subject**, **framework** and **module**: the first two parts below the root of its
  module's name, the first three, and all of them, so ``Mathlib/Algebra/Group/Basic.lean``
  is in subject ``Mathlib/Algebra``, framework ``Mathlib/Algebra/Group`` and module
  ``Mathlib/Algebra/Group/Basic``;
- **namespace**: its name without the last part, shared across libraries, so a Physlib
  declaration in namespace ``Matrix`` sits with Mathlib's;
- **API map**: the nearest directory above its file that holds an ``API-map.md``.

The levels overlap rather than nest: a namespace crosses directories and libraries, and an
API map covers a directory tree of any depth. A declaration has one label at each level,
except at the API-map level, where one outside every mapped directory has none.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Final

GLOBAL: Final = "global"
LIBRARY: Final = "library"
ROLE: Final = "role"
SUBJECT: Final = "subject"
FRAMEWORK: Final = "framework"
NAMESPACE: Final = "namespace"
API_MAP: Final = "api-map"
MODULE: Final = "module"
LEVELS: Final = (GLOBAL, LIBRARY, ROLE, SUBJECT, FRAMEWORK, NAMESPACE, API_MAP, MODULE)
"""Every level, from the whole index down to one file."""
API_MAP_FILE: Final = "API-map.md"
ROLES: Final[Mapping[str, str]] = {
    "structure": "structure",
    "inductive": "structure",
    "class": "interface",
    "class inductive": "interface",
    "instance": "instance",
    "def": "definition",
    "abbrev": "definition",
    "opaque": "definition",
    "axiom": "definition",
    "theorem": "property",
    "lemma": "property",
}
OTHER_ROLE: Final = "other"

type Labels = dict[str, list[str | None]]


def role(kind: str) -> str:
    """The role of a declaration of this kind."""
    return ROLES.get(kind, OTHER_ROLE)


def module_parts(path: str) -> tuple[str, ...]:
    """The parts of a Lean file's module name: ``A/B/C.lean`` gives ``("A", "B", "C")``."""
    pure = PurePosixPath(path)
    return (*pure.parent.parts, pure.stem)


def namespace(name: str) -> str:
    """A declaration's name without its last part, or ``""`` at the root."""
    return name.rpartition(".")[0]


def api_map_directories(paths: Collection[str]) -> frozenset[str]:
    """The directories of the files named ``API-map.md`` among ``paths``."""
    return frozenset(
        str(PurePosixPath(path).parent)
        for path in paths
        if PurePosixPath(path).name == API_MAP_FILE
    )


def api_map_of(path: str, directories: Collection[str]) -> str | None:
    """The nearest directory above the file at ``path`` that holds an API map, if any."""
    parent = PurePosixPath(path).parent
    for directory in (parent, *parent.parents):
        if str(directory) in directories:
            return str(directory)
    return None


def label_rows(
    rows: Sequence[Sequence[object]],
    libraries: Sequence[str],
    api_maps: Mapping[str, Collection[str]],
) -> Labels:
    """Each level's label of each index row ``[source, path, line, kind, name]``.
    ``libraries[i]`` is row i's library, or ``""`` for a row no library serves, which has no
    label at any level. ``api_maps`` gives each source's directories that hold an API map.
    Labels below the library level start with the source, so two sources never share
    one; namespaces are shared."""
    labels: Labels = {level: [] for level in LEVELS}
    for (source, path, _line, kind, name), library in zip(rows, libraries, strict=True):
        if not library:
            for level in LEVELS:
                labels[level].append(None)
            continue
        parts = module_parts(str(path))
        mapped = api_map_of(str(path), api_maps.get(str(source), ()))
        labels[GLOBAL].append(GLOBAL)
        labels[LIBRARY].append(library)
        labels[ROLE].append(f"{library} {role(str(kind))}")
        labels[SUBJECT].append(f"{source}:{'/'.join(parts[:2])}")
        labels[FRAMEWORK].append(f"{source}:{'/'.join(parts[:3])}")
        labels[NAMESPACE].append(namespace(str(name)))
        labels[API_MAP].append(None if mapped is None else f"{source}:{mapped}")
        labels[MODULE].append(f"{source}:{'/'.join(parts)}")
    return labels

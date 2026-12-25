from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter

from app.modules.literature import permissions as literature
from app.modules.medical_institutions import permissions as institutions
from app.modules.ods import permissions as ods
from app.modules.rbac.definition import Permission as Permission

PERMISSIONS = (*institutions.PERMISSIONS, *ods.PERMISSIONS, *literature.PERMISSIONS)


@dataclass(frozen=True)
class Catalog:
    ordered: tuple[Permission, ...]
    codes: frozenset[str]

    def effective(self, *, is_admin: bool, grants: Mapping[int, Set[str]]) -> frozenset[str]:
        if is_admin:
            return self.codes
        result: set[str] = set()
        for selected in grants.values():
            valid: set[str] = set()
            for leaf in self.ordered:
                if leaf.code in selected and valid.issuperset(leaf.requires):
                    valid.add(leaf.code)
            result.update(valid)
        return frozenset(result)


def build_catalog(leaves: Iterable[Permission]) -> Catalog:
    index: dict[str, Permission] = {}
    for leaf in leaves:
        if not leaf.code or leaf.code in index:
            raise ValueError("invalid or duplicate permission")
        index[leaf.code] = leaf
    if any(dep not in index for leaf in index.values() for dep in leaf.requires):
        raise ValueError("unknown permission prerequisite")
    graph = TopologicalSorter({p.code: p.requires for p in index.values()})
    try:
        ordered = tuple(index[code] for code in graph.static_order())
    except CycleError as error:
        raise ValueError("cyclic permission prerequisites") from error
    return Catalog(ordered, frozenset(index))


CATALOG = build_catalog(PERMISSIONS)

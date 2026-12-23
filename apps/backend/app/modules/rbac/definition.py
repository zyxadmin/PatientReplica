from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class Menu:
    order: int
    key: str
    name: str


DATA_CENTER = Menu(order=1, key="data_center", name="数据中心")


@dataclass(frozen=True, order=True)
class Module:
    menu: Menu
    order: int
    key: str
    name: str


@dataclass(frozen=True)
class Permission:
    code: str
    name: str
    requires: tuple[str, ...] = ()
    module: Module | None = None
    order: int = 0

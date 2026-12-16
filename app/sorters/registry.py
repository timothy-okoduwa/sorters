from .base import SorterDefinition
from .cpanel import CPANEL_SORTER
from .roundcube import ROUNDCUBE_SORTER
from .smartermail import SMARTERMAIL_SORTER

SORTERS: dict[str, SorterDefinition] = {
    SMARTERMAIL_SORTER.id: SMARTERMAIL_SORTER,
    CPANEL_SORTER.id: CPANEL_SORTER,
    ROUNDCUBE_SORTER.id: ROUNDCUBE_SORTER,
}


def get_sorter(sorter_id: str) -> SorterDefinition:
    if sorter_id not in SORTERS:
        raise KeyError(f"Unknown sorter: {sorter_id}")
    return SORTERS[sorter_id]


def list_sorters() -> list[dict]:
    return [sorter.to_dict() for sorter in SORTERS.values()]

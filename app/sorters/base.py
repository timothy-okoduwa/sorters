from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class SorterDefinition:
    """Definition for a webmail/lead sorter plugin."""

    id: str
    name: str
    description: str
    url_pattern: str
    build_urls: Callable[[str], list[str]]
    detect: Callable[[str, str, int], bool]
    default_timeout_ms: int = 15000
    render_wait_ms: int = 0
    allow_redirects_status: bool = False
    user_agent: str | None = None
    badge_color: str = "#6366f1"
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "url_pattern": self.url_pattern,
            "default_timeout_ms": self.default_timeout_ms,
            "render_wait_ms": self.render_wait_ms,
            "badge_color": self.badge_color,
            "tags": self.tags,
        }

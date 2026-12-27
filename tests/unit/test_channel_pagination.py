from __future__ import annotations

from types import SimpleNamespace

from datasentinel_application.channels import (
    iterate_enabled_channels,
    iterate_enabled_channels_by_type,
)


class _PagedRepo:
    def __init__(self, pages: list[SimpleNamespace]) -> None:
        self.pages = pages
        self.calls: list[tuple[object, int, str | None]] = []

    def list_enabled_channels(self, organization_id: str, limit: int, cursor: str | None):
        self.calls.append((organization_id, limit, cursor))
        return self.pages.pop(0)

    def list_enabled_channels_by_type(self, channel_type: str, limit: int, cursor: str | None):
        self.calls.append((channel_type, limit, cursor))
        return self.pages.pop(0)


def test_channel_iterators_follow_cursor_pages() -> None:
    repo = _PagedRepo(
        [
            SimpleNamespace(items=["a", "b"], next_cursor="c1"),
            SimpleNamespace(items=["c"], next_cursor=None),
        ]
    )
    assert list(iterate_enabled_channels(repo, "org-1", page_size=2)) == ["a", "b", "c"]
    assert repo.calls == [("org-1", 2, None), ("org-1", 2, "c1")]

    repo2 = _PagedRepo(
        [
            SimpleNamespace(items=["slack-1"], next_cursor="c2"),
            SimpleNamespace(items=["slack-2"], next_cursor=None),
        ]
    )
    assert list(iterate_enabled_channels_by_type(repo2, "SLACK", page_size=1)) == [
        "slack-1",
        "slack-2",
    ]
    assert repo2.calls == [("SLACK", 1, None), ("SLACK", 1, "c2")]

"""Bounded iterators for notification-channel queries."""

from __future__ import annotations

from collections.abc import Iterator

from datasentinel_application.models import NotificationChannel
from datasentinel_application.ports import Repository

DEFAULT_PAGE_SIZE = 200


def iterate_enabled_channels(
    repo: Repository, organization_id: str, *, page_size: int = DEFAULT_PAGE_SIZE
) -> Iterator[NotificationChannel]:
    cursor: str | None = None
    while True:
        page = repo.list_enabled_channels(organization_id, page_size, cursor)
        yield from page.items
        if not page.next_cursor:
            return
        cursor = page.next_cursor


def iterate_enabled_channels_by_type(
    repo: Repository, channel_type: str, *, page_size: int = DEFAULT_PAGE_SIZE
) -> Iterator[NotificationChannel]:
    cursor: str | None = None
    while True:
        page = repo.list_enabled_channels_by_type(channel_type, page_size, cursor)
        yield from page.items
        if not page.next_cursor:
            return
        cursor = page.next_cursor

"""B04 durable receipt repository port (reuses canonical notifications / draft SQL)."""

from __future__ import annotations

from typing import Protocol

from contracts.v4 import C7NotificationReceipt


class NoticeReceiptRepositoryPort(Protocol):
    def save_receipt(self, receipt: C7NotificationReceipt, *, frozen_template_rev: str) -> None: ...
    def get_receipt(self, logical_notice_id: str) -> C7NotificationReceipt | None: ...
    def get_frozen_template_rev(self, logical_notice_id: str) -> str | None: ...
    def list_receipts(self) -> list[C7NotificationReceipt]: ...


class InMemoryNoticeReceiptRepository:
    """Isolated test-only adapter (never used as live production fallback)."""

    def __init__(self) -> None:
        self._receipts: dict[str, C7NotificationReceipt] = {}
        self._templates: dict[str, str] = {}

    def save_receipt(self, receipt: C7NotificationReceipt, *, frozen_template_rev: str) -> None:
        self._receipts[receipt.logical_notice_id] = receipt
        self._templates.setdefault(receipt.logical_notice_id, frozen_template_rev)

    def get_receipt(self, logical_notice_id: str) -> C7NotificationReceipt | None:
        return self._receipts.get(logical_notice_id)

    def get_frozen_template_rev(self, logical_notice_id: str) -> str | None:
        return self._templates.get(logical_notice_id)

    def list_receipts(self) -> list[C7NotificationReceipt]:
        return list(self._receipts.values())

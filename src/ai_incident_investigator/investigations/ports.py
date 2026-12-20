from __future__ import annotations

from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from ai_incident_investigator.investigations.history import InvestigationPage, InvestigationQuery
from ai_incident_investigator.investigations.records import StoredInvestigation

if TYPE_CHECKING:
    from ai_incident_investigator.knowledge.recommendations import SavedKnowledgeChecks


class StorageError(RuntimeError):
    """The configured investigation store could not complete an operation."""


class InvestigationWriter(Protocol):
    def save(self, record: StoredInvestigation) -> None: ...


class InvestigationStore(InvestigationWriter, Protocol):
    def get(self, investigation_id: UUID) -> StoredInvestigation | None: ...

    def list_investigations(self, query: InvestigationQuery) -> InvestigationPage: ...

    def get_knowledge_checks(self, investigation_id: UUID) -> SavedKnowledgeChecks | None: ...

    def save_knowledge_checks(
        self, investigation_id: UUID, checks: SavedKnowledgeChecks
    ) -> None: ...

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol
from uuid import UUID

from ai_incident_investigator.investigations.history import InvestigationPage, InvestigationQuery
from ai_incident_investigator.investigations.records import StoredInvestigation

if TYPE_CHECKING:
    from ai_incident_investigator.knowledge.recommendations import SavedKnowledgeChecks


class StorageError(RuntimeError):
    """The configured investigation store could not complete an operation."""


class KnowledgeChecksConflict(StorageError):
    """The saved checks changed while a generation was in progress."""


class KnowledgeGenerationInProgress(StorageError):
    """Another request already reserved generation for this investigation."""


KnowledgeGenerationStatus = Literal["idle", "running", "failed", "expired"]


@dataclass(frozen=True)
class StoredKnowledgeChecks:
    snapshot: SavedKnowledgeChecks | None
    revision: int
    generation_status: KnowledgeGenerationStatus

    @property
    def generation_in_progress(self) -> bool:
        return self.generation_status == "running"


class InvestigationWriter(Protocol):
    def save(self, record: StoredInvestigation) -> None: ...


class InvestigationStore(InvestigationWriter, Protocol):
    def get(self, investigation_id: UUID) -> StoredInvestigation | None: ...

    def list_investigations(self, query: InvestigationQuery) -> InvestigationPage: ...

    def get_knowledge_checks(self, investigation_id: UUID) -> StoredKnowledgeChecks: ...

    def reserve_knowledge_generation(
        self, investigation_id: UUID, expected_revision: int
    ) -> AbstractContextManager[UUID]: ...

    def save_knowledge_checks(
        self,
        investigation_id: UUID,
        checks: SavedKnowledgeChecks,
        *,
        expected_revision: int | None = None,
        generation_id: UUID | None = None,
    ) -> None: ...

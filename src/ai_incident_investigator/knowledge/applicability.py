from collections.abc import Iterable

from ai_incident_investigator.investigations.evidence_context import (
    EvidenceTimeScope,
    evidence_time_scope,
)
from ai_incident_investigator.investigations.reports import CollectionStatus, EvidenceSource
from ai_incident_investigator.knowledge.documents import KnowledgeMetadata
from ai_incident_investigator.knowledge.models import ApplicabilityRule, LogPrefixRule, MetricRule
from ai_incident_investigator.knowledge.recommendations import InvestigationExport
from ai_incident_investigator.knowledge.vector_index import SearchHit

_LOG_LEVELS = {"[TRACE]", "[DEBUG]", "[INFO]", "[WARN]", "[ERROR]", "[FATAL]"}


def _log_message(summary: str) -> str:
    level, _, message = summary.partition(" ")
    return message if level in _LOG_LEVELS else summary


def applicable_document_ids(
    investigation: InvestigationExport, documents: Iterable[KnowledgeMetadata]
) -> frozenset[str]:
    """Select documents using the export's original observations and collection outcomes."""
    request, report = investigation.request, investigation.report
    observations = [
        item
        for item in report.evidence
        if evidence_time_scope(request, item)
        in {EvidenceTimeScope.WITHIN_WINDOW, EvidenceTimeScope.OVERLAPS_WINDOW}
    ]
    log_messages = [
        _log_message(item.summary) for item in observations if item.source == EvidenceSource.LOG
    ]
    metric_ids = {item.id for item in observations if item.source == EvidenceSource.METRIC}
    collection_gap = any(
        item.status != CollectionStatus.COLLECTED for item in report.source_collections or ()
    )

    def matches(rule: ApplicabilityRule) -> bool:
        if isinstance(rule, LogPrefixRule):
            return any(message.startswith(rule.prefix) for message in log_messages)
        if isinstance(rule, MetricRule):
            return rule.evidence_id in metric_ids
        return collection_gap

    return frozenset(
        document.id
        for document in documents
        if document.applicability is None or any(matches(rule) for rule in document.applicability)
    )


def applicable_hits(
    investigation: InvestigationExport, hits: tuple[SearchHit, ...]
) -> tuple[SearchHit, ...]:
    """Apply catalog rules to candidate hits while preserving their search order."""
    documents = {hit.chunk.document.id: hit.chunk.document for hit in hits}
    accepted = applicable_document_ids(investigation, documents.values())
    return tuple(hit for hit in hits if hit.chunk.document.id in accepted)

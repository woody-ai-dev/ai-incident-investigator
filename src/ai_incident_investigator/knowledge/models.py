from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ai_incident_investigator.investigations.metric_catalog import metric_definition
from ai_incident_investigator.investigations.reports import CollectionStatus

Identifier = Annotated[
    str,
    Field(pattern=r"^[a-z][a-z0-9-]{0,63}$"),
]

NonEmptyText = Annotated[
    str,
    Field(min_length=1, max_length=200),
]


class KnowledgeModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
    )


class LogPrefixRule(KnowledgeModel):
    kind: Literal["log_prefix"]
    prefix: NonEmptyText


class MetricRule(KnowledgeModel):
    kind: Literal["metric"]
    evidence_id: NonEmptyText

    @field_validator("evidence_id")
    @classmethod
    def validate_metric(cls, value: str) -> str:
        if metric_definition(value) is None:
            raise ValueError("Applicability must name a registered metric evidence ID")
        return value


class CollectionGapRule(KnowledgeModel):
    kind: Literal["collection_gap"]


class InstructionCondition(KnowledgeModel):
    prefix: NonEmptyText
    statuses: tuple[CollectionStatus, ...] = Field(min_length=1, max_length=7)
    allow_evidence_ids: bool = Field(
        default=True, strict=True, exclude_if=lambda value: value is True
    )


ApplicabilityRule = Annotated[
    LogPrefixRule | MetricRule | CollectionGapRule,
    Field(discriminator="kind"),
]


class DocumentMetadata(KnowledgeModel):
    id: Identifier
    title: NonEmptyText
    service: Identifier
    environment: Identifier
    owner: NonEmptyText
    version: Annotated[int, Field(strict=True, ge=1)]
    status: Literal["draft", "approved"]
    reviewed_by: NonEmptyText | None = None
    applicability: tuple[ApplicabilityRule, ...] | None = Field(
        default=None, max_length=10, exclude_if=lambda value: value is None
    )
    instruction_conditions: tuple[InstructionCondition, ...] | None = Field(
        default=None, max_length=10, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def validate_review(self) -> Self:
        if self.status == "approved" and self.reviewed_by is None:
            raise ValueError("Approved documents require reviewed_by")

        if self.status == "draft" and self.reviewed_by is not None:
            raise ValueError("Draft documents must not declare reviewed_by")

        return self


class RunbookMetadata(DocumentMetadata):
    file: Annotated[
        str,
        Field(pattern=r"^[a-z][a-z0-9-]{0,63}\.md$"),
    ]


class RunbookCatalog(KnowledgeModel):
    schema_version: Literal[1]
    documents: tuple[RunbookMetadata, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_unique_documents(self) -> Self:
        ids = [document.id for document in self.documents]
        files = [document.file for document in self.documents]

        if len(ids) != len(set(ids)):
            raise ValueError("Runbook IDs must be unique")

        if len(files) != len(set(files)):
            raise ValueError("Runbook files must be unique")

        return self


class RunbookDocument(KnowledgeModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    metadata: RunbookMetadata
    content: str = Field(min_length=1)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class RunbookChunk(KnowledgeModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    id: str = Field(pattern=r"^chunk-[0-9a-f]{64}$")
    document: RunbookMetadata
    document_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    ingestion_version: Literal["markdown-it-sections-v1"]

    section: str = Field(min_length=1)
    ordinal: Annotated[int, Field(strict=True, ge=0)]
    start_line: Annotated[int, Field(strict=True, ge=1)]
    end_line: Annotated[int, Field(strict=True, ge=1)]

    content: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_lines(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("Chunk end_line must not precede start_line")

        return self

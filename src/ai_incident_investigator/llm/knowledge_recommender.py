import json
import re
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from time import perf_counter_ns
from typing import Annotated, ClassVar, Self

from openai import APIError, OpenAI
from pydantic import AfterValidator, Field, ValidationError, create_model, model_validator

from ai_incident_investigator.investigations.evidence_context import build_evidence_context
from ai_incident_investigator.investigations.reports import Identifier, ReportText, SourceCollection
from ai_incident_investigator.knowledge.models import KnowledgeModel
from ai_incident_investigator.knowledge.recommendations import (
    InvestigationExport,
    KnowledgeCheck,
    KnowledgeRecommendations,
)
from ai_incident_investigator.knowledge.retrieval_context import KnowledgeContext
from ai_incident_investigator.llm.accounting import capture_usage
from ai_incident_investigator.llm.prompts import KNOWLEDGE_PROMPT
from ai_incident_investigator.usage.models import LLMUsage

PROMPT_SHA256 = sha256(KNOWLEDGE_PROMPT.encode("utf-8")).hexdigest()
MAX_INPUT_BYTES = 32_000
HISTORICAL_CHECK_CONDITION = (
    "For historical verification, use supplied incident data or, if available, "
    "retained records or configuration covering the requested incident window. "
)


class RecommendationError(RuntimeError):
    """Knowledge recommendations could not be generated or validated."""

    def __init__(self, message: str, *, usage: LLMUsage | None = None) -> None:
        super().__init__(message)
        self.usage = usage


@dataclass(frozen=True)
class RecommendationResult:
    recommendations: KnowledgeRecommendations
    usage: LLMUsage


@dataclass(frozen=True)
class KnowledgeInstruction:
    knowledge_id: str
    text: str
    allow_evidence_ids: bool = True
    collection_reason: str | None = None


class RecommendationChoice(KnowledgeModel):
    instruction_index: int = Field(strict=True, ge=0)
    reason: ReportText = Field(
        description=(
            "Explain relevance using supplied observations and reference guidance. "
            "Attribute recorded settings to their dated configuration observation; "
            "a simulated log marker does not establish actual gateway configuration. "
            "Collection outcomes do not timestamp source availability; follow collection_context. "
            "Describe the check as proposed, never executed."
        )
    )
    evidence_ids: tuple[Identifier, ...] = Field(default=(), max_length=10)

    @model_validator(mode="after")
    def validate_references(self) -> Self:
        if len(self.evidence_ids) != len(set(self.evidence_ids)):
            raise ValueError("Check evidence IDs must be unique")
        return self


class RecommendationPlan(KnowledgeModel):
    checks: tuple[RecommendationChoice, ...] = Field(max_length=5)
    limitations: tuple[ReportText, ...] = Field(
        default=(),
        max_length=5,
        description=(
            "State gaps and inference limits of this export. Omitted or uninspected records "
            "do not establish that follow-up checks are impossible or cannot be executed. "
            "Describe incident-era configuration as recorded at its timestamp, not as current "
            "configuration. An archive pointer can support inspecting retained records; "
            "their contents remain unknown until inspected. Collection errors do not establish "
            "incident-era unavailability; follow collection_context."
        ),
    )

    @model_validator(mode="after")
    def validate_abstention(self) -> Self:
        if not self.checks and not self.limitations:
            raise ValueError("An empty recommendation set requires an explanation")
        return self


def instruction_choices(
    context: KnowledgeContext, source_collections: Sequence[SourceCollection] | None = None
) -> tuple[KnowledgeInstruction, ...]:
    choices = []
    for hit in context.chunks:
        normalized = hit.chunk.content.replace("\r\n", "\n").replace("\r", "\n")
        for paragraph in re.split(r"\n\s*\n", normalized):
            paragraph = paragraph.strip()
            conditions = [
                condition
                for condition in hit.chunk.document.instruction_conditions or ()
                if paragraph.startswith(condition.prefix)
            ]
            matching_outcomes = [
                outcome
                for outcome in source_collections or ()
                if any(outcome.status in condition.statuses for condition in conditions)
            ]
            if conditions and not matching_outcomes:
                continue
            # Keep complete conditions and negations, reserving room for the condition.
            if paragraph and not paragraph.startswith("#") and len(paragraph) <= 3800:
                allow_evidence_ids = all(item.allow_evidence_ids for item in conditions)
                choices.append(
                    KnowledgeInstruction(
                        hit.chunk.id,
                        paragraph,
                        allow_evidence_ids=allow_evidence_ids,
                        collection_reason=(
                            _collection_reason(matching_outcomes)
                            if conditions and not allow_evidence_ids
                            else None
                        ),
                    )
                )
    return tuple(choices)


def _collection_reason(outcomes: Sequence[SourceCollection]) -> str:
    recorded = ", ".join(
        f"{item.source.value}={item.status.value}"
        for item in sorted(outcomes, key=lambda item: item.source.value)
    )
    return (
        f"The export records collection outcomes: {recorded}. "
        "Source collection outcomes do not include attempt timestamps; "
        "the requested incident window does not establish when these outcomes occurred."
    )


def render_recommendations(
    plan: RecommendationPlan, instructions: Sequence[KnowledgeInstruction]
) -> KnowledgeRecommendations:
    checks: list[KnowledgeCheck] = []
    for check in plan.checks:
        instruction = instructions[check.instruction_index]
        checks.append(
            KnowledgeCheck(
                action=HISTORICAL_CHECK_CONDITION + instruction.text,
                reason=(
                    instruction.collection_reason
                    if instruction.collection_reason is not None
                    else check.reason
                ),
                evidence_ids=check.evidence_ids,
                knowledge_ids=(instruction.knowledge_id,),
            )
        )
    return KnowledgeRecommendations(
        checks=tuple(checks),
        limitations=plan.limitations,
    )


def recommendation_schema(
    evidence_ids: Sequence[str], instructions: Sequence[KnowledgeInstruction]
) -> type[RecommendationPlan]:
    """Bind instruction choices and telemetry references before requesting a plan."""
    evidence = tuple(evidence_ids)
    known_evidence = frozenset(evidence)
    known_knowledge = {item.knowledge_id for item in instructions}
    if not instructions:
        raise ValueError("Knowledge instructions must be nonempty")
    if len(known_evidence) != len(evidence) or known_evidence & known_knowledge:
        raise ValueError("Evidence IDs must be unique and disjoint from knowledge IDs")

    def validate_evidence(value: str) -> str:
        if value not in known_evidence:
            raise ValueError("Reference must identify supplied telemetry evidence")
        return value

    BoundEvidenceId = Annotated[
        Identifier,
        Field(json_schema_extra={"enum": list(evidence)} if evidence else {}),
        AfterValidator(validate_evidence),
    ]

    class BoundRecommendationChoice(RecommendationChoice):
        allowed_instruction_indices: ClassVar[frozenset[int]] = frozenset(range(len(instructions)))
        instruction_index: int = Field(strict=True, ge=0, le=len(instructions) - 1)
        evidence_ids: tuple[BoundEvidenceId, ...] = Field(
            default=(),
            max_length=10
            if evidence and any(item.allow_evidence_ids for item in instructions)
            else 0,
        )

        @model_validator(mode="after")
        def validate_instruction_citations(self) -> Self:
            if self.instruction_index not in self.allowed_instruction_indices:
                raise ValueError("Instruction index does not match this citation policy")
            if self.evidence_ids and not instructions[self.instruction_index].allow_evidence_ids:
                raise ValueError("This instruction does not allow telemetry evidence citations")
            return self

    telemetry_indices = [
        index for index, item in enumerate(instructions) if item.allow_evidence_ids
    ]
    collection_indices = [
        index for index, item in enumerate(instructions) if not item.allow_evidence_ids
    ]
    if telemetry_indices and collection_indices:
        # Express the dependency in JSON Schema as well as local validation.
        class TelemetryRecommendationChoice(BoundRecommendationChoice):
            allowed_instruction_indices: ClassVar[frozenset[int]] = frozenset(telemetry_indices)
            instruction_index: int = Field(
                strict=True, json_schema_extra={"enum": list(telemetry_indices)}
            )

        class CollectionRecommendationChoice(BoundRecommendationChoice):
            allowed_instruction_indices: ClassVar[frozenset[int]] = frozenset(collection_indices)
            instruction_index: int = Field(
                strict=True, json_schema_extra={"enum": list(collection_indices)}
            )
            evidence_ids: tuple[BoundEvidenceId, ...] = Field(default=(), max_length=0)

        return create_model(
            "InstructionBoundRecommendations",
            __base__=RecommendationPlan,
            checks=(
                tuple[TelemetryRecommendationChoice | CollectionRecommendationChoice, ...],
                deepcopy(RecommendationPlan.model_fields["checks"]),
            ),
        )

    return create_model(
        "InstructionBoundRecommendations",
        __base__=RecommendationPlan,
        checks=(
            tuple[BoundRecommendationChoice, ...],
            deepcopy(RecommendationPlan.model_fields["checks"]),
        ),
    )


def build_input(investigation: InvestigationExport, context: KnowledgeContext) -> str:
    """Serialize original observations and reference data, excluding prior analysis."""
    request, report = investigation.request, investigation.report
    if context.service != request.service or context.environment != request.environment:
        raise RecommendationError("Knowledge context does not match the investigation scope")

    evidence_ids = {item.id for item in report.evidence}
    if evidence_ids & {hit.chunk.id for hit in context.chunks}:
        raise RecommendationError("Telemetry and knowledge IDs must be disjoint")

    instructions = instruction_choices(context, report.source_collections)
    if context.chunks and not instructions:
        raise RecommendationError("No complete instruction fits the action budget")

    payload = json.dumps(
        {
            "request": request.model_dump(mode="json"),
            "evidence": [item.model_dump(mode="json") for item in report.evidence],
            "evidence_context": [
                item.model_dump(mode="json", exclude_none=True)
                for item in build_evidence_context(request, report.evidence)
            ],
            "source_collections": (
                [item.model_dump(mode="json") for item in report.source_collections]
                if report.source_collections is not None
                else None
            ),
            "collection_context": {
                "attempt_timestamps": "not_recorded_in_source_collections",
                "duration_ms_meaning": "elapsed_collection_duration",
                "incident_window_meaning": "requested_telemetry_window",
                "incident_availability_from_outcomes": "not_established",
            },
            "missing_data": report.missing_data,
            "knowledge_context": {
                "mode": context.mode,
                "service": context.service,
                "environment": context.environment,
                "instructions_without_telemetry_citations": [
                    index for index, item in enumerate(instructions) if not item.allow_evidence_ids
                ],
                "chunks": [
                    {
                        "knowledge_id": hit.chunk.id,
                        "document_id": hit.chunk.document.id,
                        "section": hit.chunk.section,
                        "instructions": {
                            str(index): instruction.text
                            for index, instruction in enumerate(instructions)
                            if instruction.knowledge_id == hit.chunk.id
                        },
                    }
                    for hit in context.chunks
                ],
            },
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    if len(payload.encode("utf-8")) + len(KNOWLEDGE_PROMPT.encode("utf-8")) > MAX_INPUT_BYTES:
        raise RecommendationError("Recommendation input exceeds the configured size limit")
    return payload


class OpenAIKnowledgeRecommender:
    def __init__(self, client: OpenAI, model: str) -> None:
        self.client = client.with_options(max_retries=0)
        self.model = model

    def recommend(
        self, investigation: InvestigationExport, context: KnowledgeContext
    ) -> RecommendationResult:
        if not context.chunks:
            raise RecommendationError("Recommendation generation requires knowledge context")

        payload = build_input(investigation, context)
        instructions = instruction_choices(context, investigation.report.source_collections)
        schema = recommendation_schema(
            [item.id for item in investigation.report.evidence], instructions
        )
        started_at = datetime.now(UTC)
        started = perf_counter_ns()
        body: object = None
        try:
            raw = self.client.responses.with_raw_response.parse(
                model=self.model,
                instructions=KNOWLEDGE_PROMPT,
                input=[{"role": "user", "content": payload}],
                text_format=schema,
                max_output_tokens=2000,
                temperature=0,
                store=False,
                service_tier="default",
            )
            body = raw.http_response.json()
            response = raw.parse()
        except (APIError, ValidationError, ValueError) as exc:
            usage = capture_usage(
                body,
                requested_model=self.model,
                started_at=started_at,
                duration_ms=(perf_counter_ns() - started) // 1_000_000,
            )
            raise RecommendationError(
                "Recommendation request failed or returned invalid data", usage=usage
            ) from exc

        usage = capture_usage(
            body,
            requested_model=self.model,
            started_at=started_at,
            duration_ms=(perf_counter_ns() - started) // 1_000_000,
        )
        if response.status != "completed" or response.output_parsed is None:
            raise RecommendationError("Model did not return completed recommendations", usage=usage)
        if any(
            part.type == "refusal"
            for item in response.output
            if item.type == "message"
            for part in item.content
        ):
            raise RecommendationError("Model refused the recommendations", usage=usage)

        return RecommendationResult(
            recommendations=render_recommendations(
                RecommendationPlan.model_validate(response.output_parsed.model_dump()), instructions
            ),
            usage=usage,
        )

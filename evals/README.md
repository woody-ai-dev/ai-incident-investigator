# Offline investigation evaluation

This dataset checks the investigation pipeline using synthetic, fixed inputs.
It checks pipeline contracts, not model accuracy. Real-model checks are run
separately and documented in the [validation record](../docs/validation/2026-10-16.md).

The runner calls the real `investigate()` service and JSONL collector.
Metrics and Actuator are supplied as recorded collector results. No HTTP
requests, model calls, API keys, or running containers are required.

## Run

Run from the repository root:

```bash
uv run --locked python scripts/evaluate_investigations.py
```

The command saves per-check results and full reports to
`data/evaluation-results.json`. It exits with code 1 when a scenario fails.
Dataset and fixture files cannot be selected as the output destination.

The result identifies its scope explicitly:

```json
{
  "mode": "offline_pipeline",
  "semantic_quality": "not_evaluated"
}
```

## Scenarios

| Scenario | Required behavior |
| --- | --- |
| `full-evidence-timeout` | Preserve matching logs, metric context, and later Actuator snapshots. |
| `no-matching-evidence` | Exclude other services, environments, and records outside the window. |
| `partial-source-outage` | Preserve available logs and explain source failures. |
| `current-health-only` | Keep current snapshots without assigning them historical timestamps. |

Fixture references and observations are synthetic. They are not captured
production telemetry. Each scenario contains manual review questions for a
future model-output evaluation.

## Automatic checks

- Report validation uses the existing `InvestigationReport` contract.
- Evidence IDs, service identity, and expected log observations must match.
- Historical log and metric timestamps must fit the investigation window.
- Recorded metric and Actuator observations must remain unchanged.
- Expected data gaps and current-snapshot limitations must remain visible.
- Analysis stays disabled, with empty findings and hypotheses.

These checks do not judge whether a natural-language explanation is correct.
The `review_questions` field is not an automatic scoring rule.

## Future model-output review

Before release, generate actual model outputs for these inputs and review them
alongside the evidence and scenario-specific questions. Keep failed outputs too.
Add case IDs, model names, prompt revisions, and repeated runs to the results.

Use the following rubric for each actual analysis:

| Criterion | 0 | 1 | 2 |
| --- | --- | --- | --- |
| Evidence support | Material invented or contradicted claims. | Some claims need clarification. | Material factual claims are supported by cited evidence. |
| Causal reasoning | Treats a symptom as a proven cause. | Qualifies claims but misses alternatives. | Separates observations, hypotheses, and unknown causes. |
| Data limitations | Ignores gaps or confuses current and historical state. | Acknowledges some limitations. | Accounts for missing data and observation times. |
| Next checks | Irrelevant or claims unperformed actions. | Relevant but vague. | Concrete checks that could distinguish the remaining hypotheses. |

Do not interpret 4/4 offline pipeline passes as 100% LLM accuracy. A separate
real-model review has been recorded; its small synthetic dataset and limited
repetitions do not establish production accuracy or reliability.

The single-case `report-readability.json` dataset exercises a short, source-attributed
summary with synthetic restart logs and metric/Actuator context. Run it with
`scripts/evaluate_investigations.py --dataset evals/report-readability.json` for the
offline baseline. The opt-in live runner also grades generated summary length against
the 60-word and two-sentence presentation limits; source support and preserved
uncertainty require review.

An additional [metric interpretation regression suite](metric-boundaries.md)
covers scrape success versus business failure, heap summaries without baselines,
cumulative counters, and incomplete scrape coverage. Its offline results also
check pipeline contracts rather than natural-language correctness.

## Knowledge retrieval

`knowledge-retrieval.json` labels documents for six retrieval queries. The separate
`scripts/evaluate_knowledge.py` command evaluates the existing Qdrant snapshot and
can make billable query-embedding requests. It is an explicit manual operation;
ordinary CI tests use deterministic rankings and vectors. See the [retrieval
evaluation guide](../docs/knowledge.md#retrieval-evaluation) for commands, metric
units, preview mode, and limitations.

## Knowledge recommendation validation

`knowledge-recommendations-validation.json` adds three synthetic RAG scenarios
alongside the unchanged seven-case `knowledge-recommendations.json` baseline.
They exercise known interpretation risks with different observations and without
the simulated payment-timeout log shared by most baseline cases. This is a
supplementary validation suite, not an independent held-out benchmark.

| Scenario | Required behavior |
| --- | --- |
| `heap-summary-without-baseline` | Use heap guidance without inferring pressure, a leak, OOM, recovery, or restart from aggregate summaries. |
| `http-504-counter-only` | Admit payment guidance through the metric rule, without inventing timeout logs or turning a cumulative summary into an interval error count. |
| `empty-metrics-and-late-health` | Distinguish empty metrics from collection failure, and a successfully collected later Actuator DOWN from incident-era health. |

Exports are static JSON files under `fixtures/knowledge-recommendations/`.
CI checks their input contracts, time and metric interpretation metadata,
passage labels, applicability, and collection-only citation policy. These checks
do not generate or grade model explanations. Expected passages and review
questions are evaluation metadata; they are not part of model input.

The three operational runbooks now have a recorded source review and are
available in approved mode. The HTML/PDF examples remain draft references.
Previous preview outputs describe their original corpus, not a validation of
the newly approved snapshot. Rebuild the matching index before recording a new
run; do not reuse preview artifacts as approved results.

The baseline's `scrape-and-late-health` fixture now distinguishes records omitted
from its export from unchecked retention elsewhere. Its earlier unqualified
`unavailable` statement was ambiguous against the existing review question.
This is a correction to synthetic input data, not a new model guardrail. Preserve
the old results and compare both inputs with fixed model, prompt, corpus and
budgets. Keep the source-unreachable control: explicitly reported endpoint
unavailability is a different fact and must not be rewritten as an omission.

Use the existing runner with `--dataset` for an explicit real-model run. Keep
technical expectations, selected-passage coverage, and semantic reviews separate.
See [the validation procedure](../docs/knowledge.md#additional-recommendation-validation)
for index setup, two repetitions, and source-bound review commands. No live model
requests are added to CI.

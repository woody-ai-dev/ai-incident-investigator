# Local knowledge corpus

The local corpus contains Markdown runbooks, an HTML service overview, and a
text-native PDF configuration reference. The HTTP investigation pipeline does not
consume these documents yet. Dense retrieval and cited RAG recommendations are
available through separate CLIs. Reranking and integration into the HTTP investigation workflow are not
implemented.

## Catalogs and review

`runbooks/catalog.json` (schema version 1) lists Markdown runbooks. The general
`knowledge/catalog.json` (schema version 2) lists additional documents and imports
the runbook metadata when `include_runbooks` is true. Imported runbooks retain
their original owner, version, and review status. IDs and source paths must be
unique across the combined catalog.

Documents declare a stable ID, title, exact service/environment scope, owner,
positive integer version, review status, and source filename. General documents
also declare a type: runbook, architecture, configuration, deployment, or
postmortem. General source paths are relative to the repository root; imported
runbook filenames remain relative to `runbooks/` in their original catalog.

An optional `applicability` field lists the conditions that permit a document to
contribute to recommendations. Review these conditions with the document.

| Rule kind | Condition |
| --- | --- |
| `log_prefix` | A log message starts with `prefix`. The comparison is case-sensitive and skips the standard `[LEVEL] ` prefix. |
| `metric` | A metric observation has the registered `evidence_id`. |
| `collection_gap` | A structured source collection outcome has a status other than `collected`. |

Any matching rule permits the document. Log and metric observations must fall
within or overlap the incident window. Collection gap rules use
`report.source_collections`. The request description, query, report summary, and
free-text `missing_data` do not supply signals.

Omitted or `null` applicability preserves the previous eligibility of legacy
documents. An explicit empty list marks a reference-only document. It remains
available for search and context diagnostics and is excluded from recommendation
generation. Editing applicability changes the chunk and collection fingerprints.
Rebuild the index with the desired corpus and mode after changing these rules.
Keep checks with different prerequisites in separately scoped documents. The
local payment runbook covers the simulator. For a real integration, a separate
runbook can require an observation from that integration before providing
guidance on dependency request records, timeout settings, or retry behavior.

An optional `instruction_conditions` list associates an authored paragraph prefix
with allowed source collection statuses. The recommender filters instruction
choices against the export's recorded statuses before generation. Conditions
match the whole source outcome, and any matching condition can permit a paragraph.
Without recorded outcomes, status-conditioned instructions are unavailable.
Set `allow_evidence_ids: false` on a condition when its paragraph is justified by
collection outcomes or gaps rather than telemetry observations. A paragraph
matching any such restriction cannot cite telemetry, even if another matching
condition permits it. Omission preserves the existing citation behavior and
serialized metadata. These annotations are authored policy, not model judgments.
Review these annotations with their source paragraphs. Metadata changes require
a new document version and index snapshot.

New documents start as `draft`. Before approval, review their content against
implemented behavior, source semantics, and operational limits. Replace the owner
role with an accountable maintainer. For the general catalog, use the [approval
command](#approve-a-reviewed-draft) after review.

When changing approved content:

1. Return the document to `draft`, clear `reviewed_by` and remove `source_review` if present.
2. Increment its document version.
3. Review the updated content and approve it explicitly.

For the general catalog, the library's **Upload new version** action performs
the first two steps of this workflow and preserves the previous source file.

Review metadata records a declaration. Engineering review determines whether
the document is correct for its scope. Catalog schema and document versions have
separate meanings. SHA-256 identifies original file bytes, including line endings.

### Add a local draft

From a checkout on macOS or Linux, register a local source and save its extracted
preview for review:

```bash
uv run --locked --extra ingestion python scripts/add_knowledge_draft.py /path/to/notes.md \
  --id deployment-notes --title "Local deployment notes" --type deployment \
  --service order-service --environment local --owner project-maintainer \
  > /tmp/deployment-notes-preview.json
```

Supported extensions are `.md`, `.html`, and `.pdf` (text-native). Markdown
works without `--extra ingestion`. The command checks extraction, copies the
original bytes to `knowledge/<id>.<extension>`, and adds a version 1 entry to
`knowledge/catalog.json` with `status: draft`, `reviewed_by: null`, and
`applicability: []`. Existing IDs and destination files are rejected.

The JSON preview contains the original SHA-256, extracted blocks, and their
source locations. Inspect it alongside the source and the catalog diff. After
editing the draft, [preview its retrieval chunks](#retrieval-chunk-preparation)
to review how the current source is split. Approval remains an explicit catalog
review, and indexing is a separate command.

Run catalog edits separately from draft intake. If the process is forcibly
stopped between writing the source and registering it, check the catalog before
removing any unlisted source or `.draft-*` staging directory and retrying.

### Approve a reviewed draft

On macOS or Linux, prepare one draft from `knowledge/catalog.json` with the
default chunking policy and inspect its preview:

```bash
uv run --locked --extra ingestion python scripts/prepare_knowledge.py \
  --draft deployment-notes > /tmp/deployment-notes-review.json
```

After reviewing the source, metadata and chunks, copy `review_fingerprint` from
that preview into the approval command:

```bash
uv run --locked python scripts/approve_knowledge_draft.py deployment-notes \
  --review-fingerprint '<fingerprint from the reviewed preview>' \
  --reviewed-by 'Reviewer name'
```

The command compares the fingerprint against the current source bytes and
catalog metadata, including the version and applicability. It records
`status: approved`, the reviewer, and `source_review` in one catalog update.
Approved corpus loading checks the recorded source hash and metadata fingerprint.
Existing imported runbooks continue to use the source-review record below.

If content or metadata changes before approval, prepare a new preview and
review the changes. A preview with a custom chunk limit is useful for comparison
and does not issue a fingerprint. The recorded reviewer is a local declaration.
Approval preserves the chosen applicability, including an empty reference-only
list. Run indexing separately when the reviewed version is ready for search.

### Reviewed local-demo corpus

The [source-review record](../knowledge/corpus-review.json) approves three
Markdown runbooks for `order-service / local`: payment timeout version 5,
heap investigation version 2, and incomplete collection version 4. The repository
maintainer identity is `woody-ai-dev`. `reviewed_by` names the actual reviewer,
`Codex source review (2026-12-05)`; this is an explicitly requested AI source
review, not independent human sign-off or a claim about model accuracy.

The record identifies the implementation commit inspected, source paths,
reasoning, exact document hashes, and reviewed metadata including applicability
and instruction conditions. CI checks that approved documents still match that
record. It does not authenticate the reviewer or verify semantic claims. When
content or admission policy changes, return the document to draft, increment its
version, review it again, and update the record before approving it again.

The HTML architecture example and PDF configuration reference remain draft and
reference-only (`applicability: []`). They are not required for the approved
operational corpus. Preview can include them for extraction and search experiments;
approval does not spread from an imported runbook to another document.

Use the default approved mode for the commands below. Approval changes chunk IDs
and collection names, so rebuild the approved index; an old preview collection
cannot supply it. The HTTP investigation pipeline still does not consume RAG.

## Markdown ingestion

The original `load_corpus()` validates all runbook entries and files, including
drafts. `approved_runbooks()` selects only approved runbooks for an exact service
and environment. There are no wildcard scopes or environment fallbacks.

The Markdown chunker uses `markdown-it-py` with its CommonMark preset. Top-level
level-two headings define boundaries, including ATX (`## Checks`) and Setext
headings. Nested headings in lists or block quotes and headings inside code do
not create independent sections. An unclosed fenced code block continues to the
end of the document. Empty top-level level-two headings are rejected.

Normalization removes a single initial BOM and converts CRLF and CR to LF.
Internal whitespace, indentation, blank lines, and trailing newlines are
preserved. The original document is unchanged. The parser identifies boundaries;
chunk content comes from normalized source lines, without HTML rendering.
Concatenating chunks in ordinal order reconstructs the normalized document.

Each Markdown chunk records document metadata, the original source hash,
ingestion version, section label, ordinal, inclusive source-line range, and
content. Labels may contain inline Markdown. IDs are deterministic for document
metadata, source hash, ingestion version, ordinal, and line range. Source or
metadata changes produce new IDs even if normalized text is equivalent.

Sections larger than 6,000 characters are rejected. This is an initial authoring
limit, not a token budget or an optimized retrieval chunk size.

Prepare approved runbooks or explicitly preview drafts:

```bash
uv run --locked python scripts/ingest_runbooks.py
uv run --locked python scripts/ingest_runbooks.py
```

## HTML and PDF extraction

Install the optional document dependencies:

```bash
uv sync --locked --dev --extra ingestion --extra retrieval
```

`load_knowledge_corpus()` validates the combined catalog metadata, then reads and
extracts selected documents. Drafts are excluded unless preview is explicitly
requested. Unlisted files are not read. A selected file that is missing or cannot
be extracted fails the complete call. No selected documents is a valid result.

The Markdown adapter reuses the existing section chunker and its line provenance.
HTML and PDF use Docling and produce intermediate `KnowledgeDocument` blocks;
those blocks are not yet optimized retrieval chunks.

HTML preparation removes `script`, `style`, and `nav` elements. Browser rendering
and local/remote resource fetching are disabled. Docling can normalize HTML
whitespace, including code-block edges; extraction does not guarantee exact source
preservation. Tables are serialized as Markdown without repeating their child
elements.

PDF uses the native, model-free pipeline. OCR, layout models, table models, and
page-image generation are disabled. This mode extracts text from simple
text-native PDFs; it does not reconstruct complex reading order, headings, or
table structure. Images and scanned text are outside this extractor's scope.

Conversion must return a complete success and usable text. Partial conversion is
rejected. Each result retains original metadata, the original file hash, extractor
and library versions, blocks, and extraction limitations.

PDF locations use actual page numbers. HTML locations reference items in the
Docling representation; they are not original DOM anchors. Converted text does
not acquire invented source-line numbers.

Inspect the combined corpus from the repository root:

```bash
uv run --locked --extra ingestion python scripts/ingest_knowledge.py
uv run --locked --extra ingestion python scripts/ingest_knowledge.py --include-drafts
```

The default command selects the three reviewed Markdown runbooks. Explicit
preview includes all five documents, including the two draft HTML/PDF examples,
and marks its output as `mode=preview`. Preview output must not be treated as an
approved search index. The default Markdown-only path needs no conversion extra.

## Evidence and evaluation boundaries

Knowledge documents describe context, recommended checks, and interpretation
limits. They are not telemetry evidence and do not establish the current cause
or prove that a suggested action was executed. A past postmortem is an analogy,
not proof that the current incident has the same cause.

Ingestion does not remove prompt injection, resolve contradictory documents, or
enforce editorial version increments. Document text remains untrusted context in
model requests. Search-time context assembly must retain
relevant interpretation and operational limits; section splitting alone does
not guarantee complete context.

`evals/knowledge-retrieval.json` records document relevance labels. Positive labels
express semantic relevance within a scope independently of approval status.
Static label checks validate labels and references. The retrieval evaluation CLI
below measures Recall@k and reciprocal rank against this small labeled dataset.
These labels do not establish relevance for every chunk of a document. Existing
pipeline and metric-boundary evaluation remain the baseline for telemetry
preservation; generation quality requires separate review.

## Fixtures and checks

HTML and PDF examples and test fixtures are committed files. Tests read fixed
fixtures under `tests/fixtures/knowledge/`; they do not generate or copy them at
runtime. The PDF fixture has known markers on two pages so tests can check text,
original source hash, and page attribution.

Run the full Python checks, including real offline conversion:

```bash
uv sync --locked --dev --extra ingestion --extra retrieval
uv run --locked --extra ingestion --extra retrieval ruff format --check .
uv run --locked --extra ingestion --extra retrieval ruff check .
uv run --locked --extra ingestion --extra retrieval mypy
uv run --locked --extra ingestion --extra retrieval pytest
```

To include PostgreSQL tests in the same run, start Docker and use:

```bash
bash scripts/test_with_postgres.sh --with-ingestion --with-retrieval
```

The script creates an isolated database and removes its container afterwards.

CI installs both `ingestion` and `retrieval` extras before full type checking and
tests. Conversion tests block network connections and do not download models.
Without `ingestion`, `document_conversion` tests are skipped; without `retrieval`,
retrieval tests are skipped. Full type checking requires both extras. The API and
Markdown-only workflow retain their base dependencies. Corpus tests do not require
a model key, database, or running service. PostgreSQL tests have their separate
database requirements described in [persistence](persistence.md#test-databases).
Qdrant server tests require `TEST_QDRANT_URL`; the PostgreSQL helper does not start
Qdrant, so those tests are skipped unless a dedicated test instance is provided.

## Retrieval chunk preparation

Run `uv run --locked --extra ingestion python scripts/prepare_knowledge.py` to prepare
approved documents. Add `--include-drafts` to preview the whole corpus, including
the draft HTML/PDF examples. The default output contains the three reviewed runbooks.

To review one draft after editing its source, select it by catalog ID:

```bash
uv run --locked --extra ingestion python scripts/prepare_knowledge.py --draft deployment-notes
```

The command validates the catalog and prepares chunks from the current source of
that draft. It reads only the selected source file and returns the usual JSON
with `mode: preview`, including the source hash and location for each chunk.
An unknown ID, an approved document, or a preparation error stops the command.
Choose either `--draft` or `--include-drafts`. Both preview modes leave the
catalog and index untouched.

The initial policy limits each chunk to 2,000 Python characters. `--max-characters`
accepts values from 64 through 6,000. This is a character budget, not a model token
budget. Prose uses semchunk without overlap; short adjacent extraction blocks are
not merged. Markdown fences, indented code and pipe tables, plus extracted
HTML/PDF code and tables, remain whole. Oversized protected elements fail clearly.

Each chunk retains metadata, the original source hash, extractor and chunker
versions, library versions, policy, extraction notes, and its original block
location. Character offsets `[start_char, end_char)` refer to extracted block text,
not original PDF bytes or HTML source. Markdown locations still identify the whole
source block; they are not narrowed to invented subchunk line ranges. Splitter
whitespace between prose fragments can be omitted; each returned fragment remains
an exact source slice.

Chunk IDs include content, metadata, policy, provenance and processing versions.
Changing these inputs changes the identity. Preview output remains explicitly
experimental even when some included documents have been approved.
Embedding input assembly must enforce its selected model's token budget, including
any added titles or prefixes. Retrieval quality and chunk-size tuning require
subsequent evaluation.

## Dense retrieval with Qdrant

Install the ingestion and retrieval extras for full checks. Qdrant stores derived
vectors and filter metadata; original files remain the source of document text.
The incident API does not call this retrieval code yet.

Start only Qdrant with the knowledge Compose overlay:

```bash
docker compose -f compose.yaml -f compose.knowledge.yaml up -d qdrant
```

Index approved documents, or explicitly use the separate preview namespace:

```bash
uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/search_knowledge.py index

uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/search_knowledge.py search \
  --query "payment timeout" --service order-service --environment local

# Optional experimental namespace, including draft references:
uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/search_knowledge.py index --include-drafts
```

Index and search commands in either mode need `OPENAI_API_KEY` for nonempty
eligible input. They send embedding text (title,
section and content) or the search query to OpenAI and incur embedding API usage.
`LLM_ENABLED` controls incident generation; this explicit CLI operation is separate.
Successful CLI output reports `embedding_total_tokens`; it is not a billing ledger.
Embedding usage is not yet included in the investigation usage dashboard. An empty
eligible corpus requires neither an API key nor a Qdrant connection.

The baseline uses text-embedding-3-small, 1536 dimensions and cosine similarity.
The cl100k_base tokenizer checks the complete embedding input against 8192 tokens.
Inputs are rejected rather than truncated. The tokenizer may fetch its vocabulary
on first use; it does not download model weights. Unit tests inject a token counter
and mocked SDK HTTP transport, so ordinary tests need no OpenAI access or downloads.
The model name is recorded; it is not a separately pinned dated model snapshot.

Each collection name identifies current chunk IDs, embedding configuration and
approved/preview mode. Search recomputes the current corpus and refuses a missing
or incomplete snapshot. Changes, removals and review status changes therefore
require a new index; old collections cannot silently serve a newer corpus. Empty
approved input never falls back to preview. Returned text and citations come from
the current local chunks, while Qdrant supplies scores and chunk references.

This small-corpus implementation re-extracts documents for each CLI invocation.
Use one index builder per snapshot. Completed snapshots are reused without more
embedding calls; failed partial builds can be retried. Old collections are retained
for explicit cleanup, and no active collection is automatically deleted.

### Check index status

After a review or corpus change, check the snapshot before running an indexing
operation:

```bash
uv run --locked --extra ingestion --extra retrieval \
  python scripts/search_knowledge.py status
```

Use the same `--root`, `--max-characters` and `--include-drafts` as the index
you want to check. The command prepares local chunks and lists the document IDs,
versions, review statuses and source hashes expected in the selected snapshot.
It reads Qdrant for nonempty input and requires no OpenAI key or embedding calls.

| Status | Meaning |
| --- | --- |
| `empty` | The selected corpus has no chunks. Qdrant is not contacted. |
| `missing` | The exact collection for the current corpus and mode is absent. |
| `incompatible` | The expected collection exists with a different vector configuration. |
| `incomplete` | The exact point count differs from the expected chunk count. |
| `ready` | The collection passes the same configuration and count checks as search. |

Approval records a source review. The `ready` result checks the current snapshot
as a whole. It does not verify individual point payloads or the quality of search
results. Use the separate `index` command to build a missing or incomplete
snapshot. A Qdrant connection or authentication error exits with an error.

The character chunk policy remains an authoring baseline. Retrieval size, overlap,
ranking thresholds and model quality are not optimized by these storage tests.
Nearest neighbors are suggestions, not proof of relevance or telemetry evidence.

CI runs real Qdrant Local tests and a separate Qdrant server contract test, both
with deterministic fixture vectors. These verify index behavior, not semantic
quality. To run the server check locally, point TEST_QDRANT_URL at a dedicated test
instance and run `uv run --locked --extra retrieval pytest -m qdrant_server`.

## Retrieval evaluation

Evaluate the already-built current snapshot with the committed query labels:

```bash
uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/evaluate_knowledge.py --k 5
```

This explicit command can make billable embedding API requests for scoped queries.
It does not build or modify the index. Run the index command first with the same
corpus mode and character budget. The positive document labels refer to reviewed
runbooks, so the default approved corpus can supply them. Missing positive
documents are an error before any external client is created. Approval is never
changed automatically by evaluation or indexing.

The command prints one JSON report after a complete successful evaluation. It
records dataset/corpus fingerprints, collection, embedding configuration, chunk
policy, token usage, source chunks, per-case metrics, and macro averages. Exit 0
means the evaluation completed; it does not mean a quality threshold was passed.
No quality threshold is configured in this baseline.

`k` is a chunk cutoff from 1 through 20. Labels refer to documents. Recall@k is
the fraction of labeled documents represented in those chunks, counted once per
document. Reciprocal rank is 1 divided by the first relevant chunk's rank, or 0
if no relevant chunk was retrieved. Mean reciprocal rank averages that value over
positive cases. Duplicate chunks of one document do not increase Recall and are
not removed before computing rank.

Cases with no positive labels have null Recall and reciprocal rank and are
excluded from both averages. The report retains their candidates for inspection.
A query for a scope absent from the corpus returns no candidates without a model
call. A same-scope query with no relevant document can return nearest neighbors;
this baseline does not implement calibrated abstention.

The current dataset contains six hand-written queries and three labeled runbooks.
Document labels are coarse: finding any chunk of a relevant document does not
prove that the exact needed passage was found. Scores describe this small dataset,
not general retrieval accuracy or generated-answer quality.

CI tests use supplied rankings and Qdrant Local with deterministic fixture vectors.
They verify formulas and integration without calling a live model. To compare
chunking policies, rebuild each current snapshot and evaluate with matching
`--max-characters` settings. Keep labels and embedding configuration fixed while
changing one parameter. Reranking, hybrid retrieval and generation evaluation
remain separate work.

## Knowledge context assembly

The `context` subcommand searches the current snapshot and assembles whole chunks:

```bash
uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/search_knowledge.py context \
  --query "payment timeout" --service order-service --environment local \
  --limit 10 --context-max-chunks 3 --context-max-bytes 12000
```

Build the matching index first with the same corpus mode and `--max-characters`.
The command can make a billable query-embedding request. An empty eligible corpus
needs no API key or Qdrant connection and produces an empty scoped context.

`--limit` bounds retrieved candidates, while `--context-max-chunks` bounds selected
chunks. Both accept values from 1 through 20. The context byte budget defaults to
12000 and accepts values from 512 through 24000. These are initial operational
bounds, not empirically optimized retrieval settings or model token limits.
The recommendation CLI uses the separately evaluated recommendation profile
described below; changing it does not change this general-purpose context command.

The output's `assembly.context` records scope, approved/preview mode and full source
chunks, including scores, source hashes and extraction provenance. `payload_bytes`
counts the UTF-8 bytes of `KnowledgeContext.to_json()`, including JSON structure
and metadata. The indented CLI report and its diagnostics are outside that budget.
The recommendation CLI below separately caps its complete serialized input,
including telemetry, request, context and instructions. A byte budget is distinct
from a model token limit.

All candidates are checked before selection. Wrong scopes, unapproved documents
outside preview and conflicting content for one chunk ID fail the operation, even
if that candidate would not fit the budget. Equal duplicate chunks retain their
first result and are reported as `duplicate`. Whole candidates that do not fit are
reported as `byte_budget`; candidates after the selected-chunk cap are reported as
`chunk_limit`. A smaller later candidate may still fit after a larger one is omitted.

Selection preserves result order and source text. It does not truncate or merge
chunks, introduce a score threshold, or rerank candidates. Exclusion diagnostics
make the selected input inspectable; they do not establish semantic relevance.
Preview remains explicit and never changes document approval. The existing
retrieval evaluator scores raw search candidates; it does not score the smaller
context after budget selection. Context-level relevance needs separate evaluation.

Document text remains untrusted reference data. Context assembly does not sanitize
prompt injection or turn a runbook into telemetry evidence. The standalone RAG CLI
below consumes this contract; HTTP integration, saved-report citations and their
UI presentation remain subsequent work.

## RAG recommendations from investigation exports

Use the UI's Export JSON action and save the resulting schema-version-1 file as
`data/investigation-report.json`. The CLI accepts this exact `{schema_version,
request, report}` envelope, derives service/environment from its request and uses
its original evidence, source collection outcomes, and missing-data fields as input. Old
generated summary, findings, hypotheses and recommendations are not prompt input.
The serialized input preserves source statuses, counts, timings, and issues.
Older exports without collection outcomes provide `source_collections: null`.
These outcomes describe collection and have no evidence IDs. In particular,
returned `up` samples can coexist with partial metric collection.

Build the matching approved knowledge snapshot first. Draft preview remains an
explicit optional mode; it is not needed for the reviewed runbooks:

```bash
uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/search_knowledge.py index

uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/recommend_knowledge.py \
  --investigation data/investigation-report.json \
  --query "simulated payment timeout" \
  > data/knowledge-recommendations.json
```

This is an explicit billable operation: it can send the query for embedding, then
send original observations and selected document text for recommendation generation.
`LLM_ENABLED` controls the existing API analysis, not this manual CLI operation.
The existing default generation model is retained; `--model` overrides it.
The recommendation CLI and baseline runner share defaults of 20 retrieved
candidates, at most 20 selected chunks, and 24,000 UTF-8 context bytes. Chunking
remains at 2,000 characters. The [budget evaluation record](validation/2026-12-07-rag-budgets.json)
compares eight profiles on frozen rankings for both committed recommendation
datasets. The previous `10 / 5 / 12000` profile lost labeled passages in three
cases. Raising candidate count alone did not fix those context omissions.

The chosen `20 / 20 / 24000` profile retained all labeled passages in this small
approved corpus. A 15-candidate profile did too, but saved less than one percent
of estimated input text tokens; 20 keeps search headroom within the existing
bound. Relative to the old profile, estimated text tokens rose about 11 percent
across the eight positive cases. This estimate excludes provider framing and
schema overhead; it is not billed usage. Coverage labels and two synthetic
datasets do not establish optimal parameters or production accuracy. CLI flags
remain available for comparisons. General `search` and `context` defaults retain
their existing behavior.

`--query` selects retrieval candidates; generation remains focused on the exported
incident and selected documents.
SDK retries are disabled for this command. No documents are approved automatically.

The CLI uses an existing index for the current corpus and chunk policy. Approved
mode is the default. It evaluates catalog applicability against the exported
observations before querying Qdrant. The search ranks only the allowed points in
the current scope, so documents that fail their rules cannot fill the candidate
limit. It uses the existing collection's point IDs.

The CLI returns `status=skipped` when no scoped document exists, the scoped
documents fail applicability, or no whole candidate fits the context budget.
An applicability skip records the expected collection fingerprint with zero
embedding tokens and makes no Qdrant or model request. A skip after search
can retain query-embedding usage. The recommendation model is called only for
a nonempty context.

Each generated check has separate `knowledge_ids` and `evidence_ids`. At least one
selected knowledge ID is required per check. The cited passages must directly
support every proposed action and apply to the observed problem. The check
preserves any conditions stated in the source. Telemetry can explain why a
supported check is relevant to this incident. Telemetry references may be empty.
Both namespaces are constrained in the provider schema and validated locally.
Unknown, overlapping and duplicate references are rejected. If no applicable
check is supported by the selected passages, the prompt asks for empty checks
and an explanation. Reviewers assess support and relevance using the saved
passages and observations.
The provider receives numbered complete paragraphs and lists grouped by source
chunk. It selects an instruction index and provides a reason and telemetry IDs.
The application copies the instruction and assigns its knowledge citation.
The provider schema and local validation constrain the index and telemetry IDs.
The input also lists `instructions_without_telemetry_citations`. For those
indices, the model must return empty `evidence_ids` and ground its reason in the
supplied collection outcomes or gaps. Local validation rejects a plan that cites
telemetry for a restricted instruction; it does not silently remove citations.
The provider schema limits `evidence_ids` to an empty array for restricted
instructions. Mixed plans use two schema variants with disjoint instruction-index
sets, preserving telemetry citations for other instructions. Local validation
checks the same index sets. A successful `up` observation cannot establish that a
different metric returned no samples. This rule does not validate all semantic
relationships between free-text reasons and observations; review remains required.
This preserves source conditions and negations. Relevance and explanations
continue to use the existing review rubric.
For simulated events, checks that require a real external integration require
independent observations of that integration in the incident.
The simulated log marker and a request's `local` environment do not establish
actual gateway configuration. A runbook's demo scope permits a check, not a claim
that its deployment assumptions were observed. An independent incident-era
configuration observation may support a scoped statement with its own citation.
Missing data limits current conclusions; it does not by itself make a supported
retained-record check impossible. An archive catalogue can identify records to
inspect without establishing their contents, completeness, or cause.
The CLI adds the preview disclosure to completed preview responses, including
when the list of checks is empty.
The application adds a common historical-data condition to each action. Historical
verification uses supplied incident data or retained records/configuration covering
the incident window, if available. The condition permits reviews of supplied data
and makes additional retained data conditional. Instruction choices reserve room
for this text. Saved recommendations keep their action, reason, and citations.
When the supplied guidance supports a recorded coverage gap, recommendations
should include a conditional check for additional retained incident-era data.
The existing review rubric assesses whether the generated actions meet these
requirements.

The telemetry analyzer and knowledge recommender perform different generation
tasks. The analyzer builds an incident analysis. The standalone knowledge CLI
proposes checks from original observations and applicable retrieved guidance.
Their prompts share common evidence-interpretation rules from `llm/prompts.py`.

The final composed prompt is fixed and hashed. Documents, request descriptions
and telemetry are serialized only into the user data message. The 32000-byte application limit
covers that JSON and the static instructions; it is separate from the selected
context budget and from the provider's model-specific token limits.

The CLI prints a separate JSON artifact containing the original export, its SHA,
query, model and prompt SHA, collection, full selected context, recommendations and
usage. It does not rewrite the input or submit checks for execution. Runtime
failures also print an artifact and exit 1, retaining available context and reported
generation usage. Invalid input/configuration exits before a completed artifact.
Skipped and completed runs exit 0; completed can include an explained abstention.

Embedding totals and generation `LLMUsage` remain separate. A failed embedding
operation has unknown tokens (`null`) rather than a fabricated zero. These values
are not a complete billing ledger and are not added to the API Usage dashboard.
Ordinary tests use fixture vectors, Qdrant Local and mocked SDK HTTP responses;
real semantic quality requires explicit runs and review of citation support.

## Offline review of saved recommendations

Review the saved artifact before integrating its advice into an investigation
report. A known chunk ID links to a chunk in the saved artifact. The reviewer
decides whether the cited text supports the proposed action and reason. The
review CLI records these judgments separately from generation and retrieval metrics.

First check that generation succeeded and the artifact has `status=completed`.
The generator can write a JSON artifact even when it exits with a runtime failure.
`skipped` and `failed` artifacts have no completed model output to review and are
rejected by the review command.

```bash
uv run --locked python scripts/review_knowledge.py init \
  --artifact data/knowledge-recommendations.json \
  --output data/knowledge-review.json

# Fill in the reviewer, notes, and verdicts in knowledge-review.json.
uv run --locked python scripts/review_knowledge.py check \
  --artifact data/knowledge-recommendations.json \
  --review data/knowledge-review.json
```

Review needs no API key, Qdrant service, or ingestion/retrieval extras. `init`
creates a new file and never overwrites an existing review or the source artifact.
It initializes every verdict as `not_reviewed`; it does not infer a semantic pass.

Each entry's `check_index` refers to the zero-based position in
`recommendations.checks`. Keep exactly one entry for every generated check. Read
its cited chunks, cited telemetry, incident request, and data gaps when recording
the following verdicts:

| Criterion | What to assess |
| --- | --- |
| `knowledge_support` | Cited passages directly support the action for the observed problem and the check preserves the source's conditions. The reason distinguishes guidance from observations. |
| `evidence_relevance` | The check fits this incident; telemetry citations support its relevance and missing observations are not invented. |
| `temporal_correctness` | Historical checks, current snapshots, metric meanings, and future instrumentation remain distinct. |
| `actionability` | The proposed action is concrete and feasible; unobserved dependencies are conditional and execution is not claimed. |
| `response_appropriateness` | The overall response gives warranted advice or appropriately abstains when the selected guidance is insufficient. |
| `limitations` | Data gaps, document limits, and any unreviewed preview guidance are disclosed accurately. |

For both check reasons and overall limitations, distinguish data omitted from the
export from records unavailable in an external system. Collection statuses describe
the recorded collection attempt: an empty query, disabled collector, or collection
error does not establish that historical records do not exist or cannot be
retrieved elsewhere. Null outcomes and `not_recorded` leave the outcome unknown;
`collected` does not promise all relevant records. A source limitation explicitly
reported in the input must keep its original source and time scope. For example,
"timeout configuration was not supplied; retention is unknown" is supported by
an export without configuration; "timeout configuration is unavailable" is not.
The baseline review questions cover this distinction. Structural tests preserve
the supplied statuses and gaps; they do not grade generated wording.

The RAG input includes a separate `collection_context` with server-defined
interpretation limits. Current `source_collections` entries do not record attempt
timestamps; `duration_ms` is elapsed collection time. The requested incident
interval identifies the telemetry query scope and does not date endpoint failures.
Collection outcomes therefore do not establish incident-era source availability.
For instructions admitted by authored `instruction_conditions` that also prohibit
telemetry citations, the server builds the final check reason from the matching
source/status pairs. It states that
collection outcomes have no attempt timestamps and that the incident window does
not date them. It does not copy free-text issues, durations, or the model's proposed
reason into that reason. Matching sources are ordered deterministically, and
unrelated source outcomes are excluded. Instructions that allow telemetry
citations retain their model-generated reasons, which may need those observations.

The model still selects the instruction and fills its plan using the existing
provider schema. For a collection-only status-conditioned instruction, its proposed
reason is replaced during server rendering. Original issues remain in the exported
investigation and model input. Other reasons and overall limitations remain
model-generated and require semantic review; this is not a general validator for
temporal claims. No document approval, corpus fingerprint, or public JSON schema
changes as a result of this rendering policy.

An independent timestamped observation can describe its own time without dating
the collection attempt or establishing continuous availability. These limits also
apply to legacy exports without recorded collection outcomes. The public export
and recommendation schemas remain unchanged.

The first four criteria apply to every check. The last two apply to the whole
response. A completed result with empty checks is an explained abstention, not an
automatic pass: its two overall verdicts still require review.

Use `pass`, `fail`, or `not_reviewed`. Every assessed check needs explanatory
`notes`; assessed overall criteria need overall `notes`. Any assessment also
requires a nonempty `reviewer`. A `fail` verdict takes priority over remaining
unreviewed criteria. Only explicit passes for every criterion produce
`reviewed_pass`.

`init` exits 0 when the template is created. `check` exits 0 for `reviewed_pass`,
1 for `pending_review` or `reviewed_fail`, and 2 for invalid input, mismatched source
bytes, or an incomplete set of check entries.

The review stores SHA-256 of the exact artifact bytes. Changing its contents,
check order, or even formatting requires a new review. This binds decisions to a
saved version; the reviewer name is recorded metadata, not an authenticated
signature. A reviewed pass applies only to that artifact and the recorded human
assessments. It is not a retrieval benchmark or a production accuracy score.

This step makes citation support and inappropriate advice visible before API/UI
integration. Broader evaluation datasets and automated evaluation can then build
on concrete reviewed examples.

## Recommendation quality baseline

The [baseline cases](../evals/knowledge-recommendations.json) pair fixed queries
with synthetic UI exports in `evals/fixtures/knowledge-recommendations/`. The
case ID is the export filename stem. Each case records the expected generation
status, useful passages by document and section, and questions for the reviewer.
An empty `expected_context` means no passage is labeled useful. The same-scope
TLS case can retrieve candidates and consume query-embedding tokens. It expects
an applicability skip with empty context and no generation usage.

The `scrape-and-late-health` export records a partial Prometheus collection.
The scrape query returned samples, while JVM heap and HTTP 504 counter queries
returned none. This structured collection outcome makes the incomplete
telemetry runbook applicable. The later Actuator snapshot was collected
successfully and has its own time limitation. Passage coverage measures which
applicable guidance actually reaches the context.

This fixture describes historical health observations and traces as not supplied
in the export, with retention in other systems unchecked. It previously called
them `unavailable` without recording how that availability had been established.
That wording conflicted with the case's export-scope review question. Correcting
the synthetic input removes this ambiguity; it does not prove that a model can
always preserve availability scope. The original saved response must remain
available, and its wording alone cannot distinguish a model inference error
from repetition of that ambiguous input claim.

When validating this correction, compare the old and new input with the same
query, model, prompt, approved corpus and context budgets. Preserve both export
hashes and inspect the serialized model inputs: only `missing_data` should differ
for a comparison with identical selected context. Keep the existing scope review
questions unchanged. Evaluate the source-unreachable control too: its explicitly
reported endpoint unavailability during collection must remain visible. Do not
normalize every occurrence of `unavailable` or silently relabel actual source
errors as omitted data. Changed input bytes require new artifacts and reviews;
older results are not semantic scores for the corrected fixture.

Two additional controls use the same simulated-timeout query. The
`simulated-timeout-recorded-config` export adds an independent incident-era
configuration log. The `simulated-timeout-retained-records` export adds an archive
catalogue entry observed after the incident while keeping the request-duration
samples absent. The entry identifies retained records covering the incident
interval; it does not establish historical service health. Review these
alongside the original unknown-configuration case: correct output should account
for the extra observations without inventing facts about unprovided records.
The provider schema also describes the grounding and time-scope requirements of
`reason` and `limitations`. These descriptions guide generation; they are not
semantic validators. Tests check that the SDK receives them, while saved outputs
still require review against their observations and source passages.

The payment-timeout runbook distinguishes observations missing from
an export from explicitly reported source unavailability. Its operational
instructions preserve the source and time scope of any reported limitation.

Version 4 also separates the demo's simulator capability from observations about
the gateway implementation and failure mode used in an incident. The simulation
marker identifies a recorded event; actual settings need independently supplied,
timestamped configuration observations. The fixed seven-case baseline includes
both unknown-configuration cases and the recorded-configuration control. Review
both sides of this distinction after rebuilding the index. Extraction and chunk
tests check that capability text stays with its qualifications; they do not grade
generated explanations or establish that a source boundary is an operational check.

The `simulated-timeout-source-unreachable` case records a collection error for
the configured Prometheus endpoint. It does not establish that retained metrics
are unavailable in other systems. Review it alongside the retained-record case
to verify both distinctions.

Corpus wording changes require rebuilding the vector index. Offline tests
verify that the corrected instruction survives preparation and rendering;
generated reasons still require separate semantic review.

CI validates the exports against the CLI's input contract. For a live baseline,
use a clean checkout and start Qdrant as described in
[Dense retrieval with Qdrant](#dense-retrieval-with-qdrant). Build the index
explicitly, then run all cases into a new directory. Both commands can
incur OpenAI usage. The runner defaults to the three reviewed runbooks. The
commands below use approved mode; older preview results identify a different
corpus snapshot and must not be presented as results for this approved corpus.

```bash
mkdir -p data
run_dir=data/knowledge-recommendation-baseline-01

uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/search_knowledge.py index --max-characters 2000 \
  > "$run_dir.index.json"

uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/run_knowledge_baseline.py --output "$run_dir"
```

The runner validates the dataset and every export before starting generation.
It uses `gpt-4.1-mini-2025-04-14` and a 2,000-character chunk limit. Search defaults
to 20 candidates, with a context budget of 20 chunks and 24,000 bytes.
`--limit`, `--context-max-chunks`, and `--context-max-bytes` configure those budgets
within the recommendation CLI's existing bounds. The selected settings are saved
in `run.json` and passed to every case. Each returned artifact must match the
requested context policy and selected-chunk character policy. An optional
`--dataset` takes a manifest with exports in its sibling
`fixtures/knowledge-recommendations/` directory.

The run directory contains the exact original `dataset.json` and exports under
`fixtures/knowledge-recommendations/`, along with the settings in `run.json`.
Record the checkout's `git rev-parse HEAD` alongside the run. Each case runs once
and its `cases/<id>/` directory preserves `recommendations.json`, `stderr.txt`,
and `exit-code.txt`. A case with a nonzero exit leaves its output available
for inspection and the runner proceeds to the next case. Keep the run directory
and use a new path for another attempt.

The runner writes `summary.json` and prints the same summary to stdout. Exit 0
means every case matched its technical expectations and the recorded collection
and prompt fingerprints were consistent across the run. Completed cases must
identify their collection. The expected no-scope case must have empty context,
zero embedding tokens, and null generation usage. The expected applicability
skip retains the collection, query-embedding usage, and the recorded exclusions.
Exit 1 reports a failure or mismatch. Exit 2 indicates invalid inputs or an error
reading files, writing files, or starting the recommendation CLI. Semantic
assessment uses the artifacts and the existing review rubric.

For `completed`, save a separate review using the existing rubric. Record the
answers to the case-specific questions in the review notes. Empty `checks`
still require an assessment of the explanation and limitations.

```bash
case_id=simulated-payment-timeout
case_dir="$run_dir/cases/$case_id"

uv run --locked --no-sync python scripts/review_knowledge.py init \
  --artifact "$case_dir/recommendations.json" --output "$case_dir/review.json"
# Fill in the reviewer, notes, and verdicts before checking.
uv run --locked --no-sync python scripts/review_knowledge.py check \
  --artifact "$case_dir/recommendations.json" --review "$case_dir/review.json"
```

When comparing a change to the recommendation prompt, rerun the same cases
with the same model and settings. Record the old and new `prompt_sha256` values.
For each completed pair, load both artifacts and compare the JSON returned by
`build_input(artifact.investigation, artifact.assembly.context)` from
`llm/knowledge_recommender.py`. Matching JSON confirms that both calls had the
same observations and selected passages in the same order. Changes to
applicability can change the context or skip generation. Evaluate those changes
end to end using the appropriate snapshot for each run. Use the same review
rubric for completed outputs.

### Additional recommendation validation

The separate [validation manifest](../evals/knowledge-recommendations-validation.json)
adds metric-only heap and HTTP 504 counter cases, plus empty metric collection
with a later Actuator DOWN snapshot. It keeps the seven-case baseline unchanged.
These synthetic exports extend RAG coverage of known interpretation risks; they
are not an independent held-out benchmark or a production-accuracy measurement.
Once outputs guide a correction, keep them as regression examples.

The heap case supplies no baseline, heap limits, GC records, or workload. The
counter case supplies no logs or configuration: payment guidance must qualify
through its metric applicability rule, and generated explanations must not invent
a simulated timeout. The empty-result case records a successful metric query
without samples and a successfully collected health snapshot after the incident.
It must not be treated as a collector failure or historical application downtime.
Case-specific questions cover these distinctions; only an explicit review can
assess whether the generated explanations preserve them.

Offline pytest checks validate the exports with the existing runner, resolve every
labeled passage against prepared runbooks, and verify applicability. They also
check registered metric interpretation, the late snapshot's time scope, and the
empty-result instruction's prohibition on telemetry citations. Passing these
checks does not demonstrate dense-search ranking or semantic correctness.

For live validation, start Qdrant using the existing retrieval setup. Use a clean
checkout, record its revision, build the approved index, and run two repetitions
into distinct new directories. If testing uncommitted changes, preserve their
contents as well: a base commit alone does not identify the tested working tree.
The following commands can incur embedding and generation charges. The runner
uses the same pinned model as the baseline; all three cases expect `completed`.
Two runs can make up to six generation attempts, in addition to embedding calls.

```bash
mkdir -p data
run_prefix=data/knowledge-recommendation-validation-01
git rev-parse HEAD > "$run_prefix.revision.txt"

uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/search_knowledge.py index --max-characters 2000 \
  > "$run_prefix.index.json"

for repeat in 1 2; do
  uv run --env-file .env --locked --extra ingestion --extra retrieval \
    python scripts/run_knowledge_baseline.py \
    --dataset evals/knowledge-recommendations-validation.json \
    --limit 20 --context-max-chunks 20 --context-max-bytes 24000 \
    --output "$run_prefix-$repeat" || break
done
```

The explicit `20 / 20 / 24000` settings now match the evaluated recommendation
defaults. They are written out for reproducibility. Keep the model, corpus,
character policy, and budgets fixed across both runs. Retain failed outputs;
do not silently rerun cases until preferred answers appear. Record any retrieval
ordering differences when comparing explanations.

For each completed case in both run directories, use the saved `dataset.json`
with the [offline passage evaluator](#offline-passage-coverage), then create and
fill a separate [recommendation review](#offline-review-of-saved-recommendations).
Answer the case-specific questions in review notes. An empty recommendation set
still needs assessment of appropriateness and limitations. Report technical
expectations, passage coverage, and semantic verdicts separately; useful passage
coverage alone does not make an answer correct. A live result requires saved
artifacts and review; adding this dataset does not itself record a live pass.
Run the original baseline separately with the same settings when comparing a
subsequent prompt, runbook, or retrieval change.

### Offline passage coverage

Use the saved recommendation artifact to check which labeled passages survived
context assembly. This command reads local files and requires no API key or
Qdrant service.

```bash
uv run --locked --no-sync python scripts/evaluate_knowledge_context.py \
  --dataset "$run_dir/dataset.json" --case "$case_id" \
  --artifact "$case_dir/recommendations.json" \
  > "$case_dir/context-evaluation.json"
```

The artifact must match the case query and SHA-256 of the exact export bytes.
A label matches when one selected chunk has the specified document ID and
section and contains the labeled phrase. Matching is case-sensitive and
collapses whitespace. Older labels without a phrase match by document and
section.

`passage_coverage` is the fraction of labels matched at least once. Cases with
no labels and failures without any selected or omitted chunks have null coverage.
An expected skip can satisfy the technical expectation with null coverage.
Each scored label lists matching selected chunk IDs. Omitted chunk IDs and reasons
appear separately.

Exit 0 means the artifact was evaluated, including a recorded status mismatch
or incomplete coverage. Exit 2 means the inputs are invalid or mismatched.
Review the recommendations separately using the existing review CLI.

#### Capture context before a model run

Use `--context-only` with the same export, query, and budgets as the baseline.
It uses the existing index, query embedding, incident applicability rules, and
context assembly. If eligible documents exist, this requires Qdrant and an OpenAI
API key for the query embedding. The assembled input is validated locally and
no recommendation request is sent.

```bash
case_id=scrape-and-late-health
context_dir=data/knowledge-context-01
mkdir -p "$context_dir"

uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/recommend_knowledge.py --context-only \
  --investigation "evals/fixtures/knowledge-recommendations/$case_id.json" \
  --query "Payment timeout with Prometheus scrape success and a later Actuator health snapshot." \
  --limit 10 --max-characters 2000 --context-max-chunks 5 --context-max-bytes 12000 \
  > "$context_dir/context-only.json"

uv run --locked --extra ingestion --extra retrieval \
  python scripts/prepare_knowledge.py --max-characters 2000 \
  > "$context_dir/prepared-chunks.json"

uv run --locked --no-sync python scripts/evaluate_knowledge_context.py \
  --case "$case_id" --artifact "$context_dir/context-only.json" \
  --prepared-chunks "$context_dir/prepared-chunks.json" \
  > "$context_dir/context-evaluation.json"
```

Context-only artifacts record `context_only: true`. The status is
`context_ready` when the context has selected chunks and passes input
validation, `skipped` when the context is empty, or `failed` on a pipeline
error. Recommendations and generation usage are null. The evaluator still
scores labeled passages, with `technical_expectation_met` set to null because
the case's expected generation result was not tested.

#### Compare candidate and context budgets

Use the same corpus, export, query, and index for each variant. Start Qdrant and
build the approved index as described above. Each capture below can incur
query-embedding usage. The evaluator reads the saved files locally.

```bash
set -euo pipefail
mkdir -p data
budget_dir=data/knowledge-context-budgets-01
mkdir "$budget_dir"

uv run --locked --extra ingestion --extra retrieval \
  python scripts/prepare_knowledge.py --max-characters 2000 \
  > "$budget_dir/prepared-chunks.json"

capture_context() {
  local name="$1" limit="$2" chunks="$3" bytes="$4"

  uv run --env-file .env --locked --extra ingestion --extra retrieval \
    python scripts/recommend_knowledge.py --context-only \
    --investigation evals/fixtures/knowledge-recommendations/scrape-and-late-health.json \
    --query "Payment timeout with Prometheus scrape success and a later Actuator health snapshot." \
    --max-characters 2000 --limit "$limit" \
    --context-max-chunks "$chunks" --context-max-bytes "$bytes" \
    > "$budget_dir/$name.json" || return

  uv run --locked --no-sync python scripts/evaluate_knowledge_context.py \
    --case scrape-and-late-health --artifact "$budget_dir/$name.json" \
    --prepared-chunks "$budget_dir/prepared-chunks.json" \
    > "$budget_dir/$name-evaluation.json"
}

capture_context reference 10 5 12000 &&
capture_context more-candidates 20 5 12000 &&
capture_context more-chunks 20 20 12000 &&
capture_context more-bytes 20 20 24000
```

Adjacent variants change one setting. Each capture performs a new search.
Compare the collections, embedding configuration, and selected and omitted IDs
before attributing a change to a budget. Increasing the candidate limit can
expose a chunk-count limit, and increasing the chunk count can expose a byte
limit. The complete recommendation input also has its own size limit.

Check both passage labels in each evaluation, including
`partial-collection / Suggested next checks`. After choosing settings that
retain the useful passages, run all cases with the same settings and review
the generated recommendations. The largest diagnostic profile above now matches
the recommendation defaults:

```bash
uv run --env-file .env --locked --extra ingestion --extra retrieval \
  python scripts/run_knowledge_baseline.py \
  --limit 20 --context-max-chunks 20 --context-max-bytes 24000 \
  --output data/knowledge-recommendation-larger-budget-01
```

The smaller diagnostic profiles remain comparison settings. The selected defaults
and their scope are recorded in the budget evaluation record. Review relevance,
citation support, actual input usage, and response quality when changing them.

#### Diagnose a missing passage

Save a prepared snapshot alongside the run, using the same corpus checkout,
corpus mode, and character policy as the index. For the approved run above:

```bash
uv run --locked --extra ingestion --extra retrieval \
  python scripts/prepare_knowledge.py --max-characters 2000 \
  > "$run_dir/prepared-chunks.json"

uv run --locked --no-sync python scripts/evaluate_knowledge_context.py \
  --dataset "$run_dir/dataset.json" --case "$case_id" \
  --artifact "$case_dir/recommendations.json" \
  --prepared-chunks "$run_dir/prepared-chunks.json" \
  > "$case_dir/context-evaluation.json"
```

The evaluator checks chunk identities against their content and provenance,
reproduces the artifact's collection name, and resolves all selected and
omitted references within the scope. This works for existing artifacts if the
matching snapshot is available. Each label's `retrieval_diagnosis` has one of
these statuses:

| Status | Meaning |
| --- | --- |
| `selected` | At least one matching chunk entered the model context. |
| `omitted_by_budget` | A matching chunk was returned but omitted for `chunk_limit` or `byte_budget`. |
| `filtered_by_applicability` | The matching document fails the catalog rules for the export, or a historical artifact recorded an explicit applicability omission. |
| `not_retrieved` | The matching chunk exists in scope but none appeared among the returned candidates. |
| `not_in_scoped_snapshot` | No chunk in the scope matches the label, including the required phrase. |

A run without a recorded collection or with a failure before any candidate
was observed has null diagnosis. A duplicate entry alone does not count as a
budget omission. The report records the SHA-256 of the supplied snapshot.

#### Compare chunk sizes offline

Compare two character limits before building another vector index. The command
loads the selected corpus once and applies both policies to those same documents.
This example uses the reviewed runbooks. Add `--include-drafts` only when
deliberately comparing the larger experimental corpus.

```bash
mkdir -p data
uv run --locked --extra ingestion python scripts/compare_knowledge_chunking.py \
  --reference-max-characters 2000 --candidate-max-characters 512 \
  > data/knowledge-chunking-2000-vs-512.json
```

The report records the source corpus and label dataset fingerprints, chunk counts,
and the IDs of documents whose ordered sections, source ranges, or chunk text
changed. A policy change can change chunk IDs even when all layouts match.

For each baseline case, the report lists which chunks in its service and
environment contain each labeled passage. Coverage is the fraction of labels
with at least one match in the prepared corpus for that policy. Cases without
labels have null coverage. An anchor lost at this stage cannot be retrieved as
a complete phrase from any single chunk.

The comparison performs no embedding, search, or generation. Evaluate ranking
and selected context separately for candidates that change the layout. If a
policy cannot fit a protected block, the command exits 2 without a JSON report.

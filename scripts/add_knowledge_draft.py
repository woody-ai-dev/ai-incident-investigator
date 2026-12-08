import argparse
from pathlib import Path

from pydantic import ValidationError

from ai_incident_investigator.knowledge.corpus import add_knowledge_draft
from ai_incident_investigator.knowledge.documents import ExtractionError
from ai_incident_investigator.knowledge.loader import CorpusError

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Add a local Markdown, HTML, or text-native PDF draft and print its preview."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("--root", type=Path, default=PROJECT_ROOT, help="Local corpus checkout.")
    parser.add_argument(
        "--id", required=True, help="Unique document ID across the active catalogs."
    )
    parser.add_argument("--title", required=True)
    parser.add_argument(
        "--type", dest="document_type", required=True, help="Knowledge document type."
    )
    parser.add_argument("--service", required=True)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--owner", required=True)
    args = parser.parse_args()

    try:
        preview = add_knowledge_draft(
            args.root,
            args.source,
            document_id=args.id,
            title=args.title,
            document_type=args.document_type,
            service=args.service,
            environment=args.environment,
            owner=args.owner,
        )
    except ValidationError as exc:
        error = exc.errors()[0]
        parser.exit(
            status=1, message=f"Invalid draft metadata ({error['loc'][0]}): {error['msg']}\n"
        )
    except CorpusError as exc:
        detail = f" ({exc.__cause__})" if isinstance(exc.__cause__, ExtractionError) else ""
        parser.exit(status=1, message=f"Knowledge draft intake failed: {exc}{detail}\n")

    print(preview.model_dump_json(indent=2))


if __name__ == "__main__":
    main()

import argparse
from pathlib import Path

from pydantic import ValidationError

from ai_incident_investigator.knowledge.corpus import approve_knowledge_draft
from ai_incident_investigator.knowledge.loader import CorpusError

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Record explicit approval of a previewed draft in the local knowledge catalog."
    )
    parser.add_argument("document_id", metavar="ID", help="Draft ID in knowledge/catalog.json.")
    parser.add_argument("--root", type=Path, default=PROJECT_ROOT, help="Local corpus checkout.")
    parser.add_argument(
        "--review-fingerprint", required=True, help="Fingerprint from the single-draft preview."
    )
    parser.add_argument("--reviewed-by", required=True, help="Name of the reviewer.")
    args = parser.parse_args()

    try:
        approval = approve_knowledge_draft(
            args.root,
            args.document_id,
            expected_fingerprint=args.review_fingerprint,
            reviewed_by=args.reviewed_by,
        )
    except ValidationError as exc:
        parser.exit(status=1, message=f"Invalid approval: {exc.errors()[0]['msg']}\n")
    except CorpusError as exc:
        parser.exit(status=1, message=f"Knowledge draft approval failed: {exc}\n")

    print(approval.model_dump_json(indent=2))


if __name__ == "__main__":
    main()

import { useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import {
  documentTypes,
  setDocumentFolder,
  uploadDocumentVersion,
  uploadDraft,
  type DraftVersion,
  type Folder,
  type LibraryDocument,
} from "../../api/knowledge";
import controls from "../../components/FormControls.module.css";
import workspace from "../../components/Workspace.module.css";
import { suggestDraftId } from "./draftId";
import styles from "./KnowledgeLibrary.module.css";

type Props = { onDismiss: () => void } & (
  | {
      kind: "draft";
      folder: Folder | undefined;
      existingIds: readonly string[];
      onUploaded: (document: LibraryDocument, placementIssue: string) => void;
    }
  | {
      kind: "version";
      document: LibraryDocument;
      onUploaded: (version: DraftVersion) => void;
    }
);

const fields = [
  { name: "service", label: "Service", maxLength: 64, defaultValue: "order-service" },
  { name: "environment", label: "Environment", maxLength: 64, defaultValue: "local" },
  { name: "owner", label: "Owner", maxLength: 200, defaultValue: "" },
];

const maxFileSize = 10 * 1024 * 1024;
const identifierPattern = "[a-z][a-z0-9\\-]{0,63}";

export default function UploadDraftDialog(props: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);
  const [file, setFile] = useState<File | null>(null);
  const [manualId, setManualId] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [fileError, setFileError] = useState("");
  const action = props.kind === "version" ? "Upload new version" : "Upload draft";

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function dismiss() {
    dialog.current?.close();
    props.onDismiss();
  }

  function chooseFile(files: FileList | null) {
    if (!files?.length) return;
    const selected = files.item(0);
    if (files.length !== 1 || !selected) {
      setFileError("Choose one file at a time.");
    } else if (!/\.(md|html|pdf)$/i.test(selected.name)) {
      setFileError("Choose a Markdown, HTML, or PDF file.");
    } else if (selected.size === 0 || selected.size > maxFileSize) {
      setFileError("Choose a non-empty file up to 10 MiB.");
    } else {
      setFile(selected);
      setError("");
      setFileError("");
      return;
    }
    setFile(null);
  }

  function enterDropZone(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    if (pending) return;
    dragDepth.current += 1;
    setDragging(true);
  }

  function leaveDropZone() {
    dragDepth.current = Math.max(0, dragDepth.current - 1);
    if (dragDepth.current === 0) setDragging(false);
  }

  function dropFile(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    if (!pending) chooseFile(event.dataTransfer.files);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || !file) return;
    const values = new FormData(event.currentTarget);

    setPending(true);
    setError("");
    try {
      if (props.kind === "version") {
        const version = await uploadDocumentVersion(file, props.document);
        dialog.current?.close();
        props.onUploaded(version);
        return;
      }

      let document = await uploadDraft(file, {
        id: String(values.get("id")).trim(),
        title: String(values.get("title")).trim(),
        document_type: String(values.get("document_type")),
        service: String(values.get("service")).trim(),
        environment: String(values.get("environment")).trim(),
        owner: String(values.get("owner")).trim(),
      });

      let placementIssue = "";
      if (props.folder) {
        try {
          document = await setDocumentFolder(document.id, props.folder.id);
        } catch {
          placementIssue =
            "Draft saved. Folder assignment could not be confirmed. Refresh the library before retrying the move.";
        }
      }
      dialog.current?.close();
      props.onUploaded(document, placementIssue);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not upload the draft.");
      setPending(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      className={`${workspace.panel} ${styles.uploadDialog}`}
      aria-labelledby="upload-draft-title"
      aria-describedby="upload-draft-description"
      onCancel={(event) => {
        // The native file picker also sends a bubbling cancel event.
        if (event.target !== event.currentTarget) return;
        event.preventDefault();
        if (!pending) dismiss();
      }}
    >
      <h2 className={styles.panelTitle} id="upload-draft-title">
        {action}
      </h2>
      <p className={styles.dialogDescription} id="upload-draft-description">
        {props.kind === "draft" ? (
          <>
            Destination: <strong>{props.folder?.name ?? "Unfiled"}</strong>.
          </>
        ) : (
          <>
            <strong>{props.document.title}</strong> · Version {props.document.version + 1} will
            become the current draft.{" "}
            {props.document.status === "approved" &&
              "The current version will leave the approved catalog. Approve the new version and rebuild the index to make it searchable."}
          </>
        )}{" "}
        Markdown, HTML, or PDF with text, up to 10 MiB.
      </p>
      <form onSubmit={(event) => void submit(event)}>
        <fieldset className={styles.uploadFields} disabled={pending}>
          <div
            className={`${styles.fullWidth} ${styles.dropZone}`}
            role="group"
            aria-labelledby="upload-source-label"
            data-dragging={dragging}
            onDragEnter={enterDropZone}
            onDragLeave={leaveDropZone}
            onDragOver={(event) => {
              event.preventDefault();
              event.dataTransfer.dropEffect = pending ? "none" : "copy";
            }}
            onDrop={dropFile}
          >
            <p className={styles.sourceLabel} id="upload-source-label">
              Source file
            </p>
            <p className={styles.fileSelection} aria-live="polite">
              {file ? file.name : "Drop a file here"}
            </p>
            <input
              ref={fileInput}
              type="file"
              aria-label="Source file"
              accept=".md,.html,.pdf"
              hidden
              onChange={(event) => {
                chooseFile(event.currentTarget.files);
                event.currentTarget.value = "";
              }}
            />
            <button
              type="button"
              className={styles.chooseFile}
              onClick={() => fileInput.current?.click()}
            >
              {file ? "Change file" : "Choose file"}
            </button>
            {fileError && (
              <p className={styles.fileError} role="alert">
                {fileError}
              </p>
            )}
          </div>
          {props.kind === "draft" && (
            <>
              <label>
                Title
                <input className={controls.text} name="title" maxLength={200} required />
              </label>
              <label>
                Document ID
                <input
                  className={controls.text}
                  name="id"
                  value={manualId ?? (file ? suggestDraftId(file.name, props.existingIds) : "")}
                  maxLength={64}
                  pattern={identifierPattern}
                  onChange={(event) => setManualId(event.currentTarget.value)}
                  required
                />
              </label>
              {fields.map((field) => (
                <label key={field.name}>
                  {field.label}
                  <input
                    className={controls.text}
                    name={field.name}
                    defaultValue={field.defaultValue}
                    maxLength={field.maxLength}
                    pattern={field.maxLength === 64 ? identifierPattern : undefined}
                    required
                  />
                </label>
              ))}
              <label>
                Document type
                <select className={controls.text} name="document_type">
                  {documentTypes.map((type) => (
                    <option key={type} value={type}>
                      {type}
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}
        </fieldset>
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
        <div className={styles.dialogActions}>
          <button
            type="button"
            className={`${workspace.textButton} ${styles.dialogCancel}`}
            disabled={pending}
            onClick={dismiss}
          >
            Cancel
          </button>
          <button type="submit" className={workspace.primaryButton} disabled={pending || !file}>
            {pending ? "Uploading…" : action}
          </button>
        </div>
      </form>
    </dialog>
  );
}

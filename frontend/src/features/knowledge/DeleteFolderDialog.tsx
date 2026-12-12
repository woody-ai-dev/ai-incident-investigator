import { useEffect, useRef, useState } from "react";
import { deleteFolder, type Folder } from "../../api/knowledge";
import workspace from "../../components/Workspace.module.css";
import styles from "./KnowledgeLibrary.module.css";

type Props = {
  folder: Folder;
  onDismiss: () => void;
  onDeleted: () => void;
};

export function DeleteFolderDialog({ folder, onDismiss, onDeleted }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    cancel.current?.focus();
    return () => element?.close();
  }, []);

  function dismiss() {
    dialog.current?.close();
    onDismiss();
  }

  async function confirm() {
    if (pending) return;
    setPending(true);
    setError("");
    try {
      await deleteFolder(folder.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not delete the folder.");
      setPending(false);
      return;
    }
    dialog.current?.close();
    onDeleted();
  }

  return (
    <dialog
      ref={dialog}
      className={`${workspace.panel} ${styles.deleteDialog}`}
      aria-labelledby="delete-folder-title"
      aria-describedby="delete-folder-description"
      onCancel={(event) => {
        event.preventDefault();
        if (!pending) dismiss();
      }}
    >
      <h2 className={styles.panelTitle} id="delete-folder-title">
        Delete folder?
      </h2>
      <p className={styles.dialogDescription} id="delete-folder-description">
        Delete <strong>{folder.name}</strong>? Its documents will move to Unfiled.
      </p>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      <div className={styles.dialogActions}>
        <button
          ref={cancel}
          type="button"
          className={`${workspace.textButton} ${styles.dialogCancel}`}
          disabled={pending}
          onClick={dismiss}
        >
          Cancel
        </button>
        <button
          type="button"
          className={`${workspace.primaryButton} ${styles.confirmDelete}`}
          disabled={pending}
          onClick={() => void confirm()}
        >
          {pending ? "Deleting…" : "Delete folder"}
        </button>
      </div>
    </dialog>
  );
}

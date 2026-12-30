import { useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";
import workspace from "../../components/Workspace.module.css";
import styles from "./History.module.css";

export function RegenerateChecksDialog({
  onDismiss,
  onConfirm,
}: {
  onDismiss: () => void;
  onConfirm: () => void;
}) {
  const id = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);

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

  return createPortal(
    <dialog
      ref={dialog}
      className={`${workspace.panel} ${styles.regenerateDialog}`}
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-description`}
      onCancel={(event) => {
        event.preventDefault();
        dismiss();
      }}
    >
      <h2 id={`${id}-title`}>Generate new suggested checks?</h2>
      <p id={`${id}-description`}>
        A successful generation replaces any saved suggested checks for this investigation. This
        makes a new OpenAI request and may incur a charge.
      </p>
      <div className={styles.regenerateActions}>
        <button ref={cancel} type="button" className={workspace.textButton} onClick={dismiss}>
          Cancel
        </button>
        <button
          type="button"
          className={workspace.primaryButton}
          onClick={() => {
            dialog.current?.close();
            onConfirm();
          }}
        >
          Generate new checks
        </button>
      </div>
    </dialog>,
    document.body,
  );
}

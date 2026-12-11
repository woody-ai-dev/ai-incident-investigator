import {
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from "react";
import styles from "./ResizableSidebar.module.css";

const storageKey = "incident-investigator.sidebar-width";
const defaultWidth = 220;
const minWidth = 200;
const maxWidth = 360;
const keyboardStep = 12;

function clampWidth(width: number) {
  return Math.min(maxWidth, Math.max(minWidth, Math.round(width)));
}

function loadWidth() {
  try {
    const saved = Number(window.localStorage.getItem(storageKey) ?? defaultWidth);
    if (Number.isFinite(saved)) return clampWidth(saved);
  } catch {
    // Keep resizing available when browser storage is blocked.
  }
  return defaultWidth;
}

export function ResizableSidebar({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string | undefined;
}) {
  const [width, setWidth] = useState(loadWidth);
  const [dragging, setDragging] = useState(false);
  const drag = useRef<{ pointerId: number; x: number; width: number } | null>(null);

  function commitWidth(nextWidth: number) {
    const next = clampWidth(nextWidth);
    setWidth(next);
    try {
      window.localStorage.setItem(storageKey, String(next));
    } catch {
      // The current width still applies until the page closes.
    }
  }

  function startDrag(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || drag.current) return;
    event.preventDefault();
    event.currentTarget.focus({ preventScroll: true });
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { pointerId: event.pointerId, x: event.clientX, width };
    setDragging(true);
  }

  function resize(event: PointerEvent<HTMLDivElement>) {
    const active = drag.current;
    if (active?.pointerId === event.pointerId) {
      setWidth(clampWidth(active.width + event.clientX - active.x));
    }
  }

  function finishDrag(event: PointerEvent<HTMLDivElement>) {
    const active = drag.current;
    if (active?.pointerId !== event.pointerId) return;
    drag.current = null;
    setDragging(false);
    if (event.type === "pointerup") {
      commitWidth(active.width + event.clientX - active.x);
    } else {
      setWidth(active.width);
    }
  }

  function resizeWithKeyboard(event: KeyboardEvent<HTMLDivElement>) {
    const widths = {
      ArrowLeft: width - keyboardStep,
      ArrowRight: width + keyboardStep,
      Home: minWidth,
      End: maxWidth,
    };
    if (drag.current || !Object.hasOwn(widths, event.key)) return;
    event.preventDefault();
    commitWidth(widths[event.key as keyof typeof widths]);
  }

  return (
    <aside
      id="workspace-sidebar"
      className={`${styles.sidebar} ${className}`}
      style={{ "--sidebar-width": `${width}px` } as CSSProperties}
    >
      {children}
      <div
        role="separator"
        tabIndex={0}
        aria-label="Resize navigation panel"
        aria-controls="workspace-sidebar"
        aria-orientation="vertical"
        aria-valuemin={minWidth}
        aria-valuemax={maxWidth}
        aria-valuenow={width}
        aria-valuetext={`${width} pixels`}
        className={styles.separator}
        data-dragging={dragging}
        onKeyDown={resizeWithKeyboard}
        onPointerDown={startDrag}
        onPointerMove={resize}
        onPointerUp={finishDrag}
        onPointerCancel={finishDrag}
        onLostPointerCapture={finishDrag}
        onDoubleClick={() => commitWidth(defaultWidth)}
      />
    </aside>
  );
}

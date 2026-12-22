import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

/** App-wide confirm dialog and toast notifications (replace window.confirm / alert). */

type Tone = "primary" | "danger" | "success" | "warning";

export interface ConfirmOptions {
  title: string;
  message?: ReactNode;
  /** Lines listed under the message, e.g. "Capital: ₹5,00,000 → ₹6,00,000". */
  details?: string[];
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: Tone;
}

type ToastTone = "success" | "error" | "info" | "warning";
interface Toast { id: number; tone: ToastTone; title: string; message?: string }

interface Ctx {
  confirm: (o: ConfirmOptions) => Promise<boolean>;
  toast: (tone: ToastTone, title: string, message?: string) => void;
}

const DialogCtx = createContext<Ctx | null>(null);

const ICON: Record<Tone | ToastTone, ReactNode> = {
  primary: <path d="M12 8v5M12 16.5v.5" />,
  info: <path d="M12 11v5M12 7.5v.5" />,
  danger: <><path d="M4 7h16" /><path d="M10 11v6M14 11v6" /><path d="M6 7l1 13h10l1-13" /><path d="M9 7V4h6v3" /></>,
  error: <path d="M9 9l6 6M15 9l-6 6" />,
  success: <path d="M7.5 12.5l3 3 6-6.5" />,
  warning: <path d="M12 8v5M12 16.5v.5" />,
};

function Icon({ tone }: { tone: Tone | ToastTone }) {
  return (
    <span className={`dlg-icon ${tone}`} aria-hidden="true">
      <svg viewBox="0 0 24 24">{ICON[tone]}</svg>
    </span>
  );
}

export function DialogProvider({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState<(ConfirmOptions & { resolve: (v: boolean) => void }) | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const okRef = useRef<HTMLButtonElement>(null);
  const seq = useRef(0);

  const confirm = useCallback((o: ConfirmOptions) => new Promise<boolean>((resolve) => setPending({ ...o, resolve })), []);
  const dismiss = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const toast = useCallback((tone: ToastTone, title: string, message?: string) => {
    const id = ++seq.current;
    setToasts((t) => [...t.slice(-3), { id, tone, title, message }]);
    window.setTimeout(() => dismiss(id), tone === "error" ? 7000 : 4000);
  }, [dismiss]);

  const close = useCallback((v: boolean) => {
    setPending((p) => { p?.resolve(v); return null; });
  }, []);

  useEffect(() => {
    if (!pending) return;
    okRef.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pending, close]);

  const tone = pending?.tone ?? "primary";
  return (
    <DialogCtx.Provider value={{ confirm, toast }}>
      {children}
      {pending && (
        <div className="dlg-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) close(false); }}>
          <div className="dlg" role="alertdialog" aria-modal="true" aria-labelledby="dlg-title">
            <div className="dlg-head">
              <Icon tone={tone} />
              <div>
                <h2 id="dlg-title">{pending.title}</h2>
                {pending.message && <div className="dlg-msg">{pending.message}</div>}
              </div>
            </div>
            {pending.details && pending.details.length > 0 && (
              <ul className="dlg-details">{pending.details.map((d) => <li key={d}>{d}</li>)}</ul>
            )}
            <div className="dlg-actions">
              <button type="button" className="secondary" onClick={() => close(false)}>{pending.cancelLabel ?? "Cancel"}</button>
              <button type="button" ref={okRef} className={`dlg-ok ${tone}`} onClick={() => close(true)}>{pending.confirmLabel ?? "Confirm"}</button>
            </div>
          </div>
        </div>
      )}
      <div className="toasts" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.tone}`} role={t.tone === "error" ? "alert" : "status"}>
            <Icon tone={t.tone} />
            <div className="toast-body"><b>{t.title}</b>{t.message && <span>{t.message}</span>}</div>
            <button type="button" className="toast-x" aria-label="Dismiss" onClick={() => dismiss(t.id)}>×</button>
          </div>
        ))}
      </div>
    </DialogCtx.Provider>
  );
}

function useDialogs(): Ctx {
  const c = useContext(DialogCtx);
  if (!c) throw new Error("DialogProvider missing");
  return c;
}
export const useConfirm = () => useDialogs().confirm;
export const useToast = () => useDialogs().toast;

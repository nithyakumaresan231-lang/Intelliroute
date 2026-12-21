import {
  AlertTriangle,
  CheckCircle2,
  HelpCircle,
  Loader2,
  Slash,
  XCircle,
} from "lucide-react";

interface StatusBadgeProps {
  status: string;
  label?: string;
}

const STATUS_STYLES: Record<
  string,
  { bg: string; text: string; border: string; defaultLabel: string; kind: "ok" | "warn" | "err" | "muted" | "loading" }
> = {
  ok: {
    bg: "bg-emerald-500/10",
    text: "text-emerald-300",
    border: "border-emerald-500/30",
    defaultLabel: "Healthy",
    kind: "ok",
  },
  healthy: {
    bg: "bg-emerald-500/10",
    text: "text-emerald-300",
    border: "border-emerald-500/30",
    defaultLabel: "Healthy",
    kind: "ok",
  },
  succeeded: {
    bg: "bg-emerald-500/10",
    text: "text-emerald-300",
    border: "border-emerald-500/30",
    defaultLabel: "Succeeded",
    kind: "ok",
  },
  enabled: {
    bg: "bg-emerald-500/10",
    text: "text-emerald-300",
    border: "border-emerald-500/30",
    defaultLabel: "Enabled",
    kind: "ok",
  },
  degraded: {
    bg: "bg-amber-500/10",
    text: "text-amber-300",
    border: "border-amber-500/30",
    defaultLabel: "Degraded",
    kind: "warn",
  },
  timed_out: {
    bg: "bg-amber-500/10",
    text: "text-amber-300",
    border: "border-amber-500/30",
    defaultLabel: "Timed Out",
    kind: "warn",
  },
  unknown: {
    bg: "bg-slate-500/15",
    text: "text-slate-300",
    border: "border-slate-500/30",
    defaultLabel: "Unknown",
    kind: "muted",
  },
  unconfigured: {
    bg: "bg-slate-500/15",
    text: "text-slate-300",
    border: "border-slate-500/30",
    defaultLabel: "Unconfigured",
    kind: "muted",
  },
  disabled: {
    bg: "bg-slate-500/15",
    text: "text-slate-400",
    border: "border-slate-600/40",
    defaultLabel: "Disabled",
    kind: "muted",
  },
  unhealthy: {
    bg: "bg-rose-500/10",
    text: "text-rose-300",
    border: "border-rose-500/30",
    defaultLabel: "Unhealthy",
    kind: "err",
  },
  unavailable: {
    bg: "bg-rose-500/10",
    text: "text-rose-300",
    border: "border-rose-500/30",
    defaultLabel: "Unavailable",
    kind: "err",
  },
  failed: {
    bg: "bg-rose-500/10",
    text: "text-rose-300",
    border: "border-rose-500/30",
    defaultLabel: "Failed",
    kind: "err",
  },
  open: {
    bg: "bg-rose-500/10",
    text: "text-rose-300",
    border: "border-rose-500/30",
    defaultLabel: "Circuit Open",
    kind: "err",
  },
  loading: {
    bg: "bg-indigo-500/10",
    text: "text-indigo-300",
    border: "border-indigo-500/30",
    defaultLabel: "Checking",
    kind: "loading",
  },
  completed: {
    bg: "bg-emerald-500/10",
    text: "text-emerald-300",
    border: "border-emerald-500/30",
    defaultLabel: "Completed",
    kind: "ok",
  },
  partial: {
    bg: "bg-amber-500/10",
    text: "text-amber-300",
    border: "border-amber-500/30",
    defaultLabel: "Partial",
    kind: "warn",
  },
  no_runs: {
    bg: "bg-slate-500/15",
    text: "text-slate-300",
    border: "border-slate-500/30",
    defaultLabel: "No Runs Recorded",
    kind: "muted",
  },
};

export function StatusBadge({ status, label }: StatusBadgeProps) {
  const key = status.toLowerCase();
  const style = STATUS_STYLES[key] ?? {
    bg: "bg-slate-500/15",
    text: "text-slate-300",
    border: "border-slate-500/30",
    defaultLabel: status,
    kind: "muted" as const,
  };

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${style.bg} ${style.text} ${style.border}`}
    >
      {style.kind === "ok" && <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />}
      {style.kind === "warn" && <AlertTriangle className="h-3.5 w-3.5 shrink-0" />}
      {style.kind === "err" && <XCircle className="h-3.5 w-3.5 shrink-0" />}
      {style.kind === "loading" && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />}
      {style.kind === "muted" &&
        (key === "disabled" ? (
          <Slash className="h-3.5 w-3.5 shrink-0" />
        ) : (
          <HelpCircle className="h-3.5 w-3.5 shrink-0" />
        ))}
      <span>{label ?? style.defaultLabel}</span>
    </span>
  );
}

import type { ReactNode } from "react";

interface StatCardProps {
  label: string;
  value: string | number;
  subtitle?: string;
  icon?: ReactNode;
  accent?: "default" | "indigo" | "emerald" | "amber" | "rose";
}

const ACCENT_MAP: Record<NonNullable<StatCardProps["accent"]>, string> = {
  default: "text-slate-100",
  indigo: "text-indigo-300",
  emerald: "text-emerald-300",
  amber: "text-amber-300",
  rose: "text-rose-300",
};

export function StatCard({
  label,
  value,
  subtitle,
  icon,
  accent = "default",
}: StatCardProps) {
  return (
    <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4 transition-colors hover:border-[#2d354a]">
      <div className="flex items-start justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
          {label}
        </span>
        {icon && <span className="text-slate-400">{icon}</span>}
      </div>
      <div className={`mt-2 text-2xl font-semibold tabular-nums ${ACCENT_MAP[accent]}`}>
        {value}
      </div>
      {subtitle && (
        <p className="mt-1 text-xs text-slate-400 truncate" title={subtitle}>
          {subtitle}
        </p>
      )}
    </div>
  );
}

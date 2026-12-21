import { Link } from "react-router-dom";
import { ArrowLeft } from "lucide-react";

export function NotFoundPage() {
  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center text-center">
      <p className="font-mono text-xs uppercase tracking-widest text-indigo-400">404</p>
      <h2 className="mt-2 text-xl font-semibold text-slate-100">Page not found</h2>
      <p className="mt-1 text-sm text-slate-400">
        The requested dashboard route does not exist.
      </p>
      <Link
        to="/"
        className="mt-5 inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        Back to Overview
      </Link>
    </div>
  );
}

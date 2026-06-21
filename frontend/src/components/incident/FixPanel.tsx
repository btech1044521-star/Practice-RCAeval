import { useState } from 'react';
import { motion } from 'framer-motion';
import { Wrench, Shield, Play } from 'lucide-react';
import { api, type FixSuggestion } from '../../lib/api';

export default function FixPanel({
  fixes,
  component,
}: {
  fixes: FixSuggestion[];
  component?: string;
}) {
  const [applying, setApplying] = useState<string | null>(null);
  const [result, setResult] = useState<Record<string, string>>({});

  if (!fixes?.length) {
    return (
      <p className="text-sm text-white/35 py-4">
        Fix suggestions appear after root cause is identified.
      </p>
    );
  }

  const apply = async (fix: FixSuggestion, dryRun: boolean) => {
    setApplying(fix.action);
    try {
      const r = await api<{ applied?: boolean; stdout?: string; message?: string; error?: string }>(
        '/api/harness/fix',
        {
          method: 'POST',
          body: JSON.stringify({ action: fix.action, dry_run: dryRun }),
        },
      );
      setResult((prev) => ({
        ...prev,
        [fix.action]: r.stdout || r.message || r.error || (r.applied ? 'Applied' : 'Dry run'),
      }));
    } catch (e) {
      setResult((prev) => ({ ...prev, [fix.action]: String(e) }));
    } finally {
      setApplying(null);
    }
  };

  return (
    <div className="space-y-2">
      {component && (
        <p className="text-xs text-white/40 mb-3">
          Remediation for <span className="text-accent-cyan font-medium">{component}</span>
        </p>
      )}
      {fixes.map((fix) => (
        <motion.div
          key={fix.action}
          layout
          className="rounded-xl border border-white/8 bg-white/[0.03] p-3"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <Wrench className="h-3.5 w-3.5 text-white/40 shrink-0" />
                <span className="text-sm font-medium text-white/90">{fix.label}</span>
                {fix.auto_safe && (
                  <span className="flex items-center gap-0.5 text-[10px] text-emerald-400/80 font-semibold">
                    <Shield className="h-3 w-3" /> safe
                  </span>
                )}
              </div>
              <code className="block mt-2 text-[10px] font-mono text-white/40 break-all">
                {fix.command}
              </code>
              {result[fix.action] && (
                <pre className="mt-2 text-[10px] font-mono text-emerald-400/70 whitespace-pre-wrap">
                  {result[fix.action]}
                </pre>
              )}
            </div>
            <div className="flex flex-col gap-1 shrink-0">
              <button
                type="button"
                className="btn-ghost text-[10px] py-1 px-2"
                disabled={applying === fix.action}
                onClick={() => apply(fix, true)}
              >
                Dry-run
              </button>
              {fix.auto_safe && (
                <button
                  type="button"
                  className="btn-primary text-[10px] py-1 px-2 flex items-center gap-1"
                  disabled={applying === fix.action}
                  onClick={() => apply(fix, false)}
                >
                  <Play className="h-3 w-3" />
                  Apply
                </button>
              )}
            </div>
          </div>
        </motion.div>
      ))}
    </div>
  );
}

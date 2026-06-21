import { useCallback, useState } from 'react';
import { motion } from 'framer-motion';
import { Terminal, Wrench, Zap, Play, Shield, Loader2 } from 'lucide-react';
import { api, type FixSuggestion } from '../../lib/api';

type ConsoleLine = {
  ts: number;
  kind: 'cmd' | 'out' | 'err' | 'heal';
  text: string;
  category?: string;
};

type Props = {
  fixes: FixSuggestion[];
  component?: string | null;
  faultId?: string | null;
  disabled?: boolean;
};

const QUICK_COMMANDS = [
  { label: 'Docker ps', command: 'docker ps --format "table {{.Names}}\t{{.Status}}"' },
  { label: 'Redis ping', command: 'docker exec rca_redis redis-cli ping' },
  { label: 'Postgres ready', command: 'docker exec rca_postgres pg_isready -U rca' },
  { label: 'Checkout health', command: 'curl -sf http://localhost:18080/health || echo FAIL' },
  { label: 'Unpause Redis', command: 'docker unpause rca_redis 2>/dev/null; docker restart rca_redis' },
];

export default function RepairConsole({ fixes, component, faultId, disabled }: Props) {
  const [command, setCommand] = useState('');
  const [lines, setLines] = useState<ConsoleLine[]>([]);
  const [busy, setBusy] = useState<string | null>(null);

  const append = useCallback((line: Omit<ConsoleLine, 'ts'>) => {
    setLines((prev) => [...prev.slice(-80), { ...line, ts: Date.now() }]);
  }, []);

  const runCommand = useCallback(
    async (cmd: string) => {
      if (!cmd.trim() || disabled) return;
      append({ kind: 'cmd', text: `$ ${cmd}` });
      setBusy('exec');
      try {
        const r = await api<{
          ok?: boolean;
          output?: string;
          error?: string;
          category?: string;
        }>('/api/harness/console/exec', {
          method: 'POST',
          body: JSON.stringify({ command: cmd }),
        });
        append({
          kind: r.ok ? 'out' : 'err',
          text: r.output || r.error || (r.ok ? 'OK' : 'Failed'),
          category: r.category,
        });
      } catch (e) {
        append({ kind: 'err', text: String(e), category: 'network' });
      } finally {
        setBusy(null);
        setCommand('');
      }
    },
    [append, disabled],
  );

  const applyFix = useCallback(
    async (fix: FixSuggestion, dryRun: boolean) => {
      append({ kind: 'cmd', text: `$ ${fix.command}${dryRun ? ' (dry-run)' : ''}` });
      setBusy(fix.action);
      try {
        const r = await api<{ applied?: boolean; stdout?: string; message?: string; error?: string }>(
          '/api/harness/fix',
          { method: 'POST', body: JSON.stringify({ action: fix.action, dry_run: dryRun }) },
        );
        append({
          kind: r.applied ? 'out' : 'out',
          text: r.stdout || r.message || r.error || (r.applied ? 'Applied' : 'Dry run OK'),
        });
      } catch (e) {
        append({ kind: 'err', text: String(e) });
      } finally {
        setBusy(null);
      }
    },
    [append],
  );

  const selfHeal = useCallback(async () => {
    append({ kind: 'heal', text: 'Self-heal: trying auto-safe fixes…' });
    setBusy('self-heal');
    try {
      const r = await api<{
        healed?: boolean;
        message?: string;
        attempts?: Array<{ label?: string; stdout?: string; verify?: { ok?: boolean; output?: string } }>;
      }>('/api/harness/self-heal', {
        method: 'POST',
        body: JSON.stringify({ component, fault_id: faultId, dry_run: false }),
      });
      append({ kind: r.healed ? 'out' : 'err', text: r.message || 'Self-heal finished' });
      (r.attempts || []).forEach((a) => {
        if (a.stdout) append({ kind: 'out', text: a.stdout.slice(0, 600) });
        if (a.verify?.output) append({ kind: 'out', text: `verify: ${a.verify.output.slice(0, 300)}` });
      });
    } catch (e) {
      append({ kind: 'err', text: String(e), category: 'network' });
    } finally {
      setBusy(null);
    }
  }, [append, component, faultId]);

  const lineColor = (l: ConsoleLine) => {
    if (l.kind === 'cmd') return 'text-cyan-300/90';
    if (l.kind === 'heal') return 'text-amber-300/90';
    if (l.category === 'syntax') return 'text-orange-400';
    if (l.category === 'network') return 'text-violet-400';
    if (l.category === 'docker') return 'text-sky-400';
    if (l.kind === 'err') return 'text-red-400';
    return 'text-emerald-400/85';
  };

  return (
    <div className="flex flex-col gap-3 h-full min-h-[200px]">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="btn-primary text-[10px] py-1.5 px-3 flex items-center gap-1"
          disabled={disabled || busy !== null}
          onClick={selfHeal}
        >
          {busy === 'self-heal' ? <Loader2 className="h-3 w-3 animate-spin" /> : <Zap className="h-3 w-3" />}
          Self-heal
        </button>
        {fixes.slice(0, 3).map((fx) => (
          <button
            key={fx.action}
            type="button"
            className="btn-ghost text-[10px] py-1 px-2 flex items-center gap-1"
            disabled={disabled || busy !== null}
            onClick={() => applyFix(fx, !fx.auto_safe)}
            title={fx.command}
          >
            <Wrench className="h-3 w-3" />
            {fx.label.slice(0, 28)}
            {fx.auto_safe && <Shield className="h-2.5 w-2.5 text-emerald-400" />}
          </button>
        ))}
      </div>

      <div className="flex flex-wrap gap-1">
        {QUICK_COMMANDS.map((q) => (
          <button
            key={q.label}
            type="button"
            className="rounded-md border border-white/8 bg-white/[0.03] px-2 py-0.5 text-[10px] text-white/45 hover:text-white/70"
            disabled={disabled || busy !== null}
            onClick={() => runCommand(q.command)}
          >
            {q.label}
          </button>
        ))}
      </div>

      <div className="flex gap-2">
        <div className="relative flex-1">
          <Terminal className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-white/25" />
          <input
            type="text"
            value={command}
            onChange={(e) => setCommand(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && runCommand(command)}
            placeholder="docker exec … | curl … | grep …"
            disabled={disabled || busy !== null}
            className="w-full rounded-lg border border-white/10 bg-black/40 pl-8 pr-3 py-2 text-[11px] font-mono text-white placeholder:text-white/25 focus:outline-none focus:border-cyan-500/40"
          />
        </div>
        <button
          type="button"
          className="btn-primary px-3 py-2 text-[10px] flex items-center gap-1 shrink-0"
          disabled={disabled || !command.trim() || busy !== null}
          onClick={() => runCommand(command)}
        >
          <Play className="h-3 w-3" />
          Run
        </button>
      </div>

      <div className="flex-1 min-h-[120px] max-h-[220px] overflow-y-auto rounded-xl border border-white/8 bg-black/35 p-2 font-mono text-[10px] leading-relaxed">
        {lines.length === 0 ? (
          <p className="text-white/30 font-sans text-xs">
            Operator console — run docker/curl/grep commands, apply fixes, or self-heal infra.
          </p>
        ) : (
          lines.map((l, i) => (
            <motion.div key={`${l.ts}-${i}`} initial={{ opacity: 0 }} animate={{ opacity: 1 }} className={lineColor(l)}>
              {l.text}
            </motion.div>
          ))
        )}
      </div>
    </div>
  );
}

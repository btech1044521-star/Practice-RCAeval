import { AlertCircle, Radio } from 'lucide-react';
import Logo from './Logo';
import { BRAND } from '../../lib/brand';

export type Page = 'incident';

export default function Sidebar({
  watcherOn,
  connected,
}: {
  watcherOn: boolean;
  connected: boolean;
}) {
  return (
    <aside className="w-56 shrink-0 flex flex-col border-r border-white/10 bg-surface-raised/80 backdrop-blur-xl">
      <div className="p-4 border-b border-white/5">
        <div className="flex items-center gap-2.5">
          <Logo size={32} />
          <div>
            <div className="text-sm font-bold leading-none">
              {BRAND.name}
              <span className="ml-1 text-white/30 font-medium">{BRAND.suffix}</span>
            </div>
            <div className="text-[10px] text-white/40 flex items-center gap-1 mt-1">
              <span className={`h-1.5 w-1.5 rounded-full ${connected ? 'bg-emerald-400' : 'bg-white/20'}`} />
              {connected ? 'Live telemetry' : 'Offline'}
            </div>
          </div>
        </div>
      </div>

      <nav className="flex-1 p-2">
        <div className="relative flex items-center gap-2.5 rounded-xl px-3 py-2.5 text-sm font-medium text-white bg-accent/15 border border-accent/25">
          <AlertCircle className="h-4 w-4" />
          <span>Incident workspace</span>
        </div>
        <p className="text-[10px] text-white/30 px-3 mt-3 leading-relaxed">
          Detect → hypothesize → probe → backtrack → resolve
        </p>
      </nav>

      <div className="p-3 border-t border-white/5 space-y-2">
        <div className="flex items-center gap-2 text-[11px] text-white/40 px-2">
          <Radio className={`h-3 w-3 ${watcherOn ? 'text-emerald-400' : 'text-white/30'}`} />
          Watcher {watcherOn ? 'active' : 'paused'}
        </div>
        <div className="text-[10px] text-white/25 px-2 leading-relaxed">{BRAND.engine}</div>
      </div>
    </aside>
  );
}

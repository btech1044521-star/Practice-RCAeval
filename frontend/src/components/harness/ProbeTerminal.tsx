import { useEffect, useRef } from 'react';
import { motion } from 'framer-motion';

export default function ProbeTerminal({ lines }: { lines: string[] }) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [lines]);

  return (
    <div
      ref={ref}
      className="font-mono text-[11px] leading-relaxed max-h-[200px] overflow-y-auto rounded-xl bg-black/50 border border-white/5 p-3"
    >
      {lines.length === 0 ? (
        <span className="text-white/30">Watcher listening. Select a node or inject a fault.</span>
      ) : (
        lines.map((line, i) => (
          <motion.div
            key={`${i}-${line.slice(0, 20)}`}
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            className={`mb-0.5 ${
              line.includes('fail') || line.includes('error')
                ? 'text-red-400'
                : line.includes('pass') || line.includes('PONG')
                  ? 'text-emerald-400'
                  : line.includes('watcher')
                    ? 'text-cyan-400/80'
                    : 'text-white/50'
            }`}
          >
            <span className="text-white/20 mr-2">
              {new Date().toLocaleTimeString('en', { hour12: false })}
            </span>
            {line}
          </motion.div>
        ))
      )}
    </div>
  );
}

import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

type TabItem = { value: string; label: ReactNode };

type Props = {
  value: string;
  onValueChange: (value: string) => void;
  items: TabItem[];
  className?: string;
};

export function Tabs({ value, onValueChange, items, className }: Props) {
  return (
    <div
      className={cn(
        'inline-flex items-center gap-0.5 rounded-lg border border-white/10 bg-black/30 p-0.5',
        className,
      )}
    >
      {items.map((item) => (
        <button
          key={item.value}
          type="button"
          onClick={() => onValueChange(item.value)}
          className={cn(
            'rounded-md px-2.5 py-1 text-[11px] font-semibold transition',
            value === item.value
              ? 'bg-white/10 text-white shadow-sm'
              : 'text-white/45 hover:text-white/70',
          )}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}

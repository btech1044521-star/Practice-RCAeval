import type { HTMLAttributes } from 'react';
import { cn } from '../../lib/cn';

type Variant =
  | 'default'
  | 'success'
  | 'danger'
  | 'warning'
  | 'info'
  | 'muted'
  | 'accent';

const VARIANTS: Record<Variant, string> = {
  default: 'border-white/15 bg-white/10 text-white/80',
  success: 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300',
  danger: 'border-red-500/30 bg-red-500/15 text-red-300',
  warning: 'border-amber-500/30 bg-amber-500/15 text-amber-300',
  info: 'border-cyan-500/30 bg-cyan-500/15 text-cyan-300',
  muted: 'border-white/10 bg-white/5 text-white/45',
  accent: 'border-indigo-500/30 bg-indigo-500/15 text-indigo-300',
};

type Props = HTMLAttributes<HTMLSpanElement> & { variant?: Variant };

export function Badge({ className, variant = 'default', ...props }: Props) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-semibold tracking-wide',
        VARIANTS[variant],
        className,
      )}
      {...props}
    />
  );
}

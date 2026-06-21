import { forwardRef, type ButtonHTMLAttributes } from 'react';
import { cn } from '../../lib/cn';

type Variant = 'default' | 'outline' | 'ghost' | 'subtle' | 'danger';
type Size = 'sm' | 'md' | 'icon';

const VARIANTS: Record<Variant, string> = {
  default: 'bg-indigo-500 text-white hover:bg-indigo-400 shadow-sm',
  outline: 'border border-white/15 bg-transparent text-white/80 hover:bg-white/5',
  ghost: 'text-white/60 hover:bg-white/5 hover:text-white/90',
  subtle: 'bg-white/5 text-white/80 hover:bg-white/10 border border-white/10',
  danger: 'bg-red-500/90 text-white hover:bg-red-500',
};

const SIZES: Record<Size, string> = {
  sm: 'h-7 px-2.5 text-[11px] gap-1',
  md: 'h-9 px-4 text-sm gap-1.5',
  icon: 'h-7 w-7',
};

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  size?: Size;
};

export const Button = forwardRef<HTMLButtonElement, Props>(
  ({ className, variant = 'default', size = 'md', ...props }, ref) => (
    <button
      ref={ref}
      className={cn(
        'inline-flex items-center justify-center rounded-lg font-semibold transition disabled:opacity-40 disabled:pointer-events-none focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-indigo-400/50',
        VARIANTS[variant],
        SIZES[size],
        className,
      )}
      {...props}
    />
  ),
);
Button.displayName = 'Button';

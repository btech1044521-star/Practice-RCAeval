import { cn } from '../../lib/cn';

/**
 * Loupe mark — a magnifier lens whose glass holds a small hypothesis graph
 * (a node branching into two), evoking "inspect the root cause".
 */
export default function Logo({ className, size = 32 }: { className?: string; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      className={cn('shrink-0', className)}
      aria-hidden
    >
      <defs>
        <linearGradient id="loupe-g" x1="0" y1="0" x2="32" y2="32" gradientUnits="userSpaceOnUse">
          <stop stopColor="#818cf8" />
          <stop offset="0.55" stopColor="#6366f1" />
          <stop offset="1" stopColor="#22d3ee" />
        </linearGradient>
      </defs>
      {/* lens ring */}
      <circle cx="13" cy="13" r="9.5" stroke="url(#loupe-g)" strokeWidth="2.2" />
      <circle cx="13" cy="13" r="9.5" fill="url(#loupe-g)" fillOpacity="0.1" />
      {/* handle */}
      <rect
        x="19.5"
        y="19.5"
        width="9"
        height="3.2"
        rx="1.6"
        transform="rotate(45 19.5 19.5)"
        fill="url(#loupe-g)"
      />
      {/* hypothesis graph inside the glass: root → two children */}
      <circle cx="13" cy="8.8" r="1.7" fill="#e0e7ff" />
      <circle cx="9.2" cy="16.4" r="1.5" fill="#22d3ee" />
      <circle cx="16.8" cy="16.4" r="1.5" fill="#34d399" />
      <path
        d="M13 10.4 L9.2 14.9 M13 10.4 L16.8 14.9"
        stroke="#c7d2fe"
        strokeWidth="1.1"
        strokeLinecap="round"
      />
    </svg>
  );
}

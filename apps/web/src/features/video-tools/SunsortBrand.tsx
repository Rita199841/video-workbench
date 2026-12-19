import { useId } from "react";

interface SunsortBrandProps {
  className?: string;
  compact?: boolean;
}

export function SunsortBrand({ className, compact = false }: SunsortBrandProps) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const silkId = `sunsort-silk-${uid}`;
  const glowId = `sunsort-core-glow-${uid}`;

  return (
    <svg
      viewBox={compact ? "234 6 44 44" : "0 0 402 56"}
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      role="img"
      aria-label="SUNSORT"
      className={["sunsort-brand", className].filter(Boolean).join(" ")}
    >
      <defs>
        <linearGradient id={silkId} gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="402" y2="0">
          <stop offset="0%" stopColor="var(--ss-ink, #ffffff)" stopOpacity="0.92" />
          <stop offset="52%" stopColor="var(--ss-silk, #d8f5e6)" stopOpacity="1" />
          <stop offset="100%" stopColor="var(--ss-ink, #ffffff)" stopOpacity="0.92" />
        </linearGradient>
        <radialGradient id={glowId} cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="var(--ss-center, #ecfdf5)" stopOpacity="1" />
          <stop offset="55%" stopColor="var(--ss-halo, #6ee7b7)" stopOpacity="0.9" />
          <stop offset="100%" stopColor="#10b981" stopOpacity="0" />
        </radialGradient>
      </defs>
      <g stroke={`url(#${silkId})`} strokeWidth={2.1} strokeLinecap="round" strokeLinejoin="round">
        <path d="M 42 18 C 42 14, 37 12, 30 12 C 22 12, 18 15.5, 18 20 C 18 25, 23 26.5, 30 28 C 37 29.5, 42 31, 42 36.5 C 42 41, 37 44, 29.5 44 C 22 44, 17.5 41, 17.5 37" />
        <path d="M 72 12 L 72 32 C 72 39.5, 78 44, 86 44 C 94 44, 100 39.5, 100 32 L 100 12" />
        <path d="M 128 44 L 128 13 L 156 43 L 156 12" />
        <path d="M 210 18 C 210 14, 205 12, 198 12 C 190 12, 186 15.5, 186 20 C 186 25, 191 26.5, 198 28 C 205 29.5, 210 31, 210 36.5 C 210 41, 205 44, 197.5 44 C 190 44, 185.5 41, 185.5 37" />
        <path d="M 240.5 24.5 A 16 16 0 0 1 271.5 24.5" stroke="var(--ss-orbit, #a7f3d0)" />
        <path d="M 271.5 31.5 A 16 16 0 0 1 240.5 31.5" stroke="var(--ss-orbit, #a7f3d0)" />
        <path d="M 300 44 L 300 12 L 316 12 C 323 12, 327 16, 327 21.5 C 327 27, 323 30.5, 316 30.5 L 305 30.5" />
        <path d="M 315 30.5 L 328 44" />
        <path d="M 352 12 L 386 12" />
        <path d="M 369 18.5 L 369 44" />
      </g>
      <circle cx="256" cy="28" r="6.5" fill={`url(#${glowId})`} opacity={compact ? 0.95 : 0.55} />
      <circle cx="256" cy="28" r={compact ? 3.5 : 2.2} fill="var(--ss-core, #d1fae5)" />
    </svg>
  );
}

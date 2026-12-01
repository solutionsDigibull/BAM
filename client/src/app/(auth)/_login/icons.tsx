import type { ReactNode } from "react";

/** The 16x16 icons of the login card; decorative, so hidden from assistive technology. */
type IconProps = {
  size: number;
  children: ReactNode;
  fill: string;
  stroke?: string;
  strokeWidth?: string;
};

function Icon({ size, children, fill, stroke, strokeWidth }: IconProps) {
  // The attribute order is part of the DOM snapshot (#1273); the line icons share one stroke style.
  const line = stroke
    ? ({ stroke, strokeWidth, strokeLinecap: "round", strokeLinejoin: "round" } as const)
    : undefined;
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill={fill} {...line} aria-hidden>
      {children}
    </svg>
  );
}

const LINE = { fill: "none", stroke: "currentColor" } as const;

export const Alert = () => (
  <Icon size={15} {...LINE} strokeWidth="1.6">
    <circle cx="8" cy="8" r="6.2" />
    <path d="M8 4.6v4M8 11.2v.1" />
  </Icon>
);

export const Arrow = ({ dir }: { dir: "left" | "right" }) => (
  <Icon size={20} {...LINE} strokeWidth="1.8">
    {dir === "left" ? <path d="M13 8H3m4-4L3 8l4 4" /> : <path d="M3 8h10M9 4l4 4-4 4" />}
  </Icon>
);

export const PauseIcon = () => (
  <Icon size={18} fill="currentColor">
    <rect x="4" y="3" width="2.6" height="10" rx="0.8" />
    <rect x="9.4" y="3" width="2.6" height="10" rx="0.8" />
  </Icon>
);

export const PlayIcon = () => (
  <Icon size={18} fill="currentColor">
    <path d="M5 3.2v9.6a.6.6 0 0 0 .9.5l7.4-4.8a.6.6 0 0 0 0-1L5.9 2.7a.6.6 0 0 0-.9.5z" />
  </Icon>
);

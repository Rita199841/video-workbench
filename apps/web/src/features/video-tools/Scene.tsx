import { useId } from "react";

import type { Product } from "./types";

const paths = {
  back: "M20 12H4m7-7-7 7 7 7",
  next: "M4 12h16m-7-7 7 7-7 7",
  clone: "M9 8h10a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2ZM3 15V5a2 2 0 0 1 2-2h10m-3 9 4 2.5-4 2.5Z",
  swap: "M3 7h17l-4-4m5 14H4l4 4M3 7v4m18 6v-4",
  plus: "M5 12h14M12 5v14",
  folder: "M3 19V5a1 1 0 0 1 1-1h6l2 3h8a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1ZM3 11h18",
  upload: "M12 16V3m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4",
  check: "m4 12 5 5L20 6",
};

export function Icon({ name }: { name: keyof typeof paths }) {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path d={paths[name]} stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
  </svg>;
}

interface SceneProps {
  product: Product;
  variant?: number;
  portrait?: boolean;
  original?: boolean;
  caption?: string;
}

export function Scene({ product, variant = 0, portrait, original, caption }: SceneProps) {
  const id = useId();
  // Generic layout placeholder. Never draw an unrelated product for a live project.
  const wall = ["#467a7d", "#c6e6d5"];
  const body = original ? ["#917365", "#e8c8ab", "#906b5c"]
    : ["#142537", "#466077", "#102332"];
  const zoom = [1, 1.22, 0.85, 1.12][variant % 4];
  const fill = (key: string) => "url(#" + id + key + ")";
  return (
    <svg className="vt-scene" viewBox={portrait ? "110 -180 540 960" : "0 90 760 405"}
      preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <linearGradient id={id + "wall"} x1="0" y1="0" x2="1" y2="0.7">
          <stop stopColor={wall[0]} /><stop offset="1" stopColor={wall[1]} />
        </linearGradient>
        <linearGradient id={id + "body"}>
          <stop stopColor={body[0]} /><stop offset=".34" stopColor={body[1]} />
          <stop offset="1" stopColor={body[2]} />
        </linearGradient>
      </defs>
      <rect x="-200" y="-240" width="1200" height="1100" fill={fill("wall")} />
      <path d="M545-200h148L371 375H223zM713-200h300L691 375H391z" fill="#fffde2" opacity=".23" />
      <path d="M0 375H760V800H0Z" fill="#90b7aa" />
      <path d="M223 375h468L250 700h-300v-96Z" fill="#fffbe2" opacity=".36" />
      <g transform="translate(94 375)">
        <g fill="#1e5656">
          <path d="M0-30Q-104-120-72-185Q-6-166 0-30M5-42Q-16-206 40-233Q76-171 5-42M14-23Q32-140 103-138Q106-66 14-23" />
          <path opacity=".65" d="M25-32Q-8-177-48-205Q-72-100 25-32M8-29Q-1-176 83-183Q70-95 8-29" />
        </g>
        <path d="M-44-75H54L41 9Q3 20-31 9Z" fill="#f6e1c3" />
        <path d="M17-75H54L41 9Q24 14 7 13Z" fill="#000" opacity=".1" />
      </g>
      <g transform="translate(630 376) rotate(-5)">
        <rect x="-55" y="5" width="207" height="36" rx="5" fill="#435360" />
        <rect x="-47" y="10" width="201" height="25" rx="3" fill="#f7ecd4" />
        <rect x="-31" y="-20" width="167" height="26" rx="4" fill="#c16d47" />
        <rect x="-20" y="-15" width="155" height="16" fill="#f1d7b7" />
      </g>
      <g transform={"translate(380 300) scale(" + zoom + ") translate(-380 -300)"}>
        <ellipse cx="416" cy="430" rx="166" ry="13" fill="#263340" opacity=".16" />
        <path d="M251 173 374 130 511 170 385 220Z" fill={body[1]} />
        <path d="M251 173 385 220V430L251 387Z" fill={body[0]} />
        <path d="M385 220 511 170V383L385 430Z" fill={fill("body")} />
        <path d="M307 154 442 198V262L469 252V188L336 144Z" fill="#e6c599" opacity=".92" />
        <text x="319" y="305" transform="rotate(17 319 305)" textAnchor="middle" fill="white"
          fontSize="18">{Array.from(product).slice(0, 6).join("")}</text>
      </g>
      {portrait && <>
        <text x="380" y="-38" textAnchor="middle" fill="white" fontSize="25" letterSpacing="6">日 常 好 物</text>
        <text x="380" y="574" textAnchor="middle" fill="#162435" fontSize="44" fontWeight="700">{caption}</text>
      </>}
    </svg>
  );
}

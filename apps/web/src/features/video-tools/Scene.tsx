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
  const lamp = product === "lamp";
  const wall = lamp ? ["#b77951", "#ffdfae"] : ["#467a7d", "#c6e6d5"];
  const body = original ? ["#917365", "#e8c8ab", "#906b5c"]
    : lamp ? ["#142537", "#466077", "#102332"] : ["#916239", "#f7bd74", "#b37742"];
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
        <radialGradient id={id + "light"}>
          <stop stopColor="#fffdd6" /><stop offset="1" stopColor="#fff3c3" stopOpacity="0" />
        </radialGradient>
      </defs>
      <rect x="-200" y="-240" width="1200" height="1100" fill={fill("wall")} />
      <path d="M545-200h148L371 375H223zM713-200h300L691 375H391z" fill="#fffde2" opacity=".23" />
      <path d="M0 375H760V800H0Z" fill={lamp ? "#e0ab7e" : "#90b7aa"} />
      <path d="M223 375h468L250 700h-300v-96Z" fill="#fffbe2" opacity=".36" />
      <g transform="translate(94 375)">
        <g fill={lamp ? "#526052" : "#1e5656"}>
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
        {lamp ? <>
          <ellipse cx="316" cy="345" rx="185" ry="146" fill={fill("light")} />
          <path d="M449 413 512 250 345 148" fill="none" stroke={body[0]} strokeWidth="20" strokeLinejoin="round" />
          <path d="M443 411 505 252 345 154" fill="none" stroke={body[1]} strokeWidth="5" />
          <circle cx="512" cy="250" r="22" fill={body[0]} />
          <circle cx="512" cy="250" r="13" fill="#d8b17e" />
          <g transform="translate(337 146) rotate(22)">
            <rect x="-27" y="-26" width="54" height="45" rx="12" fill={body[0]} />
            <path d="M-47 4Q-37-7 36-3Q61 10 110 97H-111Z" fill={fill("body")} />
            <ellipse cy="97" rx="111" ry="21" fill="#fff1c2" />
            <ellipse cy="97" rx="85" ry="13" fill="#fffdf1" />
          </g>
          <rect x="343" y="405" width="202" height="25" rx="12" fill={body[0]} />
          <ellipse cx="444" cy="406" rx="100" ry="13" fill={body[1]} />
          <ellipse cx="394" cy="406" rx="9" ry="3" fill="#f9d18e" />
        </> : <>
          <path d="M433 184H472Q529 184 507 274Q495 319 446 318" fill="none" stroke={body[0]} strokeWidth="23" />
          <path d="M286 163H467L452 413Q449 443 303 416Z" fill={fill("body")} />
          <ellipse cx="377" cy="166" rx="91" ry="13" fill="#f7e4c9" />
          <rect x="280" y="132" width="193" height="40" rx="14" fill="#1a4043" />
          <ellipse cx="376" cy="134" rx="94" ry="13" fill="#376163" />
          <rect x="331" y="113" width="83" height="20" rx="8" fill="#173638" />
          <path d="M354 285q23-45 46 0M357 296h39" fill="none" stroke="#fff8db" strokeWidth="5" />
        </>}
      </g>
      {portrait && <>
        <text x="380" y="-38" textAnchor="middle" fill="white" fontSize="25" letterSpacing="6">日 常 好 物</text>
        <text x="380" y="574" textAnchor="middle" fill="#162435" fontSize="44" fontWeight="700">{caption}</text>
      </>}
    </svg>
  );
}

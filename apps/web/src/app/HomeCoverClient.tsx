"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { useSearchParams } from "next/navigation";
import { coverSession } from "./cover-session";
import "./home-sunsort.css";
import { SunsortBrand } from "../features/video-tools/SunsortBrand";

type CoverPhase = "idle" | "converging" | "beam" | "rippling" | "done";

interface Particle {
  sx: number;
  sy: number;
  tx: number;
  ty: number;
  swirlAmp: number;
  delay: number;
  duration: number;
  size: number;
  hueShift: number;
  maxAlpha: number;
}

interface Ripple {
  delay: number;
  opacity: number;
}

const TIMINGS = {
  converge: 3200,
  beamHold: 1350,
  ripple: 1650,
} as const;

function easeInOutCubic(t: number) {
  return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
}

function easeOutQuart(t: number) {
  return 1 - Math.pow(1 - t, 4);
}

function easeInOutSine(t: number) {
  return -(Math.cos(Math.PI * t) - 1) / 2;
}

// Keep the auth/session subtree mounted across navigation and manual replays.
export function HomeCoverClient({ home, children }: { home: boolean; children: ReactNode }) {
  const skip = useSearchParams().get("cover") === "0";
  const [open, setOpen] = useState<boolean | null>(null);
  const replay = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);

  useLayoutEffect(() => {
    setOpen(coverSession.shouldShow(home, skip));
  }, [home, skip]);

  const finish = useCallback(() => {
    coverSession.enter();
    setOpen(false);
  }, []);

  useLayoutEffect(() => {
    if (home && open === false && restoreFocus.current) {
      replay.current?.focus({ preventScroll: true });
      restoreFocus.current = false;
    }
  }, [home, open]);

  return (
    <>
      <div className="ss-workspace" inert={home && open !== false} data-checking={home && open === null}>
        {children}
      </div>
      {home && open && <Intro onFinish={finish} />}
      {home && open === false && (
        <button ref={replay} type="button" className="ss-replay" onClick={() => {
          restoreFocus.current = true;
          setOpen(true);
        }}>
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none"
            stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
            <path d="M3 3v5h5" />
          </svg>
          返回封面
        </button>
      )}
    </>
  );
}

function Intro({ onFinish }: { onFinish: () => void }) {
  const [phase, setPhase] = useState<CoverPhase>("idle");
  const enter = useRef<HTMLButtonElement>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const phaseRef = useRef<CoverPhase>("idle");
  const phaseStartRef = useRef(0);
  const particlesRef = useRef<Particle[]>([]);
  const ripplesRef = useRef<Ripple[]>([]);
  const animFrameRef = useRef<number | null>(null);
  const dimsRef = useRef({ width: 0, height: 0, dpr: 1 });

  const spawnParticles = useCallback((width: number, height: number) => {
    const list: Particle[] = [];
    const count = Math.min(340, Math.max(200, Math.floor((width * height) / 4800)));
    const cx = width / 2;
    const cy = height / 2;

    for (let i = 0; i < count; i++) {
      const edgeBias = Math.random();
      let sx: number;
      let sy: number;

      if (edgeBias < 0.35) {
        const corner = Math.floor(Math.random() * 4);
        const spreadX = width * (0.04 + Math.random() * 0.28);
        const spreadY = height * (0.04 + Math.random() * 0.28);
        sx = corner % 2 === 0 ? spreadX : width - spreadX;
        sy = corner < 2 ? spreadY : height - spreadY;
      } else {
        const side = Math.floor(Math.random() * 4);
        const margin = 0.02 + Math.random() * 0.16;
        if (side === 0) {
          sx = Math.random() * width;
          sy = height * margin;
        } else if (side === 1) {
          sx = width * (1 - margin);
          sy = Math.random() * height;
        } else if (side === 2) {
          sx = Math.random() * width;
          sy = height * (1 - margin);
        } else {
          sx = width * margin;
          sy = Math.random() * height;
        }
      }

      const dx = cx - sx;
      const dy = cy - sy;
      const dist = Math.hypot(dx, dy) || 1;
      const swirlSign = i % 2 === 0 ? 1 : -1;
      const swirlAmp = (28 + Math.random() * 68) * swirlSign * (dist / Math.max(width, height));

      list.push({
        sx,
        sy,
        tx: cx + (Math.random() - 0.5) * 10,
        ty: cy + (Math.random() - 0.5) * Math.min(180, height * 0.22),
        swirlAmp,
        delay: Math.random() * 0.34,
        duration: 0.62 + Math.random() * 0.36,
        size: 0.9 + Math.random() * 2.1,
        hueShift: Math.random(),
        maxAlpha: 0.28 + Math.random() * 0.58,
      });
    }

    particlesRef.current = list;
  }, []);

  const resizeCanvas = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = window.innerWidth;
    const height = window.innerHeight;
    dimsRef.current = { width, height, dpr };

    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }, []);

  const renderLoop = useCallback(function frame(now: number) {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return onFinish();

    const { width, height } = dimsRef.current;

    const drawEmeraldBeam = (intensity: number, breathTime: number, expandProgress = 0) => {
      if (intensity <= 0.002) return;

      const cx = width / 2;
      const cy = height / 2;
      const breathe = 0.92 + 0.08 * Math.sin(breathTime * 0.0032);
      const beamHeight = Math.min(height * 0.62, 460) * (1 + expandProgress * 0.45);
      const beamWidth = (54 + expandProgress * 220) * breathe;

      ctx.save();
      ctx.globalCompositeOperation = "screen";

      const outerRadius = Math.max(160, beamHeight * 0.58) * (1 + expandProgress * 0.6);
      const outerGrad = ctx.createRadialGradient(cx, cy, 0, cx, cy, outerRadius);
      outerGrad.addColorStop(0, `rgba(110, 231, 183, ${0.24 * intensity * breathe})`);
      outerGrad.addColorStop(0.35, `rgba(52, 211, 153, ${0.12 * intensity * breathe})`);
      outerGrad.addColorStop(0.7, `rgba(16, 185, 129, ${0.04 * intensity})`);
      outerGrad.addColorStop(1, "rgba(6, 11, 9, 0)");
      ctx.fillStyle = outerGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, outerRadius, 0, Math.PI * 2);
      ctx.fill();

      ctx.save();
      ctx.translate(cx, cy);
      ctx.scale(1, beamHeight / 2 / beamWidth);
      const beamGrad = ctx.createRadialGradient(0, 0, 0, 0, 0, beamWidth);
      beamGrad.addColorStop(0, `rgba(220, 252, 238, ${0.46 * intensity * breathe})`);
      beamGrad.addColorStop(0.28, `rgba(134, 239, 192, ${0.32 * intensity * breathe})`);
      beamGrad.addColorStop(0.62, `rgba(52, 211, 153, ${0.12 * intensity})`);
      beamGrad.addColorStop(1, "rgba(16, 185, 129, 0)");
      ctx.fillStyle = beamGrad;
      ctx.beginPath();
      ctx.arc(0, 0, beamWidth, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      const coreGrad = ctx.createLinearGradient(cx, cy - beamHeight * 0.36, cx, cy + beamHeight * 0.36);
      coreGrad.addColorStop(0, "rgba(209, 250, 229, 0)");
      coreGrad.addColorStop(0.5, `rgba(224, 253, 240, ${0.36 * intensity * breathe})`);
      coreGrad.addColorStop(1, "rgba(209, 250, 229, 0)");
      ctx.strokeStyle = coreGrad;
      ctx.lineWidth = (2.4 + expandProgress * 10) * breathe;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(cx, cy - beamHeight * 0.34);
      ctx.lineTo(cx, cy + beamHeight * 0.34);
      ctx.stroke();

      ctx.restore();
    };

    const drawWaterRipples = (progress: number) => {
      const cx = width / 2;
      const cy = height / 2;
      const maxR = Math.hypot(width, height) * 0.62;

      ctx.save();
      ctx.globalCompositeOperation = "screen";

      for (const rp of ripplesRef.current) {
        const localP = Math.max(0, Math.min(1, (progress - rp.delay) / (1 - rp.delay)));
        if (localP <= 0 || localP >= 1) continue;

        const eased = easeOutQuart(localP);
        const radius = 16 + eased * maxR;
        const alpha = Math.sin(localP * Math.PI) * rp.opacity;

        const ringWidth = 36 + eased * 90;
        const grad = ctx.createRadialGradient(
          cx,
          cy,
          Math.max(0, radius - ringWidth),
          cx,
          cy,
          radius + ringWidth * 0.35,
        );
        grad.addColorStop(0, "rgba(52, 211, 153, 0)");
        grad.addColorStop(0.55, `rgba(134, 239, 192, ${alpha * 0.45})`);
        grad.addColorStop(0.78, `rgba(167, 243, 208, ${alpha})`);
        grad.addColorStop(1, "rgba(16, 185, 129, 0)");

        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(cx, cy, radius + ringWidth * 0.35, 0, Math.PI * 2);
        ctx.fill();
      }

      ctx.restore();
    };

    ctx.clearRect(0, 0, width, height);
    const phase = phaseRef.current;
    const elapsed = Math.max(0, now - phaseStartRef.current);

    if (phase === "converging") {
      const globalP = Math.min(1, elapsed / TIMINGS.converge);
      const particles = particlesRef.current;

      ctx.save();
      ctx.globalCompositeOperation = "screen";

      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        const localRaw = (globalP - p.delay) / p.duration;
        if (localRaw <= 0) continue;

        const t = Math.min(1, localRaw);
        const eased = easeInOutCubic(t);

        const dx = p.tx - p.sx;
        const dy = p.ty - p.sy;
        const len = Math.hypot(dx, dy) || 1;
        const nx = -dy / len;
        const ny = dx / len;
        const wave = Math.sin(t * Math.PI) * p.swirlAmp;

        const x = p.sx + dx * eased + nx * wave;
        const y = p.sy + dy * eased + ny * wave;

        const fadeIn = Math.min(1, t / 0.22);
        const fadeOut = t > 0.85 ? 1 - (t - 0.85) / 0.15 : 1;
        const alpha = p.maxAlpha * fadeIn * (0.35 + 0.65 * fadeOut);

        const r = p.size * (1.2 - 0.35 * eased);
        const color =
          p.hueShift < 0.5
            ? `rgba(167, 243, 208, ${alpha})`
            : `rgba(110, 231, 183, ${alpha})`;

        const glowR = r * 4.2;
        const g = ctx.createRadialGradient(x, y, 0, x, y, glowR);
        g.addColorStop(0, color);
        g.addColorStop(0.4, `rgba(52, 211, 153, ${alpha * 0.32})`);
        g.addColorStop(1, "rgba(16, 185, 129, 0)");
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(x, y, glowR, 0, Math.PI * 2);
        ctx.fill();
      }

      ctx.restore();

      const beamBuild = Math.max(0, (globalP - 0.48) / 0.52);
      drawEmeraldBeam(easeInOutSine(beamBuild), now, 0);

      if (globalP >= 1) {
        phaseRef.current = "beam";
        setPhase("beam");
        phaseStartRef.current = now;
      }
    } else if (phase === "beam") {
      const p = Math.min(1, elapsed / TIMINGS.beamHold);
      drawEmeraldBeam(1, now, 0);

      if (p >= 1) {
        phaseRef.current = "rippling";
        phaseStartRef.current = now;
        setPhase("rippling");
      }
    } else if (phase === "rippling") {
      const p = Math.min(1, elapsed / TIMINGS.ripple);
      const beamFade = Math.max(0, 1 - easeInOutSine(Math.min(1, p * 1.15)));
      drawEmeraldBeam(beamFade, now, easeOutQuart(p));
      drawWaterRipples(p);

      if (p >= 1) {
        phaseRef.current = "done";
        animFrameRef.current = null;
        onFinish();
        return;
      }
    }

    animFrameRef.current = requestAnimationFrame(frame);
  }, [onFinish]);

  useLayoutEffect(() => {
    enter.current?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const reduce = () => {
      if (motion.matches && phaseRef.current !== "idle") onFinish();
    };
    const resize = () => {
      if (phaseRef.current === "idle") return;
      resizeCanvas();
      if (phaseRef.current === "converging") {
        spawnParticles(dimsRef.current.width, dimsRef.current.height);
      }
    };
    window.addEventListener("resize", resize);
    motion.addEventListener("change", reduce);
    return () => {
      motion.removeEventListener("change", reduce);
      window.removeEventListener("resize", resize);
      if (animFrameRef.current !== null) cancelAnimationFrame(animFrameRef.current);
    };
  }, [onFinish, resizeCanvas, spawnParticles]);

  function start() {
    if (phaseRef.current !== "idle") return;
    coverSession.enter();
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return onFinish();
    resizeCanvas();
    const { width, height } = dimsRef.current;
    phaseRef.current = "converging";
    setPhase("converging");
    phaseStartRef.current = performance.now();
    spawnParticles(width, height);
    ripplesRef.current = [
      { delay: 0, opacity: 0.34 },
      { delay: 0.16, opacity: 0.22 },
      { delay: 0.32, opacity: 0.14 },
    ];
    animFrameRef.current = requestAnimationFrame(renderLoop);
  }

  return (
    <div role="dialog" aria-modal="true" aria-label="SUNSORT" className="ss-cover" data-phase={phase}
      onKeyDown={event => { if (event.key === "Escape") onFinish(); }}>
      <canvas ref={canvasRef} aria-hidden="true" />
      <button ref={enter} className="ss-center" type="button" aria-label="进入 SUNSORT 工作台"
        aria-disabled={phase !== "idle"} onClick={start}>
        <span className="ss-orb" aria-hidden="true">
          <span className="ss-ring-outer" />
          <span className="ss-ring" />
          <span className="ss-core" />
        </span>
        <SunsortBrand className="ss-wordmark" />
        <span className="ss-enter">
          进入工作台
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none"
            stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <path d="M5 12h14m-7-7 7 7-7 7" />
          </svg>
        </span>
      </button>
    </div>
  );
}

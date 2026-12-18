import { useEffect, useRef, useState } from "react";
import { fields, restore, same } from "./timeline";
import type { StoryShot } from "./timeline";

type Board = StoryShot[];
type History = { past: Board[]; now: Board; future: Board[]; group?: string };
const fresh = (now: Board): History => ({ past: [], now, future: [] });

function read(key: string, source: Board) {
  try {
    const stored = sessionStorage.getItem(key);
    if (stored) return restore(source, JSON.parse(stored));
    return source;
  } catch { return source; }
}

export function useTimelineHistory(project: string, renderId: string, source: Board) {
  const key = "timeline-v2:" + project + ":" + renderId;
  const [versions, set] = useState<Record<string, History>>({});
  const [storageError, warn] = useState(false);
  const changeTime = useRef(0);
  const state = versions[key];
  const shots = state?.now ?? source;
  useEffect(() => {
    set(prev => prev[key] ? prev : { ...prev, [key]: fresh(read(key, source)) });
  }, [key, renderId, source]);
  useEffect(() => {
    if (!state) return;
    try { sessionStorage.setItem(key, JSON.stringify(state.now.map(fields))); }
    catch { warn(true); }
  }, [state, key]);

  function change(next: Board, group?: string) {
    const time = performance.now();
    const rapid = time - changeTime.current < 700;
    changeTime.current = time;
    set(prev => {
      const h = prev[key] ?? fresh(source);
      if (h.now.every((s,i) => same(s, next[i]))) return prev;
      const grouped = group && h.group === group && (rapid || group.startsWith("drag:"));
      return { ...prev, [key]: {
        past: grouped ? h.past : [...h.past.slice(-49), h.now], now: next, future: [], group,
      }};
    });
  }
  function patch(index: number, values: Partial<StoryShot>, group?: string) {
    change(shots.map((s,i) => i === index ? { ...s, ...values } : s), group);
  }
  function step(undo: boolean) {
    set(prev => {
      const h = prev[key];
      if (!h || !(undo ? h.past : h.future).length) return prev;
      const updated = undo
        ? { past: h.past.slice(0,-1), now: h.past.at(-1)!, future: [h.now,...h.future] }
        : { past: [...h.past, h.now], now: h.future[0], future: h.future.slice(1) };
      return { ...prev, [key]: updated };
    });
  }
  return { shots, change, patch, step, storageError, undo: !!state?.past.length, redo: !!state?.future.length };
}

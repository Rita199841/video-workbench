"use client";

import { Button } from "antd";
import { useState } from "react";
import type { StoryShot } from "../video-tools/live-host";
import { boundaries, roll } from "./timeline";

type Props = {
  shots: StoryShot[];
  externalHistory?: boolean;
  disabled: boolean;
  edit: (shots: StoryShot[]) => void;
  locate: (index: number) => void;
};

// Never mutate the reviewed version. Commit cut changes only to the parent's pending draft.
export function CutEditor({shots, disabled, edit, locate, externalHistory}: Props) {
  const [earlier, undo] = useState<StoryShot[][]>([]);
  const [later, redo] = useState<StoryShot[][]>([]);
  const [drag, move] = useState<StoryShot[]>();
  const visible = drag ?? shots;
  const marks = boundaries(visible);
  const total = marks.at(-1)!;
  function commit(next?: StoryShot[]) {
    move(undefined);
    if (!next || next === shots || disabled) return;
    if (!externalHistory) undo(prev=>[...prev.slice(-29), shots]);
    redo([]);
    edit(next);
  }
  function restore(stack: StoryShot[][], back: boolean) {
    const target = stack.at(-1);
    if (!target || disabled) return;
    (back ? undo : redo)(stack.slice(0,-1));
    (back ? redo : undo)(prev=>[...prev, shots]);
    edit(shots.map((shot,i)=>({...shot, duration_ms:target[i].duration_ms})));
  }
  function position(e: React.PointerEvent<HTMLButtonElement>, index: number) {
    const rect = e.currentTarget.parentElement!.getBoundingClientRect();
    return roll(shots, index, (e.clientX-rect.left) / rect.width * total);
  }
  return <section className="tb-cuts">
    <div className="vt-inline">
      <strong>分镜时间线</strong>
      {!externalHistory && <><Button size="small" disabled={!earlier.length || disabled} onClick={()=>restore(earlier,true)}>撤销</Button>
      <Button size="small" disabled={!later.length || disabled} onClick={()=>restore(later,false)}>重做</Button></>}
      <small>拖动分界或按 ← / → 微调一帧，Shift 加方向键调整半秒</small>
    </div>
    <div className="tb-roll-scroll"><div className="tb-roll" style={{minWidth:Math.max(340, total/12)}}>
      {visible.map((s,i)=><button key={i} type="button" style={{flex:s.duration_ms}}
        disabled={disabled} onClick={()=>locate(i)} aria-label={"定位镜头 "+(i+1)}>
        {i+1} · {s.duration_ms} ms</button>)}
      {marks.slice(1,-1).map((ms,i)=><button type="button" className="tb-grip" key={"cut"+i}
        aria-label={"切点 "+(i+1)+" · "+ms+" ms"} disabled={disabled}
        style={{left:100*ms/total+"%"}} onPointerDown={e=>e.currentTarget.setPointerCapture(e.pointerId)}
        onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId)) move(position(e,i));}}
        onPointerUp={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId)) commit(position(e,i));}}
        onPointerCancel={()=>move(undefined)}
        onKeyDown={e=>{
          if (e.key!=="ArrowLeft" && e.key!=="ArrowRight") return;
          e.preventDefault();
          commit(roll(shots,i,ms+(e.key==="ArrowLeft"?-1:1)*(e.shiftKey?500:1000/30)));
        }}>‖</button>)}
    </div></div>
  </section>;
}

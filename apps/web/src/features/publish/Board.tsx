import { Button, Segmented, Select } from "antd";
import type { Attempt, Board, Plan } from "./api";
import { stages } from "./Handoff";
import { beijingTime, dayOf, monday, shiftDay, summary } from "./schedule";

export const states = {draft:"待 G3",confirmed:"G3 已确认",stale:"已失效",superseded:"历史版本"};
export function Status({plan,item}:{plan:Plan;item?:Attempt|null}) {
  const name=item?.status??plan.status;
  return <span className="ps-tag" data-status={name}>{item?stages[item.status]:states[plan.status]}</span>;
}

type Props = {
  board:Board; start:string; days:number; account:string; editor:boolean; busy:boolean;
  change:(date:string,span:number)=>void; filter:(account:string)=>void;
  show:(plan:Plan)=>void; write:(id?:string)=>void;
};

export function ScheduleBoard({board,start,days,account,editor,busy,change,filter,show,write}:Props) {
  const today=dayOf(Date.now());
  const {rows,conflicts,gap}=summary(board,account);
  const accounts=account?[account]:board.accounts;
  return <>
    <div className="wb-row">
      <div className="wb-group">
        <Button onClick={()=>change(shiftDay(start,-7),days)}>上周</Button>
        <Button onClick={()=>change(monday(Date.now()),days)}>本周</Button>
        <Button onClick={()=>change(shiftDay(start,7),days)}>下周</Button>
        <strong>{start.replaceAll("-",".")} – {shiftDay(start,days-1).slice(5).replace("-",".")}</strong>
        <Segmented value={days} onChange={d=>change(start,d)} options={[{label:"7 天",value:7},{label:"14 天",value:14}]}/>
        <Select aria-label="筛选排期账号" className="ps-account" value={account} onChange={filter}
          options={["",...board.accounts].map(id=>({value:id,label:id||"全部账号"}))}/>
      </div>
      {editor&&<Button type="primary" disabled={busy} onClick={()=>write()}>＋ 新建计划</Button>}
    </div>
    <div className="ps-layout">
      <section className="ps-calendar">
        <div className="ps-summary">
          <span>计划 <b>{rows.length}</b> 条</span>
          <span>项目空档 <b>{gap}</b> 条</span>
          <span className={conflicts?"ps-warning":""}>冲突 <b>{conflicts}</b> 条</span>
          <small>同一账号间隔不足 2 小时</small>
        </div>
        <div className="ps-scroll">
          <table className="ps-matrix" style={{minWidth:days===14?1470:700}}>
            <thead><tr><th>发布账号<small>计划 / 配额</small></th>
              {board.days.map((d,i)=><th key={d.date_local} data-today={today===d.date_local}>
                <span>周{"一二三四五六日"[i%7]}</span> {d.date_local.slice(5).replace("-","/")}
                <small data-gap={!!d.gap}>{d.count} / {d.quota} {d.gap?"· 缺 "+d.gap:""}</small>
              </th>)}
            </tr></thead>
            <tbody>
              {accounts.map(a=><tr key={a}>
                <th scope="row">{a}<small>{rows.filter(e=>e.plan.account.toLowerCase()===a.toLowerCase()).length} 条计划</small></th>
                {board.dates.map(day=>{
                  const cell=rows.filter(e=>e.date_local===day&&e.plan.account.toLowerCase()===a.toLowerCase());
                  return <td key={day} data-today={today===day}>
                    {cell.map(e=><button type="button" className="ps-card" data-conflict={!!e.conflicts.length}
                      key={e.plan.id} onClick={()=>show(e.plan)} title={e.plan.title}>
                      <strong>{beijingTime(e.plan.scheduled_at)}{e.conflicts.length>0&&<em>冲突</em>}</strong>
                      <small title={e.plan.label}>{e.plan.label}</small>
                      <span className="ps-clamp">{e.plan.title}</span>
                      <Status plan={e.plan} item={e.attempt}/>
                    </button>)}
                    {!cell.length&&<span className="ps-blank">—</span>}
                  </td>;
                })}
              </tr>)}
            </tbody>
          </table>
        </div>
        {!accounts.length&&<div className="ps-empty">还没有发布计划，请从待排期成片开始。</div>}
      </section>
      <aside className="wb-panel ps-pool">
        <div className="wb-row"><h2>待排期合格成片</h2><span className="wb-tag">{board.unscheduled.length}</span></div>
        <small>已通过 G2 且已选定标题</small>
        {board.unscheduled.map(s=><article key={s.candidate_id}>
          <small>{s.label}</small>
          <strong>{s.title}</strong>
          <p className="pub-tags">{s.hashtags.join(" ")}</p>
          {editor&&<Button block disabled={busy} onClick={()=>write(s.candidate_id)}>排入排期</Button>}
        </article>)}
        {!board.unscheduled.length&&<p className="ps-empty">暂无待排成片</p>}
      </aside>
    </div>
  </>;
}

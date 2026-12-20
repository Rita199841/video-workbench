"use client";


import { Alert, Button, Input, Popconfirm, Select, Skeleton } from "antd";
import type { Device } from "../publish/api";
import { useEffect, useMemo, useState } from "react";
import { money } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { costView, type Report, type Workbench } from "./api";

function Costs({ api }: { api: Workbench }) {
  const [range, setRange] = useState(["",""]);
  const [data, setData] = useState<Report>();
  const [error, setError] = useState("");
  const [from, to] = range;
  useEffect(() => {
    let active = true;
    setData(undefined);
    setError("");
    if (from && to && from > to) { setError("开始日期不能晚于结束日期"); return; }
    api.report(from, to).then(v => { if (active) setData(v); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [api, from, to]);
  const view = data && costView(data);
  return <section className="wb-panel wb-cost">
    <div className="wb-row"><h2>成本与产出</h2>
      <div className="wb-group wb-dates">
        <input aria-label="开始日期" type="date" value={from} onChange={e => setRange([e.target.value,to])} />
        至
        <input aria-label="结束日期" type="date" value={to} onChange={e => setRange([from,e.target.value])} />
        <Button size="small" type="text" onClick={() => setRange(["",""])}>全部</Button>
      </div>
    </div>
    {error ? <Alert type="error" title={error}/> : data && view ? <>
      <div className="wb-metrics">
        <div><span>合格单条均摊成本</span><b className="wb-accent">{view.unit}</b></div>
        <div><span>合格交付</span><b>{data.accepted_deliveries} 条</b><small>混剪 {data.track_a} · 复刻 {data.track_b}</small></div>
        <div><span>{view.provisional ? "暂计净成本" : "净成本"}</span><b>{money(data.net_cost_cents)}</b>
          <small>待核 {data.pending_count} 笔</small></div>
      </div>
      <div className="wb-scroll"><table>
        <thead><tr>{["任务类型","实付","预估","冲抵","待核"].map(k => <th key={k}>{k}</th>)}</tr></thead>
        <tbody>{view.rows.map(row => <tr key={row.name}>
          <td>{row.name}</td><td>{money(row.confirmed_cents)}</td><td>{money(row.estimated_cents)}</td>
          <td>{money(row.refund_offset_cents)}</td><td>{row.pending_count} 笔</td>
        </tr>)}</tbody>
        <tfoot><tr><td>合计</td><td>{money(data.confirmed_cents)}</td><td>{money(data.estimated_cents)}</td>
          <td>{money(data.refund_offset_cents)}</td><td>{data.pending_count} 笔</td></tr></tfoot>
      </table></div>
      <p className="wb-note">按北京时间统计入账和首次过审。净成本含预估、扣除冲抵，待核不计入。每个交付任务仅计一次。</p>
    </> : <Skeleton active/>}
  </section>;
}

function Members(){
  const {session,project}=useVideoTools();
  const [username,name]=useState("");
  const [role,select]=useState("member");
  const [busy,working]=useState(false);
  const [result,show]=useState<{ok:boolean;text:string}>();
  const user=username.trim();
  async function change(remove=false) {
    if(!user || project.role!=="admin")return;
    working(true);
    const path="/projects/"+project.id+"/members";
    try {
      if(remove)await session.call(path+"/"+encodeURIComponent(user),{method:"DELETE"});
      else await session.call(path,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({username:user,role})});
      show({ok:true,text:remove ? "已移除 "+user : "已为 "+user+" 分配"+(role==="member"?"只读":"编辑")+"权限"});
      name("");
    } catch(e){show({ok:false,text:e instanceof Error?e.message:"更新失败"})}
    finally{working(false)}
  }
  return <section className="v15-panel v15-stack">
    <div className="v15-head"><h3>成员权限</h3></div>
    <div>当前账号　{session.username} · {({admin:"管理员",editor:"编辑",member:"只读成员"})[project.role]}</div>
    {project.role==="admin" ? <>
      <span className="v15-muted">输入已有账号，添加项目成员或更新其角色。</span>
      <div className="v15-line">
        <Input style={{width:160}} disabled={busy} aria-label="成员账号" placeholder="成员账号" value={username} onChange={e=>name(e.target.value)}/>
        <Select aria-label="成员角色" disabled={busy} value={role} onChange={select} options={[{value:"member",label:"只读成员"},{value:"editor",label:"编辑"}]}/>
        <Button disabled={!user||busy} onClick={()=>change()}>分配权限</Button>
        <Popconfirm title={"确认将 "+user+" 移出项目？"} onConfirm={()=>change(true)} okText="移除" cancelText="取消">
          <Button danger type="text" disabled={!user||busy}>移除</Button>
        </Popconfirm>
      </div>
      {result&&<Alert type={result.ok?"success":"error"} title={result.text}/>}
    </> : <span className="v15-muted">仅项目管理员可以分配成员权限和设置预算。</span>}
  </section>;
}

function Connections(){
  const {session,project:{id}}=useVideoTools();
  const [devices,set]=useState<Device[]>();
  const [swanyo,model]=useState("读取中…");
  const [sorftime,setSource]=useState("读取中…");
  const [error,fail]=useState("");
  useEffect(()=>{
    const ctrl=new AbortController();
    const live=()=>!ctrl.signal.aborted;
    session.agent(id).status().then(v=>live()&&model(v.swanyo ? "已配置 "+(v.model??"") : "未启用")).catch(()=>live()&&model("状态不可用"));
    // This preflight only reads server configuration. Never probe a phone or run a paid search.
    session.workbench(id).morning().then(({config})=>session.workbench(id).preflight({
      mode:"title",site:config.sorftime_site,pages:1,queries:["状态检查"],
    })).then(info=>live()&&setSource(info.configured?"已配置":"未配置")).catch(()=>live()&&setSource("状态不可用"));
    session.publishing(id).devices(false,ctrl.signal).then(rows=>live()&&set(rows)).catch(()=>live()&&fail("渠道读取失败"));
    return ()=>ctrl.abort();
  },[session,id]);
  return <section className="v15-panel v15-stack">
    <div className="v15-head"><h3>渠道与外部连接</h3><span className="v15-muted">只读 · 未探测设备</span></div>
    <dl>
      <dt>Swanyo</dt><dd>{swanyo}</dd><dt>Sorftime</dt><dd>{sorftime}</dd>
      <dt>DraftPilot</dt><dd>{error||(!devices?"读取中…":devices.length ? devices.map(d=>
        <div key={d.key}>{d.label} · {d.account_handle || d.channel_name || "未绑定账号"}</div>) : "暂无手机渠道")}</dd>
    </dl>
  </section>;
}

export function Settings(){
  const {project:p,session,openPanel,busy}=useVideoTools();
  const api=useMemo(()=>session.workbench(p.id),[session,p.id]);
  const banned=[...new Set([...p.forbidden,...(p.pack_config.banned_words??[])])];
  return <div className="v15-page">
    <div className="v15-head"><h1>项目与费用</h1>
      <div className="v15-line">可用预算 <strong>{money(p.availableCents)}</strong>
        <Button disabled={busy} onClick={()=>openPanel("ledger")}>{p.role==="admin"?"费用台账与预算设置":"费用台账"}</Button>
      </div>
    </div>
    <div className="v15-columns">
      <section className="v15-panel v15-stack">
        <div className="v15-head"><h3>{p.name}</h3>{p.role!=="member" && <Button disabled={busy} onClick={()=>openPanel("configure")}>编辑配置</Button>}</div>
        <dl>
          <dt>商品或品类</dt><dd>{p.product}</dd>
          <dt>卖点</dt><dd>{p.claims.join("、")||"未设置"}</dd>
          <dt>禁词</dt><dd>{banned.join("、")||"未设置"}</dd>
          <dt>语言与语气</dt><dd>{p.pack_config.locale||"未设置"} · {p.pack_config.tone||"未设置"}</dd>
        </dl>
      </section>
      <Connections/>
    </div>
    <Costs key={p.availableCents} api={api}/>
    <Members/>
  </div>;
}

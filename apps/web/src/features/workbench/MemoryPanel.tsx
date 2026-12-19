import { Button, Input, Modal, Popconfirm } from "antd";
import { useState } from "react";
import { categories, type AgentApi, type ImportFormat, type Memory, type MemoryInput } from "./agent";

const example = {
  json: JSON.stringify([{category:"workflow",title:"开场",content:"先呈现使用场景",pinned:false}],null,2),
  markdown: "## 节奏\n先给出画面，再补充说明。\n\n- 避免夸张承诺\n- 保留环境声",
};
const sources:Record<string,string> = {user_manual:"人工", imported:"导入", agent_proposed:"对话", gate_feedback:"门禁"};
const groups = [["proposed","待采纳提议"],["active","生效中"],["archived","已归档"]] as const;
const empty: MemoryInput = {title:"",content:"",category:"preference",pinned:false};
type Props = {
  api:AgentApi; items:Memory[]; writable:boolean; busy:boolean;
  change:(action:()=>Promise<unknown>)=>Promise<boolean>;
};

export function MemoryPanel({api,items,writable,busy,change}:Props) {
  const [modal,show] = useState<"add"|"edit"|"import">();
  const [id,setId] = useState("");
  const [draft,setDraft] = useState<MemoryInput>(empty);
  const [text,setText] = useState("");
  const [format,setFormat] = useState<ImportFormat>("json");
  const [notice,setNotice] = useState<{message:string; ids:string[]}>();
  const [error,setError] = useState("");
  function open(row?:Memory) {
    setError("");
    setId(row?.id ?? "");
    setDraft(row ? {title:row.title,category:row.category,content:row.content,pinned:row.pinned} : empty);
    show(row?"edit":"add");
  }
  async function submit() {
    setError("");
    const ok = await change(async()=>{
      if (modal==="import") {
        const preview = await api.import(format,text);
        setNotice({message:preview.items.length+" 条已导入，跳过 "+preview.skipped+" 条重复记忆",
          ids:preview.items.map(m=>m.id)});
      } else if (modal==="edit") await api.edit(id,draft);
      else await api.add(draft);
      show(undefined);
    });
    if (!ok) setError("操作未完成，请检查格式、字段和长度，移除敏感信息后重试。");
  }
  return <>
    {writable && <div className="ag-controls">
      <Button disabled={busy} onClick={()=>open()}>＋ 新增记忆</Button>
      <Button disabled={busy} onClick={()=>{setText("");setError("");show("import");}}>批量导入</Button>
    </div>}
    <div className="ag-scroll ag-memories">
      {notice && (!notice.ids.length || items.some(m=>m.status==="proposed" && notice.ids.includes(m.id))) &&
        <button className="ag-notice" onClick={()=>setNotice(undefined)}>{notice.message} ×</button>}
      {groups.map(([state,label])=>{
        const rows=items.filter(r=>r.status===state);
        const review=rows.slice(0,50);
        return <section key={state} data-memory={state}>
          <h3>{label} <span>{rows.length}</span></h3>
          {state==="proposed" && !!review.length && writable &&
            <div className="ag-batch">
              <button disabled={busy} onClick={()=>change(()=>api.batch(review,"active"))}>
                {rows.length>50 ? "采纳前 50 条" : "全部采纳"}（{review.length}）</button>
              <Popconfirm title={"将这 "+review.length+" 条提议归档？"} okText="归档" cancelText="取消"
                onConfirm={()=>change(()=>api.batch(review,"archived"))}>
                <button disabled={busy}>批量忽略</button></Popconfirm>
            </div>}
          {!rows.length && <p className="ag-muted">{state==="active"?"采纳后，新对话也会使用这些记忆。":"暂无记录"}</p>}
          {rows.map(row=><article className="ag-memory" key={row.id}>
            <small>{row.pinned && <b>已置顶 · </b>}{categories[row.category]} · {sources[row.source]}</small>
            <strong>{row.title}</strong>
            {row.title!==row.content && <p>{row.content}</p>}
            {writable && <div className="ag-row">
              {state!=="active" && <button disabled={busy} onClick={()=>change(()=>state==="proposed"?api.batch([row],"active"):api.edit(row.id,{status:"active"}))}>
                {state==="archived"?"恢复生效":"采纳"}</button>}
              {state==="active" && <button disabled={busy} onClick={()=>change(()=>api.edit(row.id,{pinned:!row.pinned}))}>
                {row.pinned?"取消置顶":"置顶"}</button>}
              <button disabled={busy} onClick={()=>open(row)}>编辑</button>
              {state!=="archived" && <button disabled={busy} onClick={()=>change(()=>state==="proposed"?api.batch([row],"archived"):api.edit(row.id,{status:"archived"}))}>
                {state==="active"?"归档":"忽略"}</button>}
              {state==="archived" && <Popconfirm title="永久删除这条记忆？" okText="删除" cancelText="取消"
                onConfirm={()=>change(()=>api.remove(row.id))}><button disabled={busy}>删除</button></Popconfirm>}
            </div>}
          </article>)}
        </section>;
      })}
    </div>
    {writable && <Modal open={!!modal} width={570} title={modal==="import"?"批量导入长期记忆":modal==="edit"?"编辑记忆":"新增长期记忆"}
      onCancel={()=>{if(!busy)show(undefined);}} onOk={submit} confirmLoading={busy}
      okButtonProps={{disabled:modal==="import"?!text.trim():!draft.title.trim()||!draft.content.trim()}}
      okText={modal==="import"?"导入为待采纳提议":modal==="edit"?"保存修改":"确认新增并生效"} cancelText="取消">
      <div className="ag-form">
        {modal==="import"?<>
          <p>支持粘贴 DeepSeek 等外部助手整理的要点。每次最多 50 条，提交后需人工采纳。请移除凭据和私密信息。</p>
          <div className="ag-row">
            <select aria-label="导入格式" value={format} onChange={e=>{setFormat(e.target.value as ImportFormat);setError("");}}>
              <option value="json">JSON 数组</option><option value="markdown">Markdown / 纯文本</option>
            </select>
            <input type="file" key={format} aria-label="选择记忆文件" accept={format==="json"?".json":".md,.txt"}
              onChange={async e=>{
                const file=e.target.files?.[0];
                if(!file)return;
                try {
                  if(file.size>(format==="markdown"?32768:1024*1024)) throw Error("文件过大，请拆分后导入");
                  setText((await file.text()).replace(/^\uFEFF/,"")); setError("");
                } catch { setText("");setError("无法读取文件或内容过大，请拆分后重试"); }
              }}/>
          </div>
          <details><summary>查看格式示例</summary><pre>{example[format]}</pre></details>
          <Input.TextArea aria-label="导入内容" rows={9} placeholder={example[format]} value={text}
            onChange={e=>{setText(e.target.value);setError("");}}/>
        </>:<>
          <label>分类<select value={draft.category} onChange={e=>setDraft({...draft,category:e.target.value as Memory["category"]})}>
            {Object.entries(categories).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label>
          <label>标题<Input maxLength={120} value={draft.title} onChange={e=>setDraft({...draft,title:e.target.value})}/></label>
          <label>内容<Input.TextArea rows={5} maxLength={2000} value={draft.content} onChange={e=>setDraft({...draft,content:e.target.value})}/></label>
          <label><input type="checkbox" checked={draft.pinned} onChange={e=>setDraft({...draft,pinned:e.target.checked})}/> 置顶，优先载入上下文</label>
        </>}
        {error && <span role="alert">{error}</span>}
      </div>
    </Modal>}
  </>;
}

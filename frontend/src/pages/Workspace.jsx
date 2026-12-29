import { useEffect, useState, useCallback } from "react";
import { RefreshCw, UserRound, Ticket, Clock3, CheckCircle2, Search, Plus, ShieldCheck, Activity } from "lucide-react";
import { getDashboardSummary, getQueueReport, getTickets, updateTicket, getHistory, deleteTicket, restoreTicket, purgeTicket,
  getAgents, getNotifications, createAgent, getTeam, getSettings, saveSettings, changePassword, errorMessage, getGoogleStatus, googleLink } from "../services/api";
import GoogleSignIn from "../GoogleSignIn";
import { ResponsiveContainer, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip } from "recharts";

export const QUEUES = ["Technical Support","Product Support","Customer Service","IT Support","Billing and Payments","Returns and Exchanges"];
const STATUSES = ["Open","In Progress","Pending","Resolved","Closed"];
const PRIORITIES = ["Low","Medium","High","Urgent"];
const date = value => value ? new Date(/Z$|[+-]\d\d:\d\d$/.test(value) ? value : value.replace(" ","T")+"Z").toLocaleString("en-IN") : "—";
const pct = value => value == null ? "—" : (value*100).toFixed(1)+"%";
function Heading({title,description,onRefresh}) {
  return <div className="dashboard-heading"><div><h2>{title}</h2><p>{description}</p></div>
    {onRefresh && <button className="refresh-button" onClick={onRefresh}><RefreshCw size={15}/> Refresh</button>}</div>;
}
function Notice({error,loading}) {
  return <>{error && <div className="dashboard-error" role="alert">{error}</div>}{loading && <div className="dashboard-loading"><RefreshCw size={17} className="spin"/> Loading…</div>}</>;
}
function Empty({text="No records yet."}) {return <div className="empty-state">{text}</div>;}
function Status({value}) {return <span className={"ticket-status status-"+value.toLowerCase().replaceAll(" ","-")}>{value}</span>;}

export function PersonalDashboard({user,onNavigate}) {
  const [data,setData]=useState(null), [tickets,setTickets]=useState([]), [error,setError]=useState(""), [loading,setLoading]=useState(true);
  const load=useCallback(async()=>{
    setLoading(true);setError("");
    try {
      const params=user.role==="agent"?{mine:true}:{};
      const [summary,list]=await Promise.all([getDashboardSummary(params),getTickets({...params,limit:5})]);
      setData(summary);setTickets(list.tickets);
    }catch(e){setError(errorMessage(e));}finally{setLoading(false);}
  },[user.role]);
  useEffect(()=>{load();},[load]);
  const s=data?.summary||{};
  return <div className="dashboard">
    <Heading title={user.role==="customer"?"My support dashboard":"My workspace"} description={user.role==="agent"?"Assigned tickets and workload for "+user.queue:"Track your own support requests and their progress."} onRefresh={load}/>
    <Notice error={error} loading={loading}/>
    <div className="metric-grid">
      {[["Total tickets",s.total_tickets,Ticket],["Open",s.open_tickets,Clock3],["In progress",s.in_progress,Activity],["Resolved / closed",(s.resolved||0)+(s.closed||0),CheckCircle2]].map(([label,value,Icon])=>
        <div className="metric-card" key={label}><div className="metric-top"><span>{label}</span><div className="metric-icon"><Icon size={19}/></div></div><strong className="metric-value">{data?value??0:"—"}</strong></div>)}
    </div>
    <section className="content-card workspace-card"><div className="card-heading"><h3>Recent tickets</h3><button className="refresh-button" onClick={()=>onNavigate("My Tickets")}>View all</button></div>
      {tickets.length?<div className="table-scroll"><table className="ticket-table"><thead><tr><th>Ticket</th><th>Subject</th><th>Queue</th><th>Status</th></tr></thead><tbody>{tickets.map(t=><tr key={t.id}><td>{t.ticket_number}</td><td>{t.subject}</td><td>{t.assigned_queue}</td><td><Status value={t.status}/></td></tr>)}</tbody></table></div>:<Empty text="No tickets to show."/>}
      {user.role==="customer"&&<button className="primary-action" onClick={()=>onNavigate("Submit Ticket")}><Plus size={16}/> Submit a ticket</button>}
    </section>
  </div>;
}

export function TicketWorkspace({user,mine=false,initialSearch=""}) {
  const [rows,setRows]=useState([]),[total,setTotal]=useState(0),[loading,setLoading]=useState(true),[error,setError]=useState("");
  const [search,setSearch]=useState(initialSearch),[status,setStatus]=useState(""),[queue,setQueue]=useState(""),[offset,setOffset]=useState(0);
  const [selected,setSelected]=useState(null),[events,setEvents]=useState([]),[agents,setAgents]=useState([]),[saving,setSaving]=useState(false),[message,setMessage]=useState("");
  const [deleted,setDeleted]=useState(false),[listMessage,setListMessage]=useState("");
  const limit=25;
  const load=useCallback(async()=>{
    setLoading(true);setError("");
    try{const result=await getTickets({mine,status:status||undefined,queue:queue||undefined,search:search||undefined,limit,offset,deleted});
      setRows(result.tickets);setTotal(result.count);
    }catch(e){setError(errorMessage(e));}finally{setLoading(false);}
  },[mine,status,queue,search,offset,deleted]);
  useEffect(()=>{load();},[load]);
  useEffect(()=>{if(user.role==="manager")getAgents().then(r=>setAgents(r.agents)).catch(e=>setError(errorMessage(e)));},[user.role]);
  async function open(t){setSelected(t);setEvents([]);setMessage("");try{setEvents((await getHistory(t.id)).events);}catch(e){setError(errorMessage(e));}}
  async function edit(data){setSaving(true);setError("");setMessage("");try{
    const updated=await updateTicket(selected.id,data);setSelected(updated);setEvents((await getHistory(updated.id)).events);
    setMessage("Ticket updated");await load();
  }catch(e){setError(errorMessage(e));}finally{setSaving(false);}}
  async function changeDeletion(){
    if (!selected || saving) return;
    const restoring=Boolean(selected.deleted_at);
    if (!window.confirm(restoring ? "Restore "+selected.ticket_number+" to active tickets?" : "Move "+selected.ticket_number+" to Deleted Tickets? You can restore it later.")) return;
    setSaving(true);setError("");setListMessage("");
    try {
      await (restoring ? restoreTicket(selected.id) : deleteTicket(selected.id));
      setSelected(null);setEvents([]);setListMessage(restoring?"Ticket restored.":"Ticket moved to Deleted Tickets.");
      if(offset>0 && rows.length===1)setOffset(Math.max(0,offset-limit));else await load();
    } catch(e){setError(errorMessage(e));}finally{setSaving(false);}
  }
  async function permanentlyDelete(){
    if (!selected?.deleted_at || saving) return;
    const confirmation=window.prompt("Permanently delete "+selected.ticket_number+" and its entire history? This cannot be undone. Type the ticket number exactly to confirm.");
    if (confirmation===null) return;
    if (confirmation!==selected.ticket_number){setError("Ticket number did not match. Nothing was deleted.");return;}
    setSaving(true);setError("");setListMessage("");
    try {
      await purgeTicket(selected.id,confirmation);
      setSelected(null);setEvents([]);setListMessage("Ticket permanently deleted.");
      if(offset>0 && rows.length===1)setOffset(Math.max(0,offset-limit));else await load();
    } catch(e){setError(errorMessage(e));}finally{setSaving(false);}
  }
  const canUpdate=selected&&!selected.deleted_at&&(user.role==="manager"||(user.role==="agent"&&selected.agent_id===user.id));
  return <div className="all-tickets-page">
    <Heading title={mine||user.role==="customer"?"My Tickets":user.role==="agent"?"Available & assigned tickets":"All Tickets"}
      description={user.role==="customer"?"Your requests, AI routing and status history.":user.role==="agent"?"Claim available tickets in your queue and update your assigned work.":"Manage support requests and human review."} onRefresh={load}/>
    <section className="content-card workspace-card">
      {user.role==="manager"&&<div className="ticket-filters">
        <button className="refresh-button" disabled={!deleted||saving} onClick={()=>{setDeleted(false);setOffset(0);setSelected(null);setListMessage("");}}>Active tickets</button>
        <button className="refresh-button" disabled={deleted||saving} onClick={()=>{setDeleted(true);setOffset(0);setSelected(null);setListMessage("");}}>Deleted tickets</button>
      </div>}
      {listMessage&&<p className="workspace-success" role="status">{listMessage}</p>}
      <div className="ticket-filters"><div className="ticket-search"><Search size={17}/><input aria-label="Search ticket ID or subject" value={search} placeholder="Search ticket ID or subject" onChange={e=>{setSearch(e.target.value);setOffset(0);}}/></div>
        <select aria-label="Filter status" value={status} onChange={e=>{setStatus(e.target.value);setOffset(0);}}><option value="">All statuses</option>{STATUSES.map(s=><option key={s}>{s}</option>)}</select>
        <select aria-label="Filter queue" value={queue} onChange={e=>{setQueue(e.target.value);setOffset(0);}}><option value="">All queues</option>{[...QUEUES,"Manual Review"].map(q=><option key={q}>{q}</option>)}</select>
      </div>
      <Notice error={error} loading={loading}/>
      <div className="table-scroll"><table className="ticket-table"><thead><tr><th>Ticket</th><th>Subject</th><th>Queue</th><th>Priority</th><th>Status</th><th>Confidence</th><th>Details</th></tr></thead>
        <tbody>{rows.map(t=><tr key={t.id}><td className="ticket-number">{t.ticket_number}</td><td><strong>{t.subject}</strong></td><td>{t.assigned_queue}</td><td>{t.priority}</td><td><Status value={t.status}/></td><td>{pct(t.confidence)}</td><td><button className="ticket-details-button" onClick={()=>open(t)}>View</button></td></tr>)}</tbody></table></div>
      {!loading&&!rows.length&&<Empty text="No matching tickets."/>}
      <div className="workspace-pagination"><span>{total?offset+1:0}–{Math.min(offset+limit,total)} of {total}</span>
        <button className="refresh-button" disabled={offset===0} onClick={()=>setOffset(Math.max(0,offset-limit))}>Previous</button><button className="refresh-button" disabled={offset+limit>=total} onClick={()=>setOffset(offset+limit)}>Next</button></div>
      {selected&&<div className="ticket-detail-panel">
        <div className="card-heading"><div><h3>{selected.ticket_number} — {selected.subject}</h3><p>{date(selected.created_at)}</p></div><button className="ticket-details-button" onClick={()=>setSelected(null)}>Close</button></div>
        <div className="ticket-description"><b>Description</b><p>{selected.description}</p></div>
        <div className="ticket-detail-grid"><div><span><b>AI prediction</b>{selected.predicted_queue} ({pct(selected.confidence)})</span></div>
          <div><span><b>Assigned queue</b>{selected.assigned_queue}</span></div><div><span><b>Agent</b>{selected.assigned_agent||"Unassigned"}</span></div>
          <div><span><b>Status</b>{selected.status}</span></div><div><span><b>Manual review</b>{selected.needs_review?"Required":"No"}</span></div><div><span><b>Updated</b>{date(selected.updated_at)}</span></div></div>
        {user.role!=="customer"&&<p className="workspace-muted">Customer: {selected.customer_name} · {selected.customer_email}</p>}
        {user.role==="agent"&&!selected.agent_id&&!["Resolved","Closed"].includes(selected.status)&&<button disabled={saving} className="primary-action" onClick={()=>edit({claim:true,status:"In Progress"})}>Claim ticket</button>}
        {canUpdate&&<div className="workspace-edit-grid">
          <label>Status<select disabled={saving} value={selected.status} onChange={e=>edit({status:e.target.value})}>{STATUSES.map(s=><option key={s}>{s}</option>)}</select></label>
          {user.role==="manager"&&<><label>Priority<select disabled={saving} value={selected.priority} onChange={e=>edit({priority:e.target.value})}>{PRIORITIES.map(p=><option key={p}>{p}</option>)}</select></label>
            <label>Correct / assign queue<select disabled={saving} value={selected.assigned_queue} onChange={e=>edit({assigned_queue:e.target.value})}>{[...QUEUES,"Manual Review"].map(q=><option key={q}>{q}</option>)}</select></label>
            <label>Assign agent<select disabled={saving} value={selected.agent_id||""} onChange={e=>edit(e.target.value?{agent_id:Number(e.target.value)}:{unassign:true})}><option value="">Unassigned</option>{agents.filter(a=>a.queue===selected.assigned_queue).map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label></>}
        </div>}
        {user.role==="manager"&&<div className="ticket-filters">
          {selected.deleted_at?<><span className="workspace-muted">Deleted {date(selected.deleted_at)}</span><button className="refresh-button" disabled={saving} onClick={changeDeletion}>Restore ticket</button><button className="refresh-button ticket-delete-action" disabled={saving} onClick={permanentlyDelete}>Delete permanently</button></>:<button className="refresh-button ticket-delete-action" disabled={saving} onClick={changeDeletion}>Delete ticket</button>}
        </div>}
        {message&&<p className="workspace-success" role="status">{message}</p>}
        <h3 className="history-heading">Ticket history</h3>{events.length?events.map(ev=><div className="history-row" key={ev.id}><strong>{ev.detail}</strong><span>{ev.actor} · {date(ev.created_at)}</span></div>):<Empty text="No recorded events for this ticket."/>}
      </div>}
    </section>
  </div>;
}

export function TeamPerformance() {
  const [agents,setAgents]=useState([]),[loading,setLoading]=useState(true),[error,setError]=useState("");
  async function load(){setLoading(true);setError("");try{setAgents((await getTeam()).agents);}catch(e){setError(errorMessage(e));}finally{setLoading(false);}}
  useEffect(()=>{load();},[]);
  return <div><Heading title="Team Performance" description="Workload and completion by agent." onRefresh={load}/><section className="content-card workspace-card"><Notice error={error} loading={loading}/>
    <div className="table-scroll"><table className="ticket-table"><thead><tr><th>Agent</th><th>Queue</th><th>Assigned</th><th>Active</th><th>Resolved / closed</th></tr></thead><tbody>{agents.map(a=><tr key={a.id}><td>{a.name}</td><td>{a.queue}</td><td>{a.total}</td><td>{a.active}</td><td>{a.resolved}</td></tr>)}</tbody></table></div>{!loading&&!agents.length&&<Empty text="Create agent accounts from Settings to begin tracking workload."/>}</section></div>;
}
export function Reports() {
  const [summary,setSummary]=useState(null),[queues,setQueues]=useState([]),[error,setError]=useState(""),[loading,setLoading]=useState(true);
  async function load(){setLoading(true);setError("");try{const [s,q]=await Promise.all([getDashboardSummary(),getQueueReport()]);setSummary(s);setQueues(q.queues);}catch(e){setError(errorMessage(e));}finally{setLoading(false);}}
  useEffect(()=>{load();},[]);
  return <div><Heading title="Reports & Analytics" description="Ticket volume, queue workload and resolution time." onRefresh={load}/><Notice error={error} loading={loading}/>
    <div className="metric-grid"><div className="metric-card"><span>Total tickets</span><strong className="metric-value">{summary?.summary.total_tickets??"—"}</strong></div><div className="metric-card"><span>Average resolution hours</span><strong className="metric-value">{summary?.average_resolution_hours??"—"}</strong></div><div className="metric-card"><span>Manual review</span><strong className="metric-value">{summary?.summary.needs_review??"—"}</strong></div></div>
    <section className="content-card workspace-card"><h3>Daily volume — last seven days</h3><div style={{height:240,width:"100%"}}><ResponsiveContainer><BarChart data={summary?.daily_volume||[]}><CartesianGrid strokeDasharray="3 3"/><XAxis dataKey="date"/><YAxis allowDecimals={false}/><Tooltip/><Bar dataKey="ticket_count" fill="#4e6fc6" radius={[5,5,0,0]}/></BarChart></ResponsiveContainer></div></section>
    <section className="content-card workspace-card"><h3>Queue analysis</h3><div className="table-scroll"><table className="ticket-table"><thead><tr><th>Queue</th><th>Total</th><th>Open</th><th>In progress</th><th>Resolved</th><th>Average AI confidence</th></tr></thead><tbody>{queues.map(q=><tr key={q.queue}><td>{q.queue}</td><td>{q.total_tickets}</td><td>{q.open_tickets}</td><td>{q.in_progress}</td><td>{q.resolved}</td><td>{pct(q.average_ai_confidence)}</td></tr>)}</tbody></table></div>{!queues.length&&!loading&&<Empty/>}</section>
  </div>;
}

export function AccountSettings({onLogout}) {
  const [old,setOld]=useState(""),[next,setNext]=useState(""),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const [google,setGoogle]=useState(null);
  useEffect(()=>{getGoogleStatus().then(setGoogle).catch(()=>setGoogle(null));},[]);
  async function link(credential){await googleLink(credential);setGoogle(await getGoogleStatus());}
  async function submit(e){e.preventDefault();setBusy(true);setError("");try{await changePassword({old_password:old,new_password:next});onLogout();}catch(e){setError(errorMessage(e));}finally{setBusy(false);}}
  return <section className="content-card workspace-card"><h3>Account security</h3>{google?.google_only?<p className="workspace-muted">Your account uses Google sign-in. Manage your password through Google.</p>:<><h3>Change password</h3><p className="workspace-muted">Changing your password ends all active sessions.</p><form className="workspace-form" onSubmit={submit}><label>Current password<input type="password" autoComplete="current-password" required value={old} onChange={e=>setOld(e.target.value)}/></label><label>New password<input type="password" autoComplete="new-password" required minLength={12} maxLength={128} value={next} onChange={e=>setNext(e.target.value)}/></label><button disabled={busy} className="primary-action">Change password</button></form><Notice error={error}/></>}{google?.enabled&&<div className="google-link"><h3>Google account</h3>{google.linked?<p className="workspace-success">Google account connected.</p>:<><p className="workspace-muted">Link the Google account with your existing customer email.</p><GoogleSignIn onCredential={link} label="Link Google account"/></>}</div>}</section>;
}
export function Settings({onLogout}) {
  const [threshold,setThreshold]=useState(""),[error,setError]=useState(""),[notice,setNotice]=useState(""),[agent,setAgent]=useState({name:"",email:"",password:"",queue:QUEUES[0]}),[agents,setAgents]=useState([]),[busy,setBusy]=useState(false);
  async function load(){try{const [s,a]=await Promise.all([getSettings(),getAgents()]);setThreshold(String(s.confidence_threshold));setAgents(a.agents);}catch(e){setError(errorMessage(e));}}
  useEffect(()=>{load();},[]);
  async function save(e){e.preventDefault();setBusy(true);setError("");setNotice("");try{await saveSettings({confidence_threshold:Number(threshold)});setNotice("Routing threshold saved for future tickets.");}catch(e){setError(errorMessage(e));}finally{setBusy(false);}}
  async function add(e){e.preventDefault();setBusy(true);setError("");setNotice("");try{await createAgent(agent);setAgent({name:"",email:"",password:"",queue:QUEUES[0]});setNotice("Agent created. Provide their initial password privately.");await load();}catch(e){setError(errorMessage(e));}finally{setBusy(false);}}
  return <div><Heading title="Settings" description="Manage AI routing and support team accounts."/><Notice error={error}/>{notice&&<p className="workspace-success" role="status">{notice}</p>}
    <section className="content-card workspace-card"><h3><ShieldCheck size={18}/> Routing confidence</h3><p className="workspace-muted">Tickets below the threshold are sent to Manual Review. This does not retrain the model.</p><form className="workspace-form" onSubmit={save}><label>Confidence threshold (0–1)<input required type="number" min="0" max="1" step="0.01" value={threshold} onChange={e=>setThreshold(e.target.value)}/></label><button className="primary-action" disabled={busy||threshold===""}>Save threshold</button></form></section>
    <section className="content-card workspace-card"><h3><UserRound size={18}/> Create agent account</h3><form className="workspace-form" onSubmit={add}>
      <label>Agent name<input required minLength={2} value={agent.name} onChange={e=>setAgent({...agent,name:e.target.value})}/></label>
      <label>Agent email<input required type="email" value={agent.email} onChange={e=>setAgent({...agent,email:e.target.value})}/></label>
      <label>Initial password<input required minLength={12} maxLength={128} type="password" autoComplete="new-password" value={agent.password} onChange={e=>setAgent({...agent,password:e.target.value})}/></label>
      <label>Support queue<select value={agent.queue} onChange={e=>setAgent({...agent,queue:e.target.value})}>{QUEUES.map(q=><option key={q}>{q}</option>)}</select></label><button disabled={busy} className="primary-action">Create agent</button></form>
      <div className="table-scroll"><table className="ticket-table"><thead><tr><th>Name</th><th>Email</th><th>Queue</th></tr></thead><tbody>{agents.map(a=><tr key={a.id}><td>{a.name}</td><td>{a.email}</td><td>{a.queue}</td></tr>)}</tbody></table></div></section>
    <AccountSettings onLogout={onLogout}/>
  </div>;
}

export function Notifications(){
  const [items,setItems]=useState([]),[error,setError]=useState(""),[loading,setLoading]=useState(true);
  async function load(){setLoading(true);setError("");try{setItems((await getNotifications()).notifications);}catch(e){setError(errorMessage(e));}finally{setLoading(false);}}
  useEffect(()=>{load();},[]);
  return <div><Heading title="Recent activity" description="Latest updates to tickets you can access." onRefresh={load}/><section className="content-card workspace-card"><Notice error={error} loading={loading}/>
    {items.map(item=><div className="history-row" key={item.id}><strong>{item.ticket_number} — {item.detail}</strong><span>{date(item.created_at)}</span></div>)}{!loading&&!items.length&&<Empty text="No recent activity."/>}</section></div>;
}

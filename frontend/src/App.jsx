import { useEffect, useState } from "react";
import { LayoutDashboard, Ticket, Users, Settings as SettingsIcon, ChartNoAxesCombined, Inbox, PlusCircle, Search, Menu, X, Headset, LogOut, UserRound, ShieldCheck, Bell } from "lucide-react";
import ManagerDashboard from "./pages/ManagerDashboard";
import SubmitTicket from "./pages/SubmitTicket";
import { PersonalDashboard, TicketWorkspace, TeamPerformance, Reports, Settings, AccountSettings, Notifications } from "./pages/Workspace";
import { login, register, getMe, logout, errorMessage, getHealth, getGoogleConfig, googleLogin } from "./services/api";
import GoogleSignIn from "./GoogleSignIn";
import "./App.css";

const navigation = {
  manager: [["Overview",LayoutDashboard],["All Tickets",Ticket],["Team Performance",Users],["Reports & Analytics",ChartNoAxesCombined],["Settings",SettingsIcon]],
  agent: [["My Workspace",LayoutDashboard],["My Tickets",Inbox],["All Tickets",Ticket],["Account",UserRound]],
  customer: [["My Dashboard",LayoutDashboard],["My Tickets",Ticket],["Submit Ticket",PlusCircle],["Account",UserRound]],
};
function Auth({onAuth}) {
  const [signup,setSignup]=useState(false),[form,setForm]=useState({name:"",email:"",password:""}),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const [health,setHealth]=useState("Connecting to API…");
  const [googleEnabled,setGoogleEnabled]=useState(false);
  useEffect(()=>{getGoogleConfig().then(r=>setGoogleEnabled(r.enabled)).catch(()=>setGoogleEnabled(false));},[]);
  async function googleAuth(credential){const data=await googleLogin(credential);sessionStorage.setItem("ticketrouter_session",data.token);onAuth(data.user);}
  useEffect(()=>{getHealth().then(r=>setHealth(r.api_version===2?"AI service ready":"Backend requires v2 deployment")).catch(()=>setHealth("API unavailable — retry shortly"));},[]);
  async function submit(e){e.preventDefault();setError("");setBusy(true);try{const data=await (signup?register(form):login({email:form.email,password:form.password}));sessionStorage.setItem("ticketrouter_session",data.token);onAuth(data.user);}catch(e){setError(errorMessage(e));}finally{setBusy(false);}}
  return <main className="auth-layout"><div className="auth-intro"><div className="brand"><div className="brand-icon"><Headset size={26}/></div><div><h2>TicketRouter</h2><span>INTELLIGENT SUPPORT</span></div></div><h1>Get support to the right team.</h1><p>Submit a request, track progress and manage support tickets with AI-powered routing.</p><div className="auth-status"><ShieldCheck size={18}/>{health}</div></div>
    <section className="auth-card"><h2>{signup?"Create customer account":"Sign in"}</h2><p>{signup?"Create an account to track only your own requests.":"Use your customer, agent or manager account."}</p>
      {error&&<div className="dashboard-error" role="alert">{error}</div>}
      <form className="workspace-form" onSubmit={submit}>
        {signup&&<label>Full name<input required minLength={2} maxLength={100} autoComplete="name" value={form.name} onChange={e=>setForm({...form,name:e.target.value})}/></label>}
        <label>Email<input required type="email" autoComplete="username" value={form.email} onChange={e=>setForm({...form,email:e.target.value})}/></label>
        <label>Password<input required type="password" autoComplete={signup?"new-password":"current-password"} minLength={signup?12:1} maxLength={128} value={form.password} onChange={e=>setForm({...form,password:e.target.value})}/></label>
        <button className="primary-action" disabled={busy}>{busy?"Please wait…":signup?"Create account":"Sign in"}</button>
      </form>{googleEnabled&&<><div className="auth-divider"><span>or</span></div><GoogleSignIn onCredential={googleAuth}/><p className="workspace-muted">Google sign-in is for customer accounts only.</p></>}<button className="text-action" onClick={()=>{setSignup(!signup);setError("");}}>{signup?"Already registered? Sign in":"New customer? Create an account"}</button>
      <p className="auth-note">College project demonstration. Use fictional ticket details. Staff accounts are managed by the administrator.</p>
    </section>
  </main>;
}
function App(){
  const [user,setUser]=useState(null),[checking,setChecking]=useState(!!sessionStorage.getItem("ticketrouter_session")),[activePage,setActivePage]=useState(""),[sidebarOpen,setSidebarOpen]=useState(false),[search,setSearch]=useState(""),[searchTerm,setSearchTerm]=useState("");
  function authenticated(u){setUser(u);setActivePage(navigation[u.role][0][0]);setChecking(false);setSearch("");setSearchTerm("");}
  function clearSession(){sessionStorage.removeItem("ticketrouter_session");setUser(null);setChecking(false);}
  useEffect(()=>{const expired=()=>clearSession();window.addEventListener("ticketrouter-session-expired",expired);
    if(sessionStorage.getItem("ticketrouter_session"))getMe().then(authenticated).catch(clearSession);
    return()=>window.removeEventListener("ticketrouter-session-expired",expired);
  },[]);
  async function signOut(){try{await logout();}catch(e){console.warn(errorMessage(e));}finally{clearSession();}}
  function navigate(page){setActivePage(page);setSidebarOpen(false);setSearchTerm("");}
  function searchSubmit(e){e.preventDefault();setSearchTerm(search.trim());setActivePage(user.role==="customer"?"My Tickets":"All Tickets");}
  if(checking)return <main className="auth-layout"><div className="auth-card">Checking session…</div></main>;
  if(!user)return <Auth onAuth={authenticated}/>;
  const initials=user.name.split(/\s+/).slice(0,2).map(n=>n[0]).join("").toUpperCase();
  const role=user.role[0].toUpperCase()+user.role.slice(1);
  return <div className="app-layout">
    <aside className={"sidebar"+(sidebarOpen?" sidebar-open":"")}>
      <div className="brand"><div className="brand-icon"><Headset size={23}/></div><div><h2>TicketRouter</h2><span>INTELLIGENT SUPPORT</span></div><button className="mobile-close" aria-label="Close menu" onClick={()=>setSidebarOpen(false)}><X size={20}/></button></div>
      <div className="workspace-label">WORKSPACE</div><div className="role-selector"><strong>{role} workspace</strong><span className="workspace-muted">{user.queue||"Signed-in account"}</span></div>
      <div className="nav-label">MENU</div><nav className="sidebar-nav">{navigation[user.role].map(([label,Icon])=><button key={label} className={"nav-item"+(activePage===label?" active":"")} onClick={()=>navigate(label)}><Icon size={19}/><span>{label}</span></button>)}</nav>
      <div className="sidebar-bottom"><div className="profile"><div className="avatar">{initials}</div><div className="profile-info"><strong>{user.name}</strong><span>{role} account</span></div></div><button className="nav-item" onClick={signOut}><LogOut size={19}/>Sign out</button></div>
    </aside>
    {sidebarOpen&&<div className="sidebar-overlay" onClick={()=>setSidebarOpen(false)}/>}
    <main className="main-area"><header className="topbar"><div className="topbar-left"><button className="mobile-menu" aria-label="Open menu" onClick={()=>setSidebarOpen(true)}><Menu size={22}/></button><div><span className="breadcrumb">Workspace / {role}</span><h1>{activePage}</h1></div></div>
      <div className="topbar-actions"><form className="search-box" onSubmit={searchSubmit}><Search size={17}/><input aria-label="Search tickets" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search tickets…"/><button type="submit" className="text-action">Go</button></form><button className="notification-button" aria-label="Recent activity" title="Recent activity" onClick={()=>navigate("Recent Activity")}><Bell size={19}/></button><div className="topbar-avatar">{initials}</div></div></header>
      <section className="page-content"><div className="welcome-section"><div><h2>Welcome, {user.name}</h2><p>{role} dashboard</p></div><div className="date-display"><span>Today</span><strong>{new Date().toLocaleDateString("en-IN",{day:"numeric",month:"short",year:"numeric"})}</strong></div></div>
        {activePage==="Overview"&&<ManagerDashboard/>}
        {(activePage==="My Dashboard"||activePage==="My Workspace")&&<PersonalDashboard user={user} onNavigate={navigate}/>}
        {(activePage==="All Tickets"||activePage==="My Tickets")&&<TicketWorkspace key={activePage+searchTerm} user={user} mine={activePage==="My Tickets"} initialSearch={searchTerm}/>}
        {activePage==="Submit Ticket"&&<SubmitTicket user={user}/>}
        {activePage==="Team Performance"&&<TeamPerformance/>}
        {activePage==="Reports & Analytics"&&<Reports/>}
        {activePage==="Settings"&&<Settings onLogout={clearSession}/>}
        {activePage==="Recent Activity"&&<Notifications/>}
        {activePage==="Account"&&<AccountSettings onLogout={clearSession}/>}
      </section>
    </main>
  </div>;
}
export default App;

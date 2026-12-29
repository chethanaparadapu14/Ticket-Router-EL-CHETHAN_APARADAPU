import { useEffect, useRef, useState } from "react";
import { getGoogleChallenge, errorMessage } from "./services/api";

let scriptPromise;
function loadGoogle() {
  if (window.google?.accounts?.id) return Promise.resolve(window.google.accounts.id);
  if (!scriptPromise) {
    scriptPromise = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://accounts.google.com/gsi/client";
      script.async = true;
      script.defer = true;
      script.onload = () => window.google?.accounts?.id
        ? resolve(window.google.accounts.id) : reject(new Error("Google sign-in unavailable"));
      script.onerror = () => { script.remove(); reject(new Error("Google sign-in could not load")); };
      document.head.appendChild(script);
    }).catch(error => { scriptPromise = undefined; throw error; });
  }
  return scriptPromise;
}

export default function GoogleSignIn({onCredential, label="Continue with Google"}) {
  const button = useRef(null), callback = useRef(onCredential);
  const [error,setError] = useState(""), [attempt,setAttempt] = useState(0);
  useEffect(() => { callback.current=onCredential; }, [onCredential]);
  useEffect(() => {
    let active = true;
    const target = button.current;
    Promise.all([getGoogleChallenge(),loadGoogle()]).then(([challenge,gis]) => {
      if (!active) return;
      gis.initialize({client_id:challenge.client_id,nonce:challenge.nonce,
        auto_select:false, ux_mode:"popup", callback: async response => {
          if (!active || !response.credential) return;
          try { await callback.current(response.credential); }
          catch (err) { if (active) setError(errorMessage(err)); }
        }});
      target.replaceChildren();
      gis.renderButton(target,{theme:"outline",size:"large",text:"continue_with",shape:"rectangular",
        width:Math.max(180,Math.min(target.clientWidth||240,400))});
    }).catch(err=>{if(active)setError(errorMessage(err));});
    return ()=>{active=false;target?.replaceChildren();};
  },[attempt]);
  return <div className="google-option"><div ref={button} aria-label={label}/>{error&&
    <div className="google-error" role="alert">{error} <button className="text-action" onClick={()=>{setError("");setAttempt(n=>n+1);}}>Try again</button></div>}</div>;
}

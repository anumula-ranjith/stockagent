"use client";

import { useId, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Settings, X } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { PortfolioRow, WatchlistRow } from "@/lib/personal-types";
import styles from "../screener/screener.module.css";

type Action = "email" | "watchlist" | "portfolio";
type ResultSelection = {strategyId:string; revision:string; rows:{asof:string;ticker:string}[]};
const titles = {email:"Send email", watchlist:"Add to watchlist", portfolio:"Add to portfolio"} as const;

export function ResultActions({user,selection,defaultRecipient,disabled}:{
  user:string; selection:ResultSelection|null; defaultRecipient:string; disabled?:boolean;
}) {
  const titleId=useId();
  const dialog=useRef<HTMLDialogElement>(null);
  const [snapshot,setSnapshot]=useState<ResultSelection|null>(null);
  const [action,setAction]=useState<Action|null>(null);
  const [recipient,setRecipient]=useState("");
  const [destination,setDestination]=useState("");
  const [pending,setPending]=useState(false);
  const [message,setMessage]=useState("");
  const client=useQueryClient();
  const lists=useQuery({queryKey:["my-watchlists",user],enabled:action==="watchlist",
    queryFn:({signal})=>api<WatchlistRow[]>("/watchlists",{signal})});
  const portfolios=useQuery({queryKey:["my-portfolios",user],enabled:action==="portfolio",
    queryFn:({signal})=>api<PortfolioRow[]>("/portfolios",{signal})});
  const choices=action==="watchlist"?lists:portfolios;
  async function submit(event:FormEvent) {
    event.preventDefault();
    if(!snapshot||!action||pending)return;
    setPending(true);setMessage("");
    try {
      const path=`/strategies/${snapshot.strategyId}/actions`;
      const payload={action,revision:snapshot.revision,rows:snapshot.rows};
      if(action==="email"){
        const addresses=[...new Set(recipient.split(",").map(address=>address.trim().toLowerCase()).filter(Boolean))];
        if(!addresses.length){setMessage("Enter at least one email address.");return;}
        const sent:string[]=[], failed:string[]=[], errors=new Set<string>();
        for(const [index,address] of addresses.entries()){
          setMessage(`Sending email ${index+1} of ${addresses.length}…`);
          try{
            await api(path,{method:"POST",body:JSON.stringify({...payload,recipient:address})});
            sent.push(address);
          }catch(error){
            failed.push(address);
            errors.add(error instanceof Error?error.message:"Email could not be sent.");
          }
        }
        const summary=sent.length?`Sent ${snapshot.rows.length} selected ${snapshot.rows.length===1?"signal":"signals"} to ${sent.join(", ")}.`:"";
        if(failed.length){
          setRecipient(failed.join(", "));
          setMessage([summary,`Delivery unconfirmed for ${failed.join(", ")}.`,...errors].filter(Boolean).join(" "));
        }else{
          setAction(null);setMessage(summary);
        }
        return;
      }
      const response=await api<{message:string}>(path,{
        method:"POST",body:JSON.stringify({...payload,destination}),
      });
      if(action==="watchlist"){
        for(const key of ["my-watchlists","watchlist-detail","stock-memberships"])void client.invalidateQueries({queryKey:[key]});
      }
      if(action==="portfolio")void client.invalidateQueries({queryKey:["strategy-candidates",user,destination]});
      setAction(null);setMessage(response.message);
    } catch(error){setMessage(error instanceof Error?error.message:"The action failed.");}
    finally{setPending(false);}
  }
  return <>
    <Button type="button" variant="secondary" disabled={disabled||!selection?.rows.length} aria-haspopup="dialog"
      onClick={()=>{setSnapshot(selection);setAction(null);setMessage("");setRecipient(defaultRecipient);dialog.current?.showModal();}}>
      <Settings size={16}/> Settings
    </Button>
    <dialog ref={dialog} className={styles.exportDialog} aria-labelledby={titleId}
      onCancel={e=>{if(pending)e.preventDefault();}} onClose={()=>setAction(null)}>
      <div className={styles.dialogHeading}><h2 id={titleId}>Table settings</h2>
        <button type="button" className="icon-button" aria-label="Close table settings" disabled={pending} onClick={()=>dialog.current?.close()}><X size={18}/></button></div>
      <p>{snapshot?.rows.length} selected {snapshot?.rows.length===1?"signal":"signals"}</p>
      <div className={styles.resultTools}>{(Object.keys(titles) as Action[]).map(key=>
        <Button key={key} type="button" variant={action===key?"primary":"secondary"} aria-pressed={action===key}
          disabled={pending||!snapshot?.rows.length} onClick={()=>{setAction(key);setDestination("");setMessage("");}}>{titles[key]}</Button>)}</div>
      {action&&<form onSubmit={submit}>
        {action==="email"?<label className="field">Recipients<input type="email" multiple required placeholder="name@example.com, colleague@example.com"
          value={recipient} disabled={pending} onChange={e=>setRecipient(e.target.value)}/><small>Separate email addresses with commas. Each recipient gets a separate copy.</small></label>:
          <><label className="field">{action==="watchlist"?"Watchlist":"Portfolio"}<select required value={destination}
            disabled={pending} onChange={e=>setDestination(e.target.value)}><option value="">Choose a destination</option>
            {choices.data?.map(row=><option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
            {choices.isError&&<p role="alert">{choices.error.message}</p>}
            {choices.data?.length===0&&<Link href={action==="watchlist"?"/watchlist":"/portfolio"}>Create a {action}</Link>}
            {action==="portfolio"&&<p>Signals are saved as portfolio candidates for review.</p>}</>}
        <Button type="submit" disabled={pending||(action==="email"?!recipient.trim():!destination)}>{pending?"Working…":action==="email"?"Send now":"Add companies"}</Button>
      </form>}
      <div role="status" aria-live="polite">{message}</div>
    </dialog>
  </>;
}

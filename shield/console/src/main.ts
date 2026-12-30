import {Component, ChangeDetectorRef, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {DatePipe, JsonPipe} from '@angular/common';
import {bootstrapApplication} from '@angular/platform-browser';

interface Policy {
  id:string; version:number; service:string; action:string; label:string;
  check:{field:string; operator:string; value:unknown}; enabled:boolean; adjustable:boolean;
}
interface Draft {id:string;rule:Policy;reason:string;createdAt:string}
interface DraftResponse {draft:Draft|null;missing:string[]}
interface Revision {rule:Policy; reason:string; changedAt:string}
interface Service {service:string; issuedAt:string}
interface Result {incidentId:string; decision:string; evaluations:{rule_id:string;version:number;reason:string;result:string}[]}
interface Entry {service:string; recordedAt:string; context:{action:string; actor:string; company:string; facts:unknown}; result:Result}

@Component({
  selector:'shield-app', imports:[FormsModule,DatePipe,JsonPipe],templateUrl:'./app.html'
})
class App {
  cd=inject(ChangeDetectorRef);
  token=''; signed=false; busy=false; error=''; notice=''; tab=0;
  pages=['Rule library','Test a request','Decision log','Service keys','AI rule builder'];
  icons=['M3 5h18M3 12h18M3 19h18M8 3v4m8 3v4m-9 3v4','M9 3h6m-5 0v7L4 20q0 1 1 1h14q1 0 1-1l-6-10V3M8 14h8','M3 12a9 9 0 1 0 3-7L3 8m0-5v5h5m4-1v6l3 2','M12 11a5 5 0 1 0-2 2l3 3h3v3h3v2h3v-4L12 7','M12 2l3 7 7 3-7 3-3 7-3-7-7-3 7-3z'];
  rules:Policy[]=[]; services:Service[]=[]; events:Entry[]=[]; history:Revision[]=[];
  search=''; service=''; status=''; offset=0; draft?:Policy; reason=''; value=''; key=''; name='';
  target='it-support-service'; decision?:Result;
  input=JSON.stringify({company:'novalume',actor:'admin-1',action:'support.assign-technician',facts:{
    identity_verified:true,actor_active:true,company_matches_actor:true,record_in_company:true,
    roles:['company-admin'],ticket_status:'OPEN',technician_eligible_in_company:true}},null,2);
  manual=false;expression='';counterFilter='';seconds=600;chosen:string[]=[];
  togglePlugin(name:string){
    this.chosen=this.chosen.includes(name)?this.chosen.filter(n=>n!==name):[...this.chosen,name];
  }
  manualDraft(){this.run(async()=>{
    const counter=this.chosen.includes('request_count');
    const inputs=Object.fromEntries(this.chosen.map(k=>[k,this.capabilities[k]]));
    const value={inputs,expression:this.expression,windowSeconds:counter?this.seconds:0,countWhen:counter?this.counterFilter:''};
    const rule:Policy={id:'CEL-'+crypto.randomUUID(),version:0,service:this.destination,action:this.action,
      label:this.intent.slice(0,140),enabled:true,adjustable:false,check:{field:'deny',operator:'cel',value}};
    await this.showDraft(await this.api<DraftResponse>('drafts','POST',{rule,reason:this.intent}));
  })}
  pending:Draft[]=[]; capabilities:Record<string,string>={}; missing:string[]=[];
  destination='document-service'; action='documents.download'; intent='';
  get actions(){return [...new Set(this.rules.filter(r=>r.enabled && r.service===this.destination &&
    r.check.operator!=='cel' && !r.action.includes('*')).map(r=>r.action))].sort()}
  get plugins(){return Object.entries(this.capabilities)}
  async inventory(){
    this.capabilities={};this.missing=[];this.chosen=[];
    if(!this.actions.includes(this.action))this.action=this.actions[0]||'';
    this.capabilities=await this.api('capabilities/'+encodeURIComponent(this.destination));
  }
  selectService(service:string){this.run(async()=>{this.destination=service;await this.inventory()})}
  async showDraft(result:DraftResponse){
    this.missing=result.missing;
    this.pending=await this.api('drafts');
    if(result.draft)this.notice='Draft saved. Review the condition before approval.';
  }
  generate(){this.run(async()=>{
    this.missing=[];
    await this.showDraft(await this.api<DraftResponse>('drafts/groq','POST',{
      service:this.destination,action:this.action,intent:this.intent}));
  })}
  handle(d:Draft,approve:boolean){
    if(!confirm(approve?'Publish this exact version to the service?':'Discard this draft?'))return;
    this.run(async()=>{
      await this.api('drafts/'+d.id+(approve?'/approve':''),approve?'POST':'DELETE');
      this.pending=await this.api('drafts');this.rules=await this.api('rules');
      this.notice=approve?'Published. Clients apply this version on their next sync.':'Draft discarded.';
    })
  }
  get names(){return [...new Set(this.rules.map(r=>r.service).filter(x=>x!=='*'))].sort()}
  get count(){return this.rules.filter(r=>r.enabled).length}
  get visible(){return this.rules.filter(r=>(!this.service||r.service===this.service)
    && (!this.status||r.enabled===(this.status==='active'))
    && [r.id,r.label,r.action,r.service,r.check.field].join(' ').toLowerCase().includes(this.search.toLowerCase().trim()))}
  async api<T>(path:string,method='GET',body?:unknown):Promise<T>{
    const res=await fetch('/shield/v1/'+path,{method,cache:'no-store',redirect:'error',
      headers:{Authorization:'Bearer '+this.token,'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(res.status===401){this.token='';this.signed=false;this.key='';throw Error('Check the admin token and try again.')}
    if(!res.ok && res.headers.get('content-type')?.includes('application/json')){
      const failure=await res.json();if(failure.detail)throw Error(failure.detail);
    }
    if(res.status===409)throw Error('That name exists or the rule has changed. Refresh and try again.');
    if(!res.ok)throw Error('Request failed ('+res.status+'). Check the fields and value type.');
    const raw=await res.text(); return raw ? JSON.parse(raw) : undefined as T;
  }
  async run(job:()=>Promise<void>){
    if(this.busy)return;
    this.busy=true;this.error='';this.notice='';
    try{await job()}catch(e){this.error=e instanceof Error?e.message:'Unable to reach the host.'}
    finally{this.busy=false;this.cd.markForCheck()}
  }
  load(tab=0,offset=0){this.run(async()=>{
    this.key='';this.draft=undefined;this.decision=undefined;
    if(tab<=1||tab===4)this.rules=await this.api('rules');
    if(tab===4){await this.inventory();this.pending=await this.api('drafts')}
    if(tab===2)this.events=await this.api('events?offset='+offset);
    if(tab===3)this.services=await this.api('services');
    this.tab=tab;this.offset=offset;this.signed=true;
  })}
  edit(r?:Policy){this.run(async()=>{
    this.history=r?await this.api('rules/'+r.id):[];
    this.draft=structuredClone(r??{id:'',label:'',action:'',service:this.service,version:0,
      check:{operator:'eq',field:'',value:true},adjustable:false,enabled:true});
    this.value=JSON.stringify(this.draft.check.value,null,2);this.reason='';
  })}
  save(r:Policy){this.run(async()=>{
    try{r.check.value=JSON.parse(this.value)}catch{throw Error('Use a JSON value. Put text in double quotes.')}
    if(r.check.operator==='cel'){
      const response=await this.api<DraftResponse>('drafts','POST',{rule:r,reason:this.reason});
      if(response.missing.length)throw Error('Missing plugins: '+response.missing.join(', '));
      this.draft=undefined;this.tab=4;this.destination=r.service;this.action=r.action;
      await this.inventory();await this.showDraft(response);return;
    }
    if(!confirm('Publish '+r.id+' version '+(r.version+1)+'? Clients apply this change on their next sync.'))return;
    const saved=await this.api<Policy>('rules','POST',{rule:r,reason:this.reason});
    this.draft=undefined;this.search=this.status=this.service='';
    this.rules=await this.api('rules');this.notice=saved.id+' v'+saved.version+' published.';
  })}
  preview(){this.run(async()=>{
    this.decision=undefined;
    this.decision=await this.api('preview/'+encodeURIComponent(this.target),'POST',JSON.parse(this.input));
  })}
  issue(){this.run(async()=>{
    this.key=(await this.api<{token:string}>('services/'+encodeURIComponent(this.name),'POST')).token;
    this.name='';this.services=await this.api('services');
  })}
  revoke(name:string){if(confirm('Revoke '+name+'? Requests will stop until a new key is configured.'))this.run(async()=>{
    await this.api('services/'+name,'DELETE');this.key='';this.services=await this.api('services');
  })}
  download(entry:Entry){this.run(async()=>{
    const data=await this.api('events/'+entry.result.incidentId+'/messages');
    const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
    a.download=entry.result.incidentId+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
  })}
  logout(){location.reload()}
}
bootstrapApplication(App);


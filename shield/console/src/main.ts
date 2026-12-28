import {Component, ChangeDetectorRef, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {DatePipe, JsonPipe} from '@angular/common';
import {bootstrapApplication} from '@angular/platform-browser';

interface Policy {
  id:string; version:number; service:string; action:string; label:string;
  check:{field:string; operator:string; value:unknown}; enabled:boolean; adjustable:boolean;
}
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
  pages=['Rule library','Test a request','Decision log','Service keys'];
  icons=['M3 5h18M3 12h18M3 19h18M8 3v4m8 3v4m-9 3v4','M9 3h6m-5 0v7L4 20q0 1 1 1h14q1 0 1-1l-6-10V3M8 14h8','M3 12a9 9 0 1 0 3-7L3 8m0-5v5h5m4-1v6l3 2','M12 11a5 5 0 1 0-2 2l3 3h3v3h3v2h3v-4L12 7'];
  rules:Policy[]=[]; services:Service[]=[]; events:Entry[]=[]; history:Revision[]=[];
  search=''; service=''; status=''; offset=0; draft?:Policy; reason=''; value=''; key=''; name='';
  target='it-support-service'; decision?:Result;
  input=JSON.stringify({company:'novalume',actor:'admin-1',action:'support.assign-technician',facts:{
    identity_verified:true,actor_active:true,company_matches_actor:true,record_in_company:true,
    roles:['company-admin'],ticket_status:'OPEN',technician_eligible_in_company:true}},null,2);
  get names(){return [...new Set(this.rules.map(r=>r.service).filter(x=>x!=='*'))].sort()}
  get count(){return this.rules.filter(r=>r.enabled).length}
  get visible(){return this.rules.filter(r=>(!this.service||r.service===this.service)
    && (!this.status||r.enabled===(this.status==='active'))
    && [r.id,r.label,r.action,r.service,r.check.field].join(' ').toLowerCase().includes(this.search.toLowerCase().trim()))}
  async api<T>(path:string,method='GET',body?:unknown):Promise<T>{
    const res=await fetch('/shield/v1/'+path,{method,cache:'no-store',redirect:'error',
      headers:{Authorization:'Bearer '+this.token,'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(res.status===401){this.token='';this.signed=false;this.key='';throw Error('Check the admin token and try again.')}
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
    if(tab<=1)this.rules=await this.api('rules');
    if(tab===2)this.events=await this.api('events?offset='+offset);
    if(tab===3)this.services=await this.api('services');
    this.tab=tab;this.offset=offset;this.signed=true;
  })}
  edit(r?:Policy){this.run(async()=>{
    this.history=r?await this.api('rules/'+r.id):[];
    this.draft=structuredClone(r??{id:'',label:'',action:'',service:this.service,version:0,
      check:{operator:'eq',field:'',value:true},adjustable:false,enabled:true});
    this.value=JSON.stringify(this.draft.check.value);this.reason='';
  })}
  save(r:Policy){this.run(async()=>{
    try{r.check.value=JSON.parse(this.value)}catch{throw Error('Use a JSON value. Put text in double quotes.')}
    if(!confirm('Publish '+r.id+' version '+(r.version+1)+'? This affects new requests immediately.'))return;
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


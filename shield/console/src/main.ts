import {Component, ChangeDetectorRef, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {DatePipe, JsonPipe} from '@angular/common';
import {bootstrapApplication} from '@angular/platform-browser';
import {IncidentReport, CaseMessage, Investigation, Entry, Result} from './incident-report';
import {ServicesPage, DirectoryData, ServiceDetail} from './services-page';
import {OverviewPage, OverviewData, OverviewPeriod} from './overview-page';

interface Guard { expression:string; countWhen:string; windowSeconds:number; inputs:Record<string,string> }
interface Policy {
  id:string; version:number; service:string; action:string; label:string;
  check:{field:string; operator:string; value:unknown}; enabled:boolean; adjustable:boolean;
}
interface Draft {id:string;rule:Policy;reason:string;createdAt:string}
interface DraftResponse {draft:Draft|null;missing:string[]}
interface Revision {rule:Policy; reason:string; changedAt:string}
interface Service {service:string; issuedAt:string; connectedInstances:number}
@Component({
  selector:'shield-app', host:{'(window:resize)':'resize()'}, imports:[FormsModule,DatePipe,JsonPipe,IncidentReport,ServicesPage,OverviewPage],templateUrl:'./app.html'
})
class App {
  cd=inject(ChangeDetectorRef);
  token=''; signed=false; busy=false; error=''; notice=''; tab=0;
  pages=['Rule library','Test a request','Decision log','Services','AI rule builder','Service keys','Overview'];
  icons=['M3 5h18M3 12h18M3 19h18M8 3v4m8 3v4m-9 3v4','M9 3h6m-5 0v7L4 20q0 1 1 1h14q1 0 1-1l-6-10V3M8 14h8','M3 12a9 9 0 1 0 3-7L3 8m0-5v5h5m4-1v6l3 2','M12 11a5 5 0 1 0-2 2l3 3h3v3h3v2h3v-4L12 7','M12 2l3 7 7 3-7 3-3 7-3-7-7-3 7-3z'];
  menu=false;selected='';copied=false;
  readonly nav=[6,3,0,4,1,2];
  readonly example='Outside working hours, block confidential downloads after 50 confidential attempts per user in 10 minutes. Count confidential attempts at all hours.';
  readonly pluginHelp:Record<string,string>={
    confidential:'Checks whether the document is confidential',
    outside_hours:'Checks the service’s work calendar',
    request_count:'Counts attempts per user in a time window'
  };
  get current():Draft|undefined{return this.pending.find(d=>d.id===this.selected)??this.pending[0]}
  get exampleAvailable(){return this.destination==='document-service'&&this.action==='documents.download'}
  chooseManual(){
    this.manual=true;
    if(this.exampleAvailable && this.intent===this.example && !this.expression)this.useExample();
  }
  useExample(){
    this.intent=this.example;
    if(this.manual){
      this.chosen=['confidential','outside_hours','request_count'].filter(k=>this.capabilities[k]);
      this.seconds=600;this.counterFilter='confidential';this.expression='confidential && outside_hours && request_count > 50';
    }
  }
  readable(key:string){
    const words=key.replace(/[-_.]/g,' ');
    return words.slice(0,1).toUpperCase()+words.slice(1);
  }
  spec(rule:Policy){return rule.check.value as Guard}
  interval(seconds:number){
    if(!seconds)return '';
    const unit=seconds%3600===0?'hour':seconds%60===0?'minute':'second';
    const count=seconds/(unit==='hour'?3600:unit==='minute'?60:1);
    return count+' '+unit+(count===1?'':'s');
  }
  describe(expression:string){
    const parts=expression.split(/\s*&&\s*/);
    const labels:Record<string,string>={confidential:'the document is confidential',outside_hours:'it’s outside working hours',true:'every request'};
    const phrases:string[]=[];
    for(const part of parts){
      const m=/^request_count\s*(>=|>|==|<=|<)\s*(\d+)$/.exec(part);
      if(m){
        const op:Record<string,string>={'>':'more than','>=':'at least','==':'exactly','<':'fewer than','<=':'at most'};
        phrases.push('the user has made '+op[m[1]]+' '+m[2]+' attempts');
      }else if(Object.hasOwn(labels,part)&&part!=='true') phrases.push(labels[part]);
      else return expression;
    }
    return phrases.join(' and ');
  }
  condition(r:Policy){
    const {field,operator,value}=r.check;
    if(operator==='cel'){
      const guard=this.spec(r);
      return 'Block when '+this.describe(guard.expression)+(guard.windowSeconds?' · '+this.interval(guard.windowSeconds)+' per user':'');
    }
    const fact=this.readable(field);
    const values=Array.isArray(value)?value.join(', '):String(value);
    if(field==='roles'&&operator==='any'&&Array.isArray(value))return 'Requires '+value.join(' or ')+'.';
    if(operator==='any')return fact+' must include at least one of '+values;
    if(operator==='in')return fact+' must be one of '+values;
    if(operator==='max')return fact+' must be at most '+values;
    return fact+' must equal '+values;
  }
  async copyKey(){
    try{await navigator.clipboard.writeText(this.key);this.copied=true}
    catch{this.error='Select the key and copy it manually.'}
    this.cd.markForCheck();
  }
  openReview(){
    const el=document.getElementById('review');
    el?.focus();el?.scrollIntoView({block:'start'});
  }
  get editedCondition(){
    if(!this.draft)return '';
    try{
      const value=JSON.parse(this.value);
      return this.condition({...this.draft,check:{...this.draft.check,value}});
    }catch{return 'Enter a complete JSON value to preview this condition.'}
  }
  syncGuard(rule:Policy,raw:string){
    try{
      const g=JSON.parse(raw);
      if(g?.inputs && typeof g.expression==='string')rule.check.value=g;
    }catch{ /* Keep partial input editable until it is valid JSON. */ }
  }
  changeGuard(key:'expression'|'windowSeconds'|'countWhen',v:string|number){
    if(!this.draft)return;
    this.draft.check.value={...this.spec(this.draft),[key]:v};
    this.value=JSON.stringify(this.draft.check.value,null,2);
  }
  resize(){if(window.innerWidth>1050)this.menu=false}
  openMenu(){this.menu=true;this.cd.detectChanges();document.querySelector<HTMLButtonElement>('nav [aria-current]')?.focus()}
  closeMenu(){this.menu=false;document.querySelector<HTMLButtonElement>('.mobile')?.focus()}
  closeEditor(){this.draft=undefined;this.error=''}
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
    this.capabilities={};this.missing=[];
    if(!this.actions.includes(this.action))this.action=this.actions[0]||'';
    this.capabilities=await this.api('capabilities/'+encodeURIComponent(this.destination));
    this.chosen=this.chosen.filter(k=>this.capabilities[k]);
  }
  selectService(service:string){this.run(async()=>{this.destination=service;this.chosen=[];await this.inventory()})}
  async showDraft(result:DraftResponse){
    this.missing=result.missing;
    this.pending=await this.api('drafts');
    if(result.draft){
      this.selected=result.draft.id;
      this.notice='Draft saved. Review the condition before approval.';
      if(innerWidth<980)setTimeout(()=>this.openReview());
    }
  }
  generate(){this.run(async()=>{
    this.missing=[];
    await this.showDraft(await this.api<DraftResponse>('drafts/groq','POST',{
      service:this.destination,action:this.action,intent:this.intent}));
  })}
  reviseWithGroq(rule:Policy){this.run(async()=>{
    const result=await this.api<DraftResponse>('rules/'+encodeURIComponent(rule.id)+'/drafts/groq','POST',{
      version:rule.version,intent:this.reason.trim()});
    if(result.missing.length)throw Error('Missing capabilities or details: '+result.missing.join(', '));
    this.draft=undefined;this.tab=4;this.destination=rule.service;this.action=rule.action;
    await this.inventory();await this.showDraft(result);
  })}
  handle(d:Draft,approve:boolean){
    if(!confirm(approve?'Publish '+d.rule.action+' v'+(d.rule.version+1)+' to '+d.rule.service+'?':'Discard this draft? This cannot be undone.'))return;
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
    if(tab!==this.tab) this.stopDirectoryPoll();
    if(tab!==2 || offset!==this.offset) this.clearInvestigation();
    this.menu=false;this.key='';this.draft=undefined;this.decision=undefined;
    if(tab<=1||tab===4)this.rules=await this.api('rules');
    if(tab===4)await this.inventory();
    this.pending=await this.api('drafts');
    if(tab===2)this.events=await this.api('events?offset='+offset);
    if(tab===3)await this.loadDirectory();
    if(tab===5)this.services=await this.api('services');
    if(this.tab!==tab||offset!==this.offset)window.scrollTo(0,0);
    this.tab=tab;this.offset=offset;this.signed=true;
    if(tab===3)this.scheduleDirectoryPoll();
    if(tab===6)await this.fetchOverview(this.overviewPeriod);
  })}
  edit(r?:Policy){this.run(async()=>{
    this.history=r?await this.api('rules/'+r.id):[];
    this.draft=structuredClone(r??{id:'',label:'',action:'',service:this.service,version:0,
      check:{operator:'eq',field:'',value:true},adjustable:false,enabled:true});
    this.value=JSON.stringify(this.draft.check.value,null,2);this.reason='';
    this.cd.detectChanges();
    document.querySelector<HTMLDialogElement>('#editor')?.showModal();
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
    let body;
    try{body=JSON.parse(this.input)}catch{throw Error('Check the request JSON for missing quotes, commas or braces.')}
    this.decision=await this.api('preview/'+encodeURIComponent(this.target),'POST',body);
  })}
  issue(){this.run(async()=>{
    this.copied=false;this.key=(await this.api<{token:string}>('services/'+encodeURIComponent(this.name),'POST')).token;
    this.name='';this.services=await this.api('services');
  })}
  revoke(name:string){if(confirm('Revoke '+name+'? Requests will stop until a new key is configured.'))this.run(async()=>{
    await this.api('services/'+name,'DELETE');this.key='';this.services=await this.api('services');
  })}
  blocksOnly=false;
  get visibleEvents(){return this.blocksOnly?this.events.filter(e=>e.result.decision==='block'):this.events}
  investigation?:Investigation;
  openIncident?:Entry;
  incidentMessages:CaseMessage[]=[];
  incidentEvidenceError=false;
  private incidentScroll=0;
  private reportTrigger?:HTMLElement;
  investigationId='';
  investigationReason='';
  investigationError='';
  get coolingDown(){return (this.investigation?.retryAt??0)>Date.now()}
  private investigationPoll?:number;
  private investigationRefresh=0;
  private stopInvestigationPolling(){
    window.clearTimeout(this.investigationPoll);
    this.investigationRefresh++;
  }
  private pollInvestigation(id:string, refresh:number){
    if(!this.investigation || this.investigation.status==='reviewed')return;
    if(this.investigation.status==='failed'){
      if(this.coolingDown)this.investigationPoll=window.setTimeout(()=>this.cd.markForCheck(),
        Math.min(this.investigation.retryAt!-Date.now()+100,2_147_483_647));
      return;
    }
    this.investigationPoll=window.setTimeout(async()=>{
      try{
        const item=await this.api<Investigation>('events/'+id+'/investigation');
        if(refresh!==this.investigationRefresh||!this.signed)return;
        this.investigation=item;
        this.pollInvestigation(id,refresh);
      }catch{
        if(refresh===this.investigationRefresh)this.investigationError='Could not check this investigation. Refresh to reconnect.';
      }finally{this.cd.markForCheck()}
    },4000);
  }
  private clearInvestigation(){
    this.stopInvestigationPolling();
    this.openIncident=undefined;this.investigation=undefined;this.investigationId='';
    this.investigationReason='';this.investigationError='';this.incidentEvidenceError=false;
    this.incidentMessages=[];
  }
  closeIncident(){
    const id=this.investigationId;
    this.clearInvestigation();
    this.cd.detectChanges();
    const button=this.reportTrigger?.id??'open-'+id;
    const restored=button?document.getElementById(button):null;
    const row=restored?.closest('details');
    if(row)row.open=true;
    window.scrollTo(0,this.incidentScroll);
    restored?.focus({preventScroll:true});
  }
  viewInvestigation(entry:Entry, trigger?:HTMLElement){this.run(async()=>{
    this.stopInvestigationPolling();
    const id=entry.result.incidentId;
    if(this.investigationId!==id){
      this.investigation=undefined;this.investigationReason='';this.incidentMessages=[];
      this.incidentScroll=window.scrollY;this.reportTrigger=trigger;
      this.openIncident=entry;this.investigationId=id;
      this.cd.detectChanges();
      window.scrollTo(0,0);
      document.getElementById('incident-heading')?.focus({preventScroll:true});
    }
    this.investigationError='';this.incidentEvidenceError=false;
    const generation=this.investigationRefresh;
    const [report,evidence]=await Promise.allSettled([
      this.api<Investigation>('events/'+id+'/investigation'),
      this.api<CaseMessage[]>('events/'+id+'/messages'),
    ]);
    if(generation!==this.investigationRefresh||!this.signed)return;
    if(report.status==='fulfilled'){
      this.investigation=report.value;
      this.pollInvestigation(id,generation);
    }else{
      this.investigationError='Could not load this report. Select Reload report to try again.';
    }
    if(evidence.status==='fulfilled')this.incidentMessages=evidence.value;
    else this.incidentEvidenceError=true;
  })}
  retryInvestigation(){this.run(async()=>{
    this.stopInvestigationPolling();
    this.investigationError='';
    const id=this.investigationId;
    this.investigation=await this.api('events/'+id+'/investigation/retry','POST');
    this.pollInvestigation(id,this.investigationRefresh);
  })}
  decideReport(decision:'approved'|'rejected'){this.run(async()=>{
    this.investigation=await this.api('events/'+this.investigationId+'/investigation/decision','POST',{
      decision,reason:this.investigationReason.trim()});
    this.notice='Report decision recorded.';
  })}
  overview?:OverviewData;
  overviewPeriod:OverviewPeriod='7d';

  private async fetchOverview(period:OverviewPeriod){
    this.overviewPeriod=period;
    this.overview=undefined;
    const timeZone=Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
    const query=new URLSearchParams({period,timeZone});
    this.overview=await this.api<OverviewData>('dashboard/overview?'+query);
  }

  changeOverviewPeriod(period:OverviewPeriod){this.run(()=>this.fetchOverview(period))}
  directory?:DirectoryData;
  serviceDetail?:ServiceDetail;
  directoryStale=false;
  private directoryTimer?:number;
  private directoryRun=0;

  private stopDirectoryPoll(){
    window.clearTimeout(this.directoryTimer);
    this.directoryRun++;
  }
  private async loadDirectory(){
    this.directory=await this.api('dashboard/services');
    this.directoryStale=false;
  }
  private scheduleDirectoryPoll(){
    window.clearTimeout(this.directoryTimer);
    const run=this.directoryRun;
    this.directoryTimer=window.setTimeout(async()=>{
      try{
        const data=await this.api<DirectoryData>('dashboard/services');
        if(run!==this.directoryRun||this.tab!==3||!this.signed)return;
        this.directory=data;this.directoryStale=false;
      }catch{
        if(run===this.directoryRun)this.directoryStale=true;
      }finally{
        if(run===this.directoryRun&&this.tab===3&&this.signed)this.scheduleDirectoryPoll();
        this.cd.markForCheck();
      }
    },10000);
  }
  refreshDirectory(){this.run(async()=>{
    this.stopDirectoryPoll();
    try{
      await this.loadDirectory();
      if(this.serviceDetail)this.serviceDetail=await this.api('dashboard/services/'+encodeURIComponent(this.serviceDetail.service.service));
    }finally{this.scheduleDirectoryPoll()}
  })}
  viewService(name:string){this.run(async()=>{
    this.serviceDetail=await this.api('dashboard/services/'+encodeURIComponent(name));
    this.cd.detectChanges();window.scrollTo(0,0);
    document.getElementById('service-detail-title')?.focus({preventScroll:true});
  })}
  closeService(){this.serviceDetail=undefined;window.scrollTo(0,0)}
  addRuleForService(name:string){
    this.destination=name;this.action='';this.intent='';this.manual=false;this.chosen=[];
    this.load(4);
  }
  openService(service:string){this.service=service;this.search='';this.status='';this.load(0)}
  download(entry:Entry){this.run(async()=>{
    const data=await this.api('events/'+entry.result.incidentId+'/messages');
    const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
    a.download=entry.result.incidentId+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
  })}
  logout(){location.reload()}
}
bootstrapApplication(App);


import {Component, computed, input, output} from '@angular/core';
import {DatePipe, JsonPipe} from '@angular/common';

export interface Investigation {
  status:string;
  adminDecision:string|null;
  adminReason:string|null;
  failureReason:string|null;
  retryAt:number|null;
  report:null|{finding:string; recommendation:string; review:{decision:string; reason:string}; corrections:number};
}
interface CountEvidence {request_count:number; window_seconds:number}
export interface Evaluation {
  rule_id:string; version:number; reason:string; result:string;
  decisive?:boolean; request_count_evidence?:CountEvidence|null;
}
export interface Result {incidentId:string; decision:string; evaluations:Evaluation[]}
export interface Entry {
  service:string; recordedAt:string;
  context:{action:string; actor:string; company:string; facts:Record<string,unknown>};
  result:Result;
}
interface Check {field:string; operator:string; value:unknown}
interface RuleSnapshot {id:string; version:number; title:string; definition:{check:Check}}
export interface CaseMessage {type:string; rule?:RuleSnapshot}
interface Rate {allowed:number; seconds:number; everyAttempt:boolean}

const actionLabels:Record<string,string>={
  'documents.download':'Document download',
  'purchasing.price-order':'Purchase order pricing',
  'purchasing.create-order':'Purchase order creation',
  'finance.approve-invoice':'Invoice approval',
  'supplier.record-receipt':'Supplier receipt recording',
  'notifications.mark-read':'Marking a notification as read',
  'software.record-access':'Recording software access',
  'equipment.return':'Equipment return',
  'support.assign-technician':'Technician assignment',
};
const roleLabels:Record<string,string>={
  auditor:'Auditor', 'company-admin':'Company administrator', hr:'HR', finance:'Finance',
  technician:'Technician', employee:'Employee', 'platform-admin':'Platform administrator',
  requester:'Requester', purchasing:'Purchasing', supplier:'Supplier',
};
const identifier=/\b(?:CEL-)?[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\b/gi;

function plainText(text:string):string {
  return text
    .replace(identifier,'[see Technical details]')
    .replace(/\bCEL\s+(?:deny\s+)?(?:condition|expression|guard|rule)(s?)\b/gi,'rule$1')
    .replace(/\bCEL\b/gi,'rule condition')
    .replace(/\bobserved-facts\b/gi,'recorded details')
    .replace(/\brequest[-_]count\b/gi,'request count')
    .replace(/\bthreshold(s?)\b/gi,'limit$1')
    .replace(/\b[a-z][\w-]*\.[a-z][\w-]*\b/gi, action=>actionLabels[action]?.toLowerCase() ?? action)
    .trim();
}
function duration(seconds:number):string {
  const [n,unit]=seconds%3600===0?[seconds/3600,'hour']:
    seconds%60===0?[seconds/60,'minute']:[seconds,'second'];
  return n+' '+unit+(n===1?'':'s');
}
function rate(check:Check|undefined):Rate|undefined {
  const guard=check?.value as {expression?:string;windowSeconds?:number;countWhen?:string}|undefined;
  if(check?.operator!=='cel'||typeof guard?.expression!=='string'||!guard.windowSeconds)return;
  const match=/^\s*request_count\s*(>|>=)\s*(\d+)\s*$/.exec(guard.expression);
  if(!match)return;
  const allowed=Number(match[2])-(match[1]==='>='?1:0);
  if(!Number.isSafeInteger(allowed)||allowed<0)return;
  return {allowed,seconds:guard.windowSeconds,everyAttempt:guard.countWhen?.trim()==='true'};
}

@Component({
  selector:'shield-incident-report',
  imports:[DatePipe,JsonPipe],
  templateUrl:'./incident-report.html',
  styleUrl:'./incident-report.css',
})
export class IncidentReport {
  entry=input.required<Entry>();
  backLabel=input('Back to decision log');
  item=input<Investigation>();
  messages=input<CaseMessage[]>([]);
  busy=input(false);
  error=input('');
  evidenceError=input(false);
  coolingDown=input(false);
  reason=input('');
  reasonChange=output<string>();
  close=output<void>();
  refresh=output<void>();
  retry=output<void>();
  exportEvidence=output<void>();
  decide=output<'approved'|'rejected'>();
  protected plain=plainText;

  action=computed(()=>{
    const name=this.entry().context.action;
    return actionLabels[name] ?? 'Restricted action';
  });
  account=computed(()=>{
    const {actor,facts}=this.entry().context;
    const roles=Array.isArray(facts['roles'])?facts['roles']:[];
    const names=[...new Set(roles.flatMap(role=>typeof role==='string'&&roleLabels[role]?[roleLabels[role]]:[]))];
    const name=facts['actor_display_name'] ?? facts['actor_username'];
    const recordedName=typeof name==='string'&&!name.includes('[see Technical details]')?plainText(name):'';
    if(recordedName&&!recordedName.includes('[see Technical details]')) return {name:recordedName, note:names.join(', ')};
    if(/^[a-z][a-z0-9._@-]*[a-z]$/i.test(actor)&&!/^([\da-f]{12,}|[a-z]+-\d+)$/i.test(actor)){
      return {name:actor, note:names.join(', ')};
    }
    return {name:names.length?names.join(', ')+' account':'Account name unavailable',
      note:names.length?'The account name wasn’t recorded.':''};
  });
  service=computed(()=>{
    const service=this.entry().service;
    const names:Record<string,string>={
      'document-service':'Documents','it-support-service':'IT Support','company-employee-service':'Company and employees',
      'software-access-service':'Software access','finance-service':'Finance','audit-service':'Audit',
      'equipment-service':'Equipment','supplier-service':'Suppliers','purchasing-service':'Purchasing',
      'notification-service':'Notifications',
    };
    return names[service]??'Company application';
  });
  status=computed(()=>{
    const item=this.item();
    if(item?.adminDecision==='approved')return 'Approved';
    if(item?.adminDecision==='rejected')return 'Rejected';
    if(item?.report)return 'Needs my decision';
    if(item?.status==='failed')return 'Report unavailable';
    if(!item&&this.busy())return 'Loading';
    return 'Report pending';
  });
  blockingRules=computed(()=>{
    const snapshots=new Map(this.messages().flatMap(m=>m.type==='rule'&&m.rule?
      [[m.rule.id+'@'+m.rule.version,m.rule] as const]:[]));
    return this.entry().result.evaluations
      .filter(e=>e.decisive===true && e.result==='block')
      .map(e=>{
        const snapshot=snapshots.get(e.rule_id+'@'+e.version);
        const limit=rate(snapshot?.definition.check);
        const proposedName=plainText(snapshot?.title??'').split(/\.\s/)[0];
        // Some old free-text rule titles describe a different limit from the saved rule.
        const label=limit ? this.action()+' limit'
          : proposedName&&!/\[see Technical details\]|request count|rule condition/i.test(proposedName)
            ? proposedName : 'Policy check';
        const count=e.request_count_evidence;
        const check=snapshot?.definition.check;
        const fact=check?this.entry().context.facts[check.field]:undefined;
        const finding=check?.field==='pricing_recorded' && fact===true ? 'A price was already recorded.'
          : check?.field==='actor_active' && fact===false ? 'The account was inactive.'
          : check?.field==='identity_verified' && fact===false ? 'The account could not be verified.'
          : check?.field==='record_in_company' && fact===false ? 'The record belonged to another company.'
          : undefined;
        return {id:e.rule_id+'@'+e.version,label,limit,count,finding,
          limitText:limit?limit.allowed+' per account every '+duration(limit.seconds):undefined,
          actualText:count?count.request_count+' in '+duration(count.window_seconds):undefined};
      });
  });
  headline=computed(()=>{
    const rules=this.blockingRules();
    const first=rules[0];
    if(!first?.count || !first.limit?.everyAttempt ||
      !rules.every(r=>r.limit?.everyAttempt&&r.limitText===first.limitText&&r.actualText===first.actualText))
      return;
    if(first.count.window_seconds!==first.limit.seconds)return;
    return {actual:first.count.request_count,allowed:first.limit.allowed,period:duration(first.limit.seconds)};
  });
  reviewHeadline=computed(()=>{
    switch(this.item()?.report?.review.decision){
      case 'approved':return 'Yes, the reviewer agreed';
      case 'rejected':return 'No, the reviewer rejected the advice';
      case 'needs_revision':return 'The reviewer asked for changes';
      case 'needs_evidence':return 'The reviewer needed more information';
      default:return 'Reviewer decision unavailable';
    }
  });
}

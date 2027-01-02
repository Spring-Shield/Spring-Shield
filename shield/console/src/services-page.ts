import {Component, computed, input, output} from '@angular/core';
import {DatePipe} from '@angular/common';
import {Entry} from './incident-report';

export interface ServiceStatus {
  service:string; application:string; status:'connected'|'disconnected'|'crashed';
  lastSeen:string|null; connectedInstances:number; activeRules:number; rules:number;
  recentBlocks:number; statusDetail:string;
}
export interface RuleSummary {id:string; label:string; action:string; enabled:boolean}
export interface DirectoryData {checkedAt:string; services:ServiceStatus[]}
export interface ServiceDetail {service:ServiceStatus; rules:RuleSummary[]; recentBlocks:Entry[]}

const names:Record<string,string>={
  'enterprise-it-shield':'Enterprise IT',
  'document-service':'Documents','company-employee-service':'Company and employees','it-support-service':'IT support',
  'software-access-service':'Software access','supplier-service':'Suppliers','equipment-service':'Equipment',
  'finance-service':'Finance','notification-service':'Notifications','purchasing-service':'Purchasing','audit-service':'Audit'
};
export function serviceLabel(value:string){return names[value]??value.replace(/(^|[-_.])(\w)/g,(_,space,ch)=>(space?' ':'')+ch.toUpperCase())}
const verbs:Record<string,string>={
  download:'Download',list:'List',create:'Create',approve:'Approve',assign:'Assign',return:'Return',
  'price-order':'Price order','create-order':'Create order','approve-invoice':'Approve invoice','assign-technician':'Assign technician'
};
export function actionLabel(value:string){
  if(value==='*')return 'All actions';
  const action=value.includes('.')?value.split('.').slice(1).join('.') : value;
  return verbs[action]??action.replace(/^\*/,'All').replace(/[-_.]+/g,' ').replace(/^\w/,s=>s.toUpperCase());
}

@Component({
  selector:'shield-services-page', imports:[DatePipe],
  templateUrl:'./services-page.html', styleUrl:'./services-page.css'
})
export class ServicesPage {
  directory=input<DirectoryData>();
  detail=input<ServiceDetail>();
  isStale=input(false);
  busy=input(false);
  open=output<string>();
  close=output<void>();
  manageKeys=output<void>();
  refresh=output<void>();
  addRule=output<string>();
  openBlock=output<Entry>();
  readonly label=serviceLabel;
  readonly actionLabel=actionLabel;
  readonly identityHints:Record<string,string>={
    'document-service':'SHIELD_DOCUMENT_TOKEN','company-employee-service':'SHIELD_COMPANY_TOKEN',
    'it-support-service':'SHIELD_SUPPORT_TOKEN','equipment-service':'SHIELD_EQUIPMENT_TOKEN',
    'software-access-service':'SHIELD_SOFTWARE_TOKEN','finance-service':'SHIELD_FINANCE_TOKEN',
    'notification-service':'SHIELD_NOTIFICATION_TOKEN','supplier-service':'SHIELD_SUPPLIER_TOKEN',
    'purchasing-service':'SHIELD_PURCHASING_TOKEN','audit-service':'SHIELD_AUDIT_TOKEN',
  };
  readonly states={connected:'Connected',disconnected:'Disconnected',crashed:'Crashed'};
  readonly groups=computed(()=>{
    const applications=new Map<string,ServiceStatus[]>();
    for(const service of this.directory()?.services??[]){
      const items=applications.get(service.application)??[];
      items.push(service);
      applications.set(service.application,items);
    }
    return Array.from(applications,([application,items])=>({application,items}));
  });
  readonly count=computed(()=>{
    const active=this.directory()?.services??[];
    return {connected:active.filter(s=>s.status==='connected').length,total:active.length};
  });
  readonly selected=computed(()=>{
    const current=this.detail()?.service;
    return this.directory()?.services.find(s=>s.service===current?.service)??current;
  });
}

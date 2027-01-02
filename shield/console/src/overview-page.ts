import {Component, computed, input, output} from '@angular/core';
import {DatePipe, DecimalPipe, NgTemplateOutlet} from '@angular/common';
import {serviceLabel} from './services-page';

export type OverviewPeriod = '24h' | '7d' | '30d';
interface Rank {key: string; label: string | null; blocks: number}
export interface OverviewData {
  period: OverviewPeriod;
  start: string;
  checkedAt: string;
  blockedToday: number;
  blockedThisWeek: number;
  recordedRequests: number;
  blockedInPeriod: number;
  timeline: {startsAt: string; blocks: number}[];
  services: Rank[];
  rules: Rank[];
  sources: Rank[];
}

@Component({
  selector: 'shield-overview-page',
  imports: [DatePipe, DecimalPipe, NgTemplateOutlet],
  templateUrl: './overview-page.html',
  styleUrl: './overview-page.css'
})
export class OverviewPage {
  data = input<OverviewData>();
  period = input<OverviewPeriod>('7d');
  busy = input(false);
  periodChange = output<OverviewPeriod>();
  retry = output<void>();

  readonly periods = [
    {value: '24h', label: 'Last 24 hours'},
    {value: '7d', label: 'Last 7 days'},
    {value: '30d', label: 'Last 30 days'}
  ] as const;
  readonly serviceLabel = serviceLabel;
  readonly max = computed(() => Math.max(1, ...(this.data()?.timeline.map(item => item.blocks) ?? [])));

  showTick(index: number, length: number) {
    return length <= 7 || index === 0 || index === length - 1 || (index % Math.ceil(length / 5) === 0 && index < length - 2);
  }
}

import type { Forecast } from './api'
export const time = (iso: string) => iso.slice(11, 16)
export const label = (e: Pick<Forecast, 'period'>) => (e.period === 'morning' ? '朝霞' : '晚霞')
export const eventKey = (e: Pick<Forecast, 'city' | 'day' | 'period'>) => e.city + e.day + e.period
export function dateCN(now: number) {
  return new Date(now + 8 * 3600000).toISOString().slice(0, 10)
}
export const expired = (e: Forecast, now: number) => Date.parse(e.end) <= now
export const shortDay = (day: string) => day.slice(5).replace('-', '月') + '日'

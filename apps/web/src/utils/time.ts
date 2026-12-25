import type { Forecast } from '../api'
// iso 为服务端已转为北京时间的字符串，直接取时分，避免浏览器二次转换时区。
export const time = (iso: string) => iso.slice(11, 16)
// 只读取场次 e 的早晚标识，供标题和问题示例共用。
export const label = (e: Pick<Forecast, 'period'>) => (e.period === 'morning' ? '朝霞' : '晚霞')
// 本地回看按地点、日期和早晚归组。发送历史给助手之前再核对快照和模式。
export const eventKey = (e: Pick<Forecast, 'city' | 'day' | 'period'>) => e.city + e.day + e.period
// 统一按 UTC+8 判断预报日期，不使用浏览器所在时区。
/**
 * 将时间戳转换为北京时间的日期。
 * @param now 自 Unix 纪元起的毫秒数
 */
export function dateCN(now: number) {
  return new Date(now + 8 * 3600000).toISOString().slice(0, 10)
}
// 把场次 e 的结束时刻和当前毫秒时间戳 now 比较，到达边界即隐藏。
export const expired = (e: Forecast, now: number) => Date.parse(e.end) <= now
// day 采用年、月、日固定宽度格式，页面只展示月日。
export const shortDay = (day: string) => day.slice(5).replace('-', '月') + '日'

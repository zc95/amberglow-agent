/**
 * 统一拼接接口前缀并检查 HTTP 状态。
 * @param path 以斜线开头的路径，不含 /api
 * @param body 提供对象时以 JSON 发起 POST，省略时使用 GET
 * @param signal 可选的请求取消信号
 */
export async function request(path: string, body?: object, signal?: AbortSignal) {
  const r = await fetch('/api' + path, {
    signal,
    ...(body
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
      : {}),
  })
  // fetch 遇到 4xx 或 5xx 仍会返回响应。先处理状态码，再把未消费的成功响应交给调用方。
  if (!r.ok) {
    const detail = (await r.json().catch(() => ({}))).detail
    throw new Error(typeof detail === 'string' ? detail : '请求失败，请重试')
  }
  return r
}
/**
 * 读取普通 JSON 响应，最长等待 26 秒。
 * @param path 相对于 /api 的路径
 * @param body 可选的 JSON 请求体
 */
export async function get<T>(path: string, body?: object): Promise<T> {
  return (await request(path, body, AbortSignal.timeout(26000))).json()
}
// 网络分块可能截断汉字或事件。先流式解码，再按服务端的空行边界取完整 JSON。
/**
 * 按 SSE 事件边界逐条产出数据。
 * @param response 已通过 HTTP 状态检查且尚未消费正文的响应
 */
export async function* messages(response: Response) {
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) return
    buffer += value
    const parts = buffer.split('\n\n')
    // 最后一段可能还缺少结束空行，保留到下次读取。如果恰好读完一条，这里得到空串。
    buffer = parts.pop()!
    for (const part of parts) {
      if (!part.startsWith('data: ')) continue
      const event = JSON.parse(part.slice(6))
      if (event.error) throw new Error(event.error)
      yield event
    }
  }
}

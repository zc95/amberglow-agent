import { afterEach, expect, it, vi } from 'vitest'
import { readStream } from './sse'

// 保留实际 SSE 解析器，只模拟浏览器和网络返回的字节流。
function serve(response: Response) {
  const fetch = vi.fn(async () => response)
  vi.stubGlobal('window', { fetch, clearTimeout, setTimeout })
  vi.stubGlobal('document', { removeEventListener: vi.fn() })
  return fetch
}

afterEach(() => vi.unstubAllGlobals())

function stream(...parts: Uint8Array[]) {
  return new Response(
    new ReadableStream({
      start(controller) {
        for (const part of parts) controller.enqueue(part)
        controller.close()
      },
    }),
    { headers: { 'Content-Type': 'text/event-stream; charset=utf-8' } },
  )
}
const encode = (s: string) => new TextEncoder().encode(s)

it('跨字节的中文、同一块的多个事件和最终结果只处理一次', async () => {
  const bytes = encode(
    'data: {"delta":"晚"}\r\n\r\ndata: {"delta":"霞"}\n\ndata: {"answer":"晚霞"}\n\ndata: {"answer":"重复"}\n\n',
  )
  const split = bytes.indexOf(encode('晚')[0]!) + 1
  const fetch = serve(stream(bytes.slice(0, split), bytes.slice(split)))
  const receive = vi.fn((event: { answer?: string }) => event.answer)
  const body = { question: '怎么拍？' }
  expect(await readStream('/chat', new AbortController().signal, receive, body)).toBe('晚霞')
  expect(receive.mock.calls.map(([event]) => event)).toEqual([
    { delta: '晚' },
    { delta: '霞' },
    { answer: '晚霞' },
  ])
  expect(fetch).toHaveBeenCalledExactlyOnceWith(
    '/api/chat',
    expect.objectContaining({ method: 'POST', body: JSON.stringify(body) }),
  )
})

it.each([
  [stream(encode('data: {"delta":"一半"}\n\n')), '连接中断'],
  [stream(encode('data: {"error":"上游超时"}\n\n')), '上游超时'],
  [Response.json({ detail: '快照过期' }, { status: 404 }), '快照过期'],
  [new Response('too large', { status: 413 }), '请求过大'],
  [new Response('too fast', { status: 429 }), '请求过于频繁'],
  [stream(encode('data: {"error":"今日助手剩余额度不足，请明天再试。"}\n\n')), '剩余额度不足'],
  [Response.json({}), '响应格式错误'],
] as const)('聊天失败不重发 POST，保留失败原因 %#', async (response, reason) => {
  const fetch = serve(response)
  await expect(readStream('/chat', new AbortController().signal, () => undefined, {})).rejects.toThrow(
    reason,
  )
  expect(fetch).toHaveBeenCalledTimes(1)
})

it('取消后不再处理同一块中的后续消息', async () => {
  const abort = new AbortController()
  const fetch = serve(stream(encode('data: {"stage":1}\n\ndata: {"stage":2}\n\n')))
  const receive = vi.fn(() => abort.abort())
  await expect(readStream('/forecast/320500', abort.signal, receive)).rejects.toMatchObject({
    name: 'AbortError',
  })
  expect(receive).toHaveBeenCalledTimes(1)
  expect(fetch).toHaveBeenCalledWith('/api/forecast/320500', expect.objectContaining({ method: 'GET' }))
})

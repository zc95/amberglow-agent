// Axios 负责一次性返回 JSON 的普通接口。
import axios, { type AxiosRequestConfig, type Method } from 'axios'

// 只创建一次实例，所有普通接口共用下面的默认配置。
const api = axios.create({
  // 统一补齐前缀，例如 /areas 会请求 /api/areas。
  baseURL: '/api',
  // 单位是毫秒，普通请求最长等待 26 秒。
  timeout: 26000,
  // 严格按 JSON 解析，避免把代理返回的 HTML 当作可用数据。
  responseType: 'json',
  transitional: { silentJSONParsing: false },
})

// 沿用 Axios 的配置项，同时要求业务接口明确提供地址和方法。Method 会检查 GET、POST 等拼写。
type RequestConfig = AxiosRequestConfig & { url: string; method: Method }

/**
 * 发送普通 JSON 请求，调用方只拿到业务数据。
 * T 描述响应体的 TypeScript 类型，例如城市列表 PlaceRecord[]，不做运行时校验。
 * @param config.url 相对于 /api 的路径，例如 /areas
 * @param config.method 显式指定 HTTP 方法，避免根据是否有请求体猜测 GET 或 POST
 * @param config.params 拼接到 URL 的查询参数，例如 { page: 2 } 会生成 ?page=2
 * @param config.data 发送到请求体的业务数据，普通对象默认按 JSON 序列化
 * @param config.signal 传入 AbortController 的 signal，调用 abort() 可取消请求
 */
export async function request<T>(config: RequestConfig): Promise<T> {
  try {
    // Axios 将本次配置与实例默认值合并，单个接口也可以自行指定 timeout。
    const response = await api.request<T>(config)
    // AxiosResponse 还包含状态码和响应头，业务层只需要后端返回的 JSON。
    return response.data
  } catch (error) {
    // 取消、超时或网络中断时可能没有响应，保留原异常供调用方识别原因。
    if (!axios.isAxiosError(error) || !error.response) throw error

    // FastAPI 的 detail 可能是文本或校验错误数组，只向页面透传文本提示。
    const detail = error.response.data?.detail
    const message = typeof detail === 'string' ? detail : '请求失败，请重试'
    // 由具体页面决定是否重试，普通请求不在这里自动重发。
    const retryAfter = error.response.status === 429 ? Number(error.response.headers['retry-after']) : 0
    throw Object.assign(new Error(message), { retryAfter })
  }
}

# 拍摄助手与预报页面的交互方案

Vue 3 与 Pinia 共享预报状态，拍摄助手按快照、日期、早晚和模式绑定当前场次。切换场次时，页面取消未完成的问答并清理旧标注。

[场次计时器](../apps/web/src/composables/useForecastPage.ts)在北京时间零点和页面恢复可见时核对日期。跨日刷新失败仍可查看未结束的场次，主卡和场次按钮按实际日期显示「今日」「今早」等标签。旧快照暂停提问、隐藏示例并提示刷新，成功获取当日预报后恢复。清空聊天仍可用。

有沿用读数时，页面在 `stale_until` 到期后隐藏旧指数、预报主卡和气象图层，暂停提问并自动刷新。若响应到达时已过期，[预报仓库](../apps/web/src/stores/forecastStore.ts)会在提交页面状态前补查一次。两次请求共用取消信号、请求序号和 22 秒总超时。再次过期或断网时停止自动补查，用户可点击「重新加载」。补查只针对预报 GET，不会重放聊天 POST。

同一来源同时含有新旧读数时，「数据更新时间」显示最新取数时间与最早沿用时间。例如 13:30 更新了能见度，降水仍沿用 12:00 的预报，页面会在 14:00 刷新。云量取数时间只读 `cloud_at`，没有记录时显示「缺测」。`fetched_at` 表示整份预报的更新时间。

## HTTP 与 SSE

[普通请求](../apps/web/src/api/http.ts)使用 Axios 获取地点目录、分区底图、区域预报和提问示例。清空本场或全部记忆时，前端先调用 `DELETE /api/chat/memory`，成功后再清除本地记录。

[助手面板](../apps/web/src/components/assistant/AssistantPanel.vue)单独校验最终事件里的 `forget`，只展示允许的记忆字段。用户确认或取消都向 `POST /api/chat/memory/forget` 提交决定，版本冲突时提示重新提问。待确认操作不写入浏览器回看记录，刷新页面不会再次执行。

[流式请求](../apps/web/src/api/sse.ts)统一调用微软 `@microsoft/fetch-event-source` 的 `fetchEventSource`。库负责连接、字节解码和 SSE 事件分隔，应用校验响应状态与 `text/event-stream` 类型，解析每条 `data` 中的 JSON。

| 接口 | 请求 | 事件处理 |
| --- | --- | --- |
| [预报](../apps/web/src/api/forecast.ts) | `GET /api/forecast/{city}`，传入地点编码 | `stage` 更新进度，收到含 `snapshot` 的完整预报后替换页面状态 |
| [问答](../apps/web/src/api/assistant.ts) | `POST /api/chat`，JSON 提交问题与场次引用 | `step` 更新执行步骤，`delta` 追加正文，最终事件用 `answer` 和 `trace` 保存正文与执行明细 |

设置 `openWhenHidden: true` 保持后台标签页的连接。`onerror` 抛出异常以停止自动重试，避免重复提交付费问答。页面通过 `AbortController` 主动取消请求。连接关闭时若缺少最终事件，客户端报告中断。[SSE 测试](../apps/web/src/api/sse.test.ts)覆盖分片、取消和失败处理。

## 组件与页面操作

| 能力 | 用户操作与页面反馈 |
| --- | --- |
| 结构化组件（Generative UI） | [回答组件](../apps/web/src/components/assistant/ChatTurn.vue)读取最终事件的 `components`。当前支持 `nearby_glow@1`，同一天、同一场次和模式的地点按标识去重。每次工具查询最多 5 个地点，每张卡最多展示 10 个，超出时另起一张。前端校验后按指数降序展示，缺测放在末尾。`data.preview` 为真时提示区域数据未补齐，回看仍显示当时的读数和提示。 |
| 页面操作 | 「切到杭州明早的 ECMWF」在最终事件中返回一项 `action`。[操作注册表](../apps/web/src/components/assistant/actions.ts)校验 `switch_forecast` 的 ID、地点、场次、模式与结束时间。同场次更换模式的建议还要校验 `glow` 包含两套有效指数，且目标指数更高。用户确认后执行，目标已过期或不可用时保留原选择并说明原因。 |
| 地图联动 | 点击对比卡片的地点，在[地图](../apps/web/src/components/map/MapInspector.vue)上定位并标注。支持查看全部或清除标注。定位时在标记可见的前提下向预报区域内平移，减少边缘空白。浏览地点不改变主卡城市，缺测地点不排名，插值结果单独标明。 |
| 知识库引用 | 点击回答中的引用编号，查看[知识库原文、章节或页码](rag.md)。 |

## 问答数据流

1. 请求体只含 `question`、`snapshot_id`、`day`、`period`、`forecast_model`。服务端按快照读取预报，使用 PostgreSQL 时还会按匿名会话恢复近期问答和偏好。浏览器本地记录仅供回看。
2. [问答接口](../server/app/api/routes/chat.py)在最终事件中返回分行正文 `answer` 和引用 `citations`，按需附带 `components` 或 `action`。这些字段位于同一层级。
3. [组件注册表](../apps/web/src/components/assistant/cards.ts)按类型和版本选择本地 Vue 组件。Zod 校验组件与操作数据，未知组件不影响正文显示。操作只能调用本地注册的函数。[确认按钮](../apps/web/src/components/assistant/ForecastAction.vue)仅在当前轮有效，操作不写入历史。

[本地历史](../apps/web/src/stores/conversationStore.ts)按行政区代码、日期和早晚分组。回看时逐轮检查预报模式和回答结构，缺少模式或引用标识损坏时跳过该轮，保留同场其他有效问答。引用从 `citations` 读取，资料和片段使用数值 ID，外部链接只允许 HTTPS。

## 同步与失败处理

- **切换页面**　手动操作与助手共用[预报状态](../apps/web/src/stores/forecastStore.ts)。同一快照内切换场次或模式时复用已有数据。跨城市时先取得目标快照，再一起提交地点、场次和模式。沿用取消信号与请求序号，阻止迟到的响应覆盖用户最新选择。
- **联动地图**　[对比卡片](../apps/web/src/components/assistant/NearbyComparison.vue)和地图通过[当前仪表盘的共享状态](../apps/web/src/composables/useComparisonMap.ts)传递选择。仅当快照、日期、早晚和模式一致时允许定位。按地点键从本地目录取坐标，复用卡片的指数与来源。地图进入视口时先请求预览。响应的 `preview` 为真且停留 1 秒才继续补采，命中正式图缓存后不再重复查询。挂载时只处理最新选择。单点居中，全部标注用 Leaflet 的 `fitBounds` 调整视野。切换预报或移除回答时清除标注。地图不可用时仍可阅读卡片。
- **流式渲染**　[助手面板](../apps/web/src/components/assistant/AssistantPanel.vue)收到第一段正文立即显示，之后用 `requestAnimationFrame` 合并同一帧内的片段。[回答组件](../apps/web/src/components/assistant/ChatTurn.vue)按累积正文解析 Markdown，支持跨片段的格式标记。用户上滑阅读时暂停自动跟随，点击「滚到最新消息」后恢复。
- **收尾与中断**　缓冲区归本次请求所有。模型改为调用工具时清除草稿。停止、失败或切换场次时取消待执行的帧。成功时以服务端完整的 `answer` 替换草稿并保存，最后一帧尚未显示也不会丢字或重复追加。

桌面和手机使用同一套[交互验收用例](evaluation.md)，覆盖键盘操作、快速切换、刷新恢复与失败重试。

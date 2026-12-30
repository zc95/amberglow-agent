# 拍摄助手与预报页面的交互方案

**当前页面已支持流式回答、步骤展示、知识库原文引用、周边指数对比卡片、地图标注、确认切换预报、停止生成和历史回看。** 后续交互，沿用 Vue、Pinia 和现有 SSE 接口。

聊天请求只发本轮问题和场次。清空本场或全部聊天记忆时先请求后端，成功后再清本地。

## 首版交互

[组件注册表](../apps/web/src/components/assistant/cards.ts)已接入地点对比卡片。页面操作和地图联动共用现有预报状态。

| 能力 | 用户操作与页面反馈 |
| --- | --- |
| 结构化组件（Generative UI） | [回答组件](../apps/web/src/components/assistant/ChatTurn.vue)读取最终事件的 `components`。当前支持 `nearby_glow@1`，按日期、场次与模式合并工具结果，校验后按指数降序展示，缺测放在末尾。`data.preview` 为真时提示区域数据未补齐，回看仍显示当时的读数和提示。 |
| 页面操作 | 「切到杭州明早的 ECMWF」在最终事件中返回一项 `action`。[操作注册表](../apps/web/src/components/assistant/actions.ts)校验 `switch_forecast` 的 ID、地点、场次、模式与结束时间。地点、日期、早晚和模式均相同时不生成操作。有变化时由用户确认后执行，目标已过期或不可用时保留原选择并说明原因。 |
| 地图联动 | 点击对比卡片的地点，在[地图](../apps/web/src/components/map/MapInspector.vue)上定位并标注。支持查看全部或清除标注。定位时在标记可见的前提下向预报区域内平移，减少边缘空白。浏览地点不改变主卡城市，缺测地点不排名，插值结果单独标明。 |
| 知识库引用 | 点击回答中的引用编号，查看[知识库原文、章节或页码](rag.md)。 |

## 数据如何传递

1. [聊天请求](../apps/web/src/api/assistant.ts)保留快照 ID、日期、早晚和模式。切换城市、场次或模式时，取消未完成的问答。
2. [助手后端](agent.md)在最终 `answer` 中附带可选的卡片、操作和引用。卡片带类型、版本及数据，操作带名称、目标和唯一标识，引用编号对应本轮回答用到的知识库段落。流式 `delta` 只更新正文。
3. 前端按登记的类型校验数据并选择本地 Vue 组件。未知类型或版本只展示正文。操作只能调用本地注册的函数，不执行模型输出的脚本、HTML 或任意页面选择器。[确认按钮](../apps/web/src/components/assistant/ForecastAction.vue)只属于本轮，操作不写入浏览器历史。再提问、切换场次或刷新后不再显示旧按钮。

[本地历史](../apps/web/src/stores/conversationStore.ts)读取旧版 `card.sources` 时，只将有效的 HTTPS 链接转成引用。已有引用优先。新回答使用 `components` 和 `citations`，不再返回旧字段 `card`。

## 同步与失败处理

- **切换页面**　手动操作与助手共用[预报状态](../apps/web/src/stores/forecastStore.ts)。同一快照内切换场次或模式时复用已有数据。跨城市时先取得目标快照，再一起提交地点、场次和模式。沿用取消信号与请求序号，阻止迟到的响应覆盖用户最新选择。
- **联动地图**　[对比卡片](../apps/web/src/components/assistant/NearbyComparison.vue)和地图通过[当前仪表盘的共享状态](../apps/web/src/composables/useComparisonMap.ts)传递选择。仅当快照、日期、早晚和模式一致时允许定位。按地点键从本地目录取坐标，复用卡片的指数与来源。滚动进入视口后沿用地图懒加载，挂载时只处理最新选择。单点居中，全部标注用 Leaflet 的 `fitBounds` 调整视野。切换预报或移除回答时清除标注。地图不可用时仍可阅读卡片。
- **流式渲染**　[助手面板](../apps/web/src/components/assistant/AssistantPanel.vue)收到第一段正文立即显示，之后用 `requestAnimationFrame` 合并同一帧内的片段。[回答组件](../apps/web/src/components/assistant/ChatTurn.vue)按累积正文解析 Markdown，支持跨片段的格式标记。用户上滑阅读时暂停自动跟随，点击「滚到最新消息」后恢复。
- **收尾与中断**　缓冲区归本次请求所有。模型改为调用工具时清除草稿。停止、失败或切换场次时取消待执行的帧。成功时以服务端完整的 `answer` 替换草稿并保存，最后一帧尚未显示也不会丢字或重复追加。

桌面和手机使用同一套[交互验收用例](evaluation.md)，覆盖键盘操作、快速切换、刷新恢复与失败重试。

# 地点、地图与数据额度

## 查询和定位

后端独立管理 [places.json](../server/data/geography/places.json)。前端通过 `GET /api/areas` 获取目录，浏览器缓存一天，过期后通过 ETag 校验。下列字段顺序仅适用于后端原始文件。每行依次为六位地点编码、上级编码、全名、简称、拼音、纬度和经度。当前版本有 34 个省级入口，共 3,588 个可选参考点。编码仅作应用内索引。直辖市可直接选区县，省直辖县级地区按目录层级展示。普通省份只用于浏览。搜索在浏览器完成，显示前 60 项，本机只保留上次选中的地点偏好，并将其置于热门城市首位，去重后最多显示 12 个地点。重名按上级地区区分，服务端不接受任意坐标。

页面状态与历史记录使用地点目录的 `key`。[预报请求](../apps/web/src/api/forecast.ts)先按 `key` 查找地点，再将六位区划编码 `code` 放入请求路径。全名和简称分别取自 `name` 和 `short`。所有时间均为北京时间。行政区参考点与实际机位可能相距较远，坐标仅用于区域预报。

## 分区底图与气象图层

| 图层 | 来源 | 复用方式 |
| --- | --- | --- |
| 陆地、水系和边界 | [Natural Earth 分区接口](../server/app/api/routes/maps.py) | 服务端按分区缓存，支持 gzip 与 ETag，浏览器缓存一天。Web 在内存中复用最近请求的六个分区 |
| 街道和地名 | OpenStreetMap | 按地图视野请求，加载失败时保留分区底图 |
| 霞光预报 | `GET /api/maps/{snapshot_id}` | 同一快照共用两套模式和多个场次的区域格点，切换模式无需重新下载 |

以深圳为例，参考点约为东经 114.06°、北纬 22.54°。经度和纬度分别除以 5 后向下取整，得到 `GET /api/maps/base/22/4`。该请求只读取服务端文件，不消耗 Open-Meteo 额度。新客户端可参照 [Web 分区计算](../apps/web/src/utils/map/baseMap.ts)和[地图接口](../apps/web/src/api/maps.ts)。

## 地图操作与数据来源

地图直接展示在拍摄建议下方。手机端单指滚动页面，双指平移和缩放地图。桌面端拖动查看周边，按住 Ctrl 或 ⌘ 滚动缩放。在预报范围内点选临时机位，标尺会从机位沿当日日出或日落方向展开。SunCalc 在浏览器内计算机位方位，火烧云指数取自区域网格插值。选点不改变顶部城市和主卡预报，可用方向键移动，靶心按钮回到当前城市。

- 地图显示所选模式的火烧云指数，默认 GFS（美国），可切换 ECMWF（欧洲）。点击「怎么选」查看使用建议。顶部色带标注各档下限和最大值 100，选点展示指数和档名。主城网格按额度补充 CAMS 的 AOD 和当地近地预报。灰纹表示缺测。关闭气象图层可以单独看底图与太阳方位。
- 顶部按城市、未结束的场次、预报模式依次排列。右侧刷新当前城市全部场次和模式，保留所选场次与模式。切换场次同步更新建议、地图、云量表和助手上下文。切换模式同步更新各场指数、当前建议、地图与云量表。
- 地图下方只展示一张逐时分层云量图，标出离日出或日落最近的整点。地图上的距离刻度只表示地表距离，无法据此确定光线能否直达机位。

地图使用 [Leaflet](https://leafletjs.com/) 处理手势和投影，通过 Canvas 与 [D3 Contour](https://d3js.org/d3-contour/contour) 叠加区域预报与等值线。气象层以 7 × 7 格点双线性插值为基础，在一个格距内融合主卡和周边地点的火烧云指数，南北间距约 55 公里，东西间距随纬度变化。放大只增加地理细节。本站未接入卫星实况或临近云图订正。

带指数的地名按当地坐标和日出日落时刻计算。点击标签可选中该参考点。取数时间或预报批次不同时，地图与重新搜索的结果可能有差异。普通选点显示插值估算。补采失败时仍可查看基础格点色带。

地图进入视口时浏览器按视野向 [OpenStreetMap](https://www.openstreetmap.org/copyright) 请求底图瓦片，服务方可见瓦片范围、IP 和站点来源。瓦片请求不携带拍摄助手的匿名 Cookie。此公共服务没有可用性保证，部署前核对[瓦片使用政策](https://operations.osmfoundation.org/policies/tiles/)。瓦片不可用时保留本地底图。

区域图采用 [Natural Earth](https://www.naturalearthdata.com/) 公共领域底图。550 nm AOD 和近地 PM2.5 预报来自 [CAMS Global 经 Open-Meteo 分发的空气质量数据](https://open-meteo.com/en/docs/air-quality-api)。云量预报来自 [Open-Meteo](https://open-meteo.com/) 的 GFS Global、ECMWF IFS 0.25°，太阳位置通过 [Astral](https://astral.readthedocs.io/) 计算。摄影气象文档保留原始资料链接。公开运营前按实际用途核对[数据服务条款](https://open-meteo.com/en/terms)与额度。

## 上游成本

按 [Open-Meteo 的调用计算规则](https://github.com/open-meteo/open-meteo/blob/main/docs/api-rate-limiting.md) 估算。现有每组请求覆盖三天，变量与模式组合至多八项。批量请求的额度按地点数累加。扩充变量、模式或天数时需复核估算逻辑。

| 操作 | 未命中缓存时的预报额度 |
| --- | --- |
| 浏览目录、输入搜索词、切换日期或朝晚霞 | 0 |
| 选定地点 | 云量、近地天气、空气质量各取本地 1 点，另查四场太阳方向近远云量，最多 8 个方向点，重复坐标只取一次 |
| 地图进入视口或用户主动查看 | 云量、空气质量、近地天气各 49 个规则点，另各补采最多 40 个周边地点。先保留最多 5 个[助手候选](agent.md)，其余名额依次取全图内的地级市、县市和城区。另查网格外的太阳方向云量，每批最多 49 点。按上游参数和坐标复用重叠点 |
| 移动或缩放地图 | 0。直接重绘当前城市已加载的预报图层 |
| 切换 ECMWF / GFS | 0。两种模式共用预报请求 |

地图进入可视区时立即并行请求底图和主城基础云量。当返回值为 `preview=true` 且地图停留在视口内 1 秒时，再补充辅助天气和周边地名。命中完整缓存时跳过补采。补采失败保留基础图，显示重试入口。限流等待时间为 1 到 60 秒时，在可视区内自动重试一次。区域太阳位置、方向格和逐点指数在线程池计算，异步取数和缓存维护留在事件循环。缩放、平移和切换场次均复用当前区域格点。街道底图由浏览器按视野请求 OpenStreetMap，单独计算流量。

## 预报更新策略

- [批次检查](../server/app/infrastructure/runs.py)由访问触发，单进程全国共享，每 10 分钟最多检查一轮四份元数据。空闲时不轮询，不预取全国数据。按 [Open-Meteo 的批次说明](https://open-meteo.com/en/docs/model-updates)，可用时间后再留 10 分钟供镜像同步。元数据请求不计入本站预报额度估算。
- 普通查询和手动刷新按地点合并并发，复用数据库中今明两天的四场预报。GFS 两种分辨率就绪后一起切换，GFS 和 ECMWF 共用一个天气请求，任一更新时重新获取这一组。CAMS 单独更新 AOD 和 PM2.5。能见度、降水概率和雾使用组合预报，正常情况下按需每 15 分钟更新一次，默认仅消耗 1 个地点额度。
- 批次缺失、异常或超过两个发布周期时，单点云量回退到 `FORECAST_TTL`（默认 15 分钟），空气质量和区域云量回退到 1 小时，区域近地天气单独使用 FORECAST_TTL。北京时间跨日后重新获取三天窗口。
- [格点缓存](../server/app/infrastructure/sky_cache.py)按接口、参数和坐标复用重叠格点，每进程最多保留 3,000 个点。目标整点有有效 AOD 或 PM2.5 就保留读数。仅用缓存的地图预览可读取部分结果。主动取数时，只有目标整点的两项读数都齐全才算命中，缺测坐标单独补查。
- [区域图缓存](../server/app/services/region.py)按快照 ID 合并页面与 Agent 的请求，每进程最多保留 32 份，有效期由 `FORECAST_TTL` 控制。完整图可满足预览请求，预览图不能直接替代完整图。图层标注所用云量格点中最早的获取时间。

### 更新失败时如何取舍

同一进程按地点共享正在执行的刷新任务。若云量接口返回 503，同时等待的请求会收到同一份降级结果。任务结束后释放，下一次独立查询可以重试云量。仅辅助来源失败时，同一快照通常等待 60 秒再试。其他来源到期或旧值到期时可提前刷新。

| 来源 | 接受新值的条件 | 取数失败或响应不完整时 |
| --- | --- | --- |
| 云量与风速 | 至少一个未结束场次的参考整点有一套模式的完整低、中、高云量 | 仅有已结束场次的云量时整批回退。复用缓存也检查场次结束时间。无可用旧云量时停止估算指数 |
| 近地天气 | 能见度和雾取最近整点，降水类型和概率取覆盖日出或日落的小时结束时刻。检查单位、数值类型和范围 | 按场次逐字段保留有效旧值。明确无降水可以清除旧雷暴。无云量时仍持久化新取得的近地天气 |
| 空气质量 | AOD 和 PM2.5 在场次整点分别校验，允许有效零值 | 缺字段时保留有效部分。即使首次查询没有旧值，退避后再次查询也会补查，不必等 CAMS 发布下一批。空响应不更新取数时间 |

[缓存策略](../server/app/services/forecast_cache.py)只对故障回退使用当天不足两小时的旧值。正常按发布批次复用的资料不受这个上限约束。云量、近地天气与空气质量分别记录在 `cloud_at`、`surface_at` 和 `frames[].air_at`。部分更新时，场次的 `carried_at` 保留各个旧字段的原始取数时间。

- `stale_sources` 标记仍在沿用旧读数的来源，`stale_at` 给出每个来源最早的沿用时间。
- `stale_until` 取最早沿用时间加两小时。服务端在取数完成后合并，若写库期间跨过截止线，按当前时间重新计算。到期后地图与助手拒绝旧 ID，页面会[自动刷新](frontend.md)。
- 云量不可用时，内部记录保留有效的近地天气、空气质量和原始取数时间。页面只接收天文与近地信息。云量恢复后，若空气接口仍失败，13:30 获取的空气读数可沿用到 15:30，期间更新近地天气不会延长这个期限。

## 额度保护

- 滚动分钟、小时、24 小时预算对大于 4 点的批次分别为 400、3,200、7,000，对较小请求分别为 520、4,200、8,800，使用同一计数器，为首页保留余量。收到 429 后暂停同一上游主机，按 Retry-After 秒数或默认 60 秒退避。
- 区域图后台补采在三个滚动窗口内分别预留 185 点给后续的城市查询和基础图。短期限流时页面按服务端等待时间自动重试一次，超过 60 秒保留手动重试入口。
- 这些是本服务的保护阈值。重启会重置计数器，其他进程和同一公网 IP 上的其他客户端也可能消耗额度。多进程部署需改用共享限流与缓存。上线前核对[服务条款](https://open-meteo.com/en/terms)和[实际配额](https://open-meteo.com/en/pricing)。

## 数据更新

日常开发与部署直接使用仓库内的目录和底图。更新数据时将以下文件放到 `.cache/geo/`，保留对应来源的许可说明。

- [AreaCity](https://github.com/xiangyuecn/AreaCity-JsSpider-StatsGov) 版本 `2025.251231.260403`，解压三级区划和中心点为 `ok_data_level3.csv`、`ok_geo.csv`。[许可](../server/data/geography/licenses/AreaCity-LICENSE.txt)
- [Taiwan Atlas](https://github.com/dkaoster/taiwan-atlas) 的 npm 包 `taiwan-atlas@2021.9.20` 中的 `package/towns-10t.json`，用最大多边形内部点补齐缺失坐标。[许可](../server/data/geography/licenses/TaiwanAtlas-LICENSE.txt)
- [DataV 地理数据](https://datav.aliyun.com/portal/school/atlas/area_selector) 的[香港](https://geo.datav.aliyun.com/areas_v3/bound/810000_full.json)和[澳门](https://geo.datav.aliyun.com/areas_v3/bound/820000_full.json)区名与中心点，分别保存为 `810000.json` 和 `820000.json`。发布时需按用途核对数据授权。
- [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/) 1:1000 万公共领域底图。下载 10m 的 land、lakes、rivers_lake_centerlines、admin_1_states_provinces_lines 压缩包，去掉文件名开头的 `ne_10m_`。脚本生成带边缘余量的 5° 分区，访问时只加载当前分区。

```sh
server/.venv/bin/pip install --target .cache/geo/tools pyshp==3.2.0 shapely==2.2.0 opencc-python-reimplemented==0.1.7 pypinyin==0.56.0
PYTHONPATH=.cache/geo/tools server/.venv/bin/python server/scripts/build_places.py .cache/geo
make check
```

更新时检查编码变更、重名情况和坐标覆盖。分区底图输出至 `server/data/geography/tiles/`。更新后重启服务以刷新内存缓存，运行 `make test` 检查所有可选地点对应的分区。

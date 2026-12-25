# 地点目录与额度保护

## 查询和定位

前后端共用 [places.json](../data/places.json)。每行依次为六位地点编码、上级编码、全名、简称、拼音、纬度和经度。当前版本有 34 个省级入口，共 3,588 个可选参考点。编码仅作应用内索引。直辖市可直接选区县，省直辖县级地区按目录层级展示。普通省份只用于浏览。搜索在浏览器完成，显示前 60 项，本机只保留上次选中的地点偏好，并将其置于热门城市首位，去重后最多显示 12 个地点。重名按上级地区区分，服务端不接受任意坐标。

苏州、上海、杭州沿用原缓存键与预报参考点，兼容已有对话。其余区域用编码区分。所有时间均为北京时间。行政区参考点可能与实际拍摄地相距较远。坐标来自多种公开数据，存在坐标系偏移和版本差异，适合区域预报，不用于导航或确定行政边界。

## 上游成本

按 [Open-Meteo 的调用计算规则](https://github.com/open-meteo/open-meteo/blob/main/docs/api-rate-limiting.md) 估算。现有每组请求覆盖三天，变量与模式组合至多八项。批量请求的额度按地点数累加。扩充变量、模式或天数时需复核估算逻辑。

| 操作 | 未命中缓存时的预报额度 |
| --- | --- |
| 浏览目录、输入搜索词、切换日期或朝晚霞 | 0 |
| 选定地点 | 两个单点天气请求，加一组空气质量请求。本地和六场太阳方向相邻格去重，通常共 5 次 |
| 地图停留在视口或用户操作地图 | 云量和鲜艳度共用一次批量请求，最多 49 次。高、中、低云和两种模式共用结果 |
| 切换 ECMWF / GFS | 0。两种模式共用预报请求，地图不再请求区域 AOD |
| 助手补查约 60 公里外的云量 | 每个新方向参考点 1 次，独立于模型用量 |

地图可见面积达到 55% 并持续 650 毫秒后自动加载区域预报。直接操作地图可提前加载。与原先点击弹窗才加载相比，只看首页也可能触发区域查询。缩放、平移、读数、切换预报模式和切换场次均复用当前区域格点。街道底图由浏览器按视野请求 OpenStreetMap，单独计算流量。

首次访问新地区并查看地图通常约 54 次，含本地空气质量参考点。区域 AOD 接口仅保留兼容。

## 预报更新策略

- [批次检查](../app/infra/runs.py)由访问触发，单进程全国共享，每 10 分钟最多检查一轮四份元数据。空闲时不轮询，不预取全国数据。按 [Open-Meteo 的批次说明](https://open-meteo.com/en/docs/model-updates)，可用时间后再留 10 分钟供镜像同步。元数据请求不计入本站预报额度估算。
- 普通查询和手动刷新按地点合并并发，复用数据库中的三天预报。GFS 两种分辨率就绪后一起切换，GFS 和 ECMWF 共用一个天气请求，任一更新时重新获取这一组。CAMS 单独更新 AOD 和 PM2.5。能见度、降水概率和雾使用组合预报，按需每 15 分钟最多更新一次，默认仅消耗 1 个地点额度。
- 批次缺失、异常或超过两个发布周期时，单点云量回退到 `FORECAST_TTL`（默认 15 分钟），空气质量和区域图回退到 1 小时，方向补查回退到 15 分钟。北京时间跨日后重新获取三天窗口。
- [格点缓存](../app/infra/sky_cache.py)按接口、参数和坐标区分，在同一进程内最多保留 3,000 个点。区域图和方向补查按批次复用，重叠的点合并请求。区域图按所用格点中最早的获取时间标注。进程重启或格点被淘汰后需重新取图。

## 额度保护

- 滚动分钟、小时、24 小时预算对大于 4 点的批次分别为 400、3,200、7,000，对较小请求分别为 520、4,200、8,800，使用同一计数器，为首页保留余量。收到 429 后暂停同一上游主机，按 Retry-After 秒数或默认 60 秒退避。
- 这些是本服务的保护阈值。重启会重置计数器，其他进程和同一公网 IP 上的其他客户端也可能消耗额度。多进程部署需改用共享限流与缓存。上线前核对[服务条款](https://open-meteo.com/en/terms)和[实际配额](https://open-meteo.com/en/pricing)。

## 数据更新

日常开发与部署直接使用仓库内的目录和底图。更新数据时将以下文件放到 `.cache/geo/`，保留对应来源的许可说明。

- [AreaCity](https://github.com/xiangyuecn/AreaCity-JsSpider-StatsGov) 版本 `2025.251231.260403`，解压三级区划和中心点为 `ok_data_level3.csv`、`ok_geo.csv`。[许可](../data/AreaCity-LICENSE.txt)
- [Taiwan Atlas](https://github.com/dkaoster/taiwan-atlas) 的 npm 包 `taiwan-atlas@2021.9.20` 中的 `package/towns-10t.json`，用最大多边形内部点补齐缺失坐标。[许可](../data/TaiwanAtlas-LICENSE.txt)
- [DataV 地理数据](https://datav.aliyun.com/portal/school/atlas/area_selector) 的[香港](https://geo.datav.aliyun.com/areas_v3/bound/810000_full.json)和[澳门](https://geo.datav.aliyun.com/areas_v3/bound/820000_full.json)区名与中心点，分别保存为 `810000.json` 和 `820000.json`。发布时需按用途核对数据授权。
- [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/) 1:1000 万公共领域底图。下载 10m 的 land、lakes、rivers_lake_centerlines、admin_1_states_provinces_lines 压缩包，去掉文件名开头的 `ne_10m_`。脚本生成带边缘余量的 5° 分区，访问时只加载当前分区。

```sh
.venv/bin/pip install --target .cache/geo/tools pyshp==3.2.0 shapely==2.2.0 opencc-python-reimplemented==0.1.7 pypinyin==0.56.0
PYTHONPATH=.cache/geo/tools .venv/bin/python scripts/build_places.py .cache/geo
make check
```

更新时检查编码变更、重名情况、坐标覆盖及历史地点编码兼容性。底图输出至 `web/public/geo/`，与目录一同发布。

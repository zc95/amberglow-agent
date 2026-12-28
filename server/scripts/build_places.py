"""离线生成地点索引和分区底图。输入文件及构建依赖见 docs/locations.md。"""

import csv
import json
import sys
from pathlib import Path

import shapefile
from opencc import OpenCC
from pypinyin import lazy_pinyin
from shapely import make_valid
from shapely.geometry import Polygon, box, shape
from shapely.strtree import STRtree

GEOGRAPHY = Path(__file__).resolve().parents[1] / "data/geography"
DIRECT = {"11", "12", "31", "50", "81", "82"}


def taiwan_points(source):
    topology = json.loads((source / "package/towns-10t.json").read_text())
    transform = topology["transform"]
    sx, sy = transform["scale"]
    ox, oy = transform["translate"]
    arcs = []
    for arc in topology["arcs"]:
        x = y = 0
        line = []
        for dx, dy in arc:
            x += dx
            y += dy
            line.append((x * sx + ox, y * sy + oy))
        arcs.append(line)
    cc = OpenCC("t2s")
    points = {}
    for level in ("towns", "counties"):
        for g in topology["objects"][level]["geometries"]:
            names = g["properties"]
            key = cc.convert(names["COUNTYNAME"] + names.get("TOWNNAME", ""))
            polygons = g["arcs"] if g["type"] == "MultiPolygon" else [g["arcs"]]

            def outline(rings):
                return Polygon(
                    [
                        p
                        for idx in rings[0]
                        for p in (arcs[idx] if idx >= 0 else reversed(arcs[~idx]))
                    ]
                )

            p = max(map(outline, polygons), key=lambda poly: poly.area).representative_point()
            points[key] = (p.x, p.y)
    return points


# 与服务端共用地理数据目录，离线生成时无需加载应用配置。
def build(source):
    csv.field_size_limit(50_000_000)

    def rows(name):
        with (source / name).open(encoding="utf-8-sig") as file:
            yield from csv.DictReader(file)

    points = {
        i["id"]: tuple(map(float, i["geo"].split()))
        for i in rows("ok_geo.csv")
        if i["geo"] != "EMPTY"
    }
    tw = taiwan_points(source)
    entries = {i["id"]: i for i in rows("ok_data_level3.csv")}
    out = {}

    def add(code, parent, name, short, py, point):
        lon, lat = point
        assert 3 < lat < 55 and 72 < lon < 136 and code not in out, (code, name, point)
        out[code] = [code, parent, name, short, py, round(lat, 4), round(lon, 4)]

    for key, row in entries.items():
        prov = key[:2]
        level = int(row["deep"])
        code = row["ext_id"][:6]
        if prov == "91" or (prov in DIRECT and level == 1) or code in out:
            continue
        name = row["ext_name"]
        parent = (
            ""
            if not level
            else prov + "0000"
            if prov in DIRECT
            else entries[row["pid"]]["ext_id"][:6]
        )
        if prov == "71" and level:
            point = tw[(entries[row["pid"]]["ext_name"] if level == 2 else "") + name]
        else:
            point = points[key]
        add(code, parent, name, row["name"], row["pinyin"], point)
    for region in ("810000", "820000"):
        for feature in json.loads((source / f"{region}.json").read_text())["features"]:
            p = feature["properties"]
            name = p["name"]
            add(str(p["adcode"]), region, name, name, " ".join(lazy_pinyin(name)), p["center"])
    assert all(not row[1] or row[1] in out for row in out.values())
    GEOGRAPHY.mkdir(parents=True, exist_ok=True)
    (GEOGRAPHY / "places.json").write_text(
        json.dumps(list(out.values()), ensure_ascii=False, separators=(",", ":"))
    )
    print("locations", len(out))
    return out.values()


# 面要保留外环和内部孔洞，线只保留路径。复合几何对象拆开后分别提取坐标。
def coordinates(geom, polygons):
    def points(line):
        return [[round(x, 4), round(y, 4)] for x, y, *_ in line.coords]

    if geom.is_empty:
        return []
    if polygons and geom.geom_type == "Polygon":
        return [[points(geom.exterior), *[points(hole) for hole in geom.interiors]]]
    if not polygons and geom.geom_type == "LineString":
        return [points(geom)]
    return [item for part in getattr(geom, "geoms", []) for item in coordinates(part, polygons)]


# 底图分区单独存放，避免覆盖地点目录和许可文件。
def tiles(source, places):
    output = GEOGRAPHY / "tiles"
    output.mkdir(parents=True, exist_ok=True)
    layers = {}
    for name, filename in {
        "land": "land",
        "lakes": "lakes",
        "rivers": "rivers_lake_centerlines",
        "boundaries": "admin_1_states_provinces_lines",
    }.items():
        with shapefile.Reader(str(source / f"{filename}.zip")) as reader:
            data = []
            for feature in reader.iterShapes(bbox=(68, 0, 140, 58)):
                if not feature.shapeType:
                    continue
                geom = shape(feature.__geo_interface__)
                if not geom.is_valid:
                    geom = make_valid(geom)
                data.append(geom.simplify(0.007))
            layers[name] = STRtree(data)
    for x, y in sorted({(int(r[6] // 5), int(r[5] // 5)) for r in places}):
        clip = box(x * 5 - 2.2, y * 5 - 2, x * 5 + 7.2, y * 5 + 7)
        tile = {}
        for name, tree in layers.items():
            tile[name] = [
                piece
                for idx in tree.query(clip)
                for piece in coordinates(
                    tree.geometries[idx].intersection(clip), name in ("land", "lakes")
                )
            ]
        (output / f"{x}-{y}.json").write_text(json.dumps(tile, separators=(",", ":")))


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    places = build(folder)
    tiles(folder, places)

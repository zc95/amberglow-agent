"""离线对比同一批问题的检索排名和延迟。只读知识库，不调用聊天模型。"""

import argparse
import asyncio
from statistics import median
from time import perf_counter

from app.agent.rag.release import Release, read_release
from app.agent.rag.search import DEFAULT_TOP_K, MODES, search
from app.core.config import settings
from app.db.session import engine

# 每行是问题、预期来源、能支持答案的原文片段（多项时命中任一即可）。使用原文而非数据库自增 ID，重建库后仍能复跑。
# 这里只放离线验收数据，线上检索不读取题目，也不根据型号指定某份文档。
CASES = [
    ("A065 拍花哪端更大？", "lens-models.md", "1∶2.6"),
    ("SEL50F14GM 切到手动能更靠近吗？", "lens-models.md", "0.38 米"),
    ("A7M4 固定 ISO 怎么包围曝光？", "camera-models.md", "连续阶段曝光"),
    ("R6M2 按一次 AEB 为啥只出来一张？", "camera-models.md", "单拍驱动"),
    ("理光 GR IV 的完全按下快拍和半按快门有什么区别？", "ricoh-gr-iv-focus.pdf", "一下子完全按下"),
    (
        "GR IV 哪些模式用不了完全按下快拍？",
        "ricoh-gr-iv-focus.pdf",
        "以下模式下无法使用。\n• M 模式",
    ),
    ("ND64 曝光时间要乘多少？", "accessories.md", "ND64 减 6 档"),
    ("装了 CPL 怎么保留湖面上的山？", "accessories.md", "拍山的倒影"),
    (
        "AOD 很低但有雾，能拍清远山吗？",
        "photography_weather.md",
        "低层雾和近地面颗粒物",
        "15 公里外的山脊",
    ),
    ("火烧云指数 80 是八成概率吗？", "photography_weather.md", "不能解读为出现概率"),
    ("HDR 合成时被风吹动的树叶有两层，怎么处理？", "postprocessing.md", "去重影叠加"),
    ("Photoshop 焦点堆栈需要先对齐吗？", "postprocessing.md", "自动混合图层"),
    ("防抖都打开了，孩子跑起来还是拍糊了", "settings.md", "手脚出现拖影"),
    ("车灯拉出来一截一截的，怎么让它接起来？", "techniques.md", "轨迹长度"),
    ("海边想把浪花拍得像薄纱一样，怎么调？", "techniques.md", "浪花纹理"),
    ("插了两张卡是不是每张照片都有两份？", "accessories.md", "接力记录"),
    ("拍夜景想让路灯变成一颗颗小星星", "techniques.md", "星芒"),
    ("傍晚拍延时，一会黄一会蓝怎么办？", "settings.md", "固定色温"),
]


# 留出另外一组问题复核，避免只在上面这组调参题上比较效果。
HOLDOUT = [
    ("A7M3 在室内开静音拍出来有条纹，怎么排查？", "camera-models.md", "关闭 Silent Shooting"),
    ("SEL35F18F 买多大的保护镜？", "lens-models.md", "55 mm 滤镜"),
    ("GND 拍山脊选软边还是硬边？", "accessories.md", "山脊起伏"),
    ("Lightroom 只备份目录，原片也能恢复吗？", "postprocessing.md", "备份目录并不会"),
    ("太阳两边各有一个发亮的小太阳，是什么？", "photography_weather.md", "可能是幻日"),
    ("相机已经架稳了，风吹着背带会不会影响成片？", "accessories.md", "背带在风中"),
]


async def evaluate(mode: str, release: Release | None = None) -> None:
    # 发布评估与网页共用阈值、候选数和固定清单。离线对照仍允许测试待发布资料。
    limit = DEFAULT_TOP_K if release else 8
    options = {"mode": mode}
    if release:
        options.update(
            document_ids=release.document_ids, min_similarity=settings.rag_min_similarity
        )
    # 先预热一次，再计入问题编码、数据库查询、融合和可选的重排时间。
    await search(CASES[0][0], limit, **options)
    ranks, times = [], []
    for query, source, *evidence in CASES + HOLDOUT:
        start = perf_counter()
        hits = await search(query, limit, **options)
        times.append((perf_counter() - start) * 1000)
        # 在线先截取候选再过滤，不能用过滤后的前 8 条推算在线前 3 条。
        rank = next(
            (
                i
                for i, hit in enumerate(hits, 1)
                if hit.source == source and any(phrase in hit.body for phrase in evidence)
            ),
            None,
        )
        ranks.append(rank)
        print(f"{mode:7}  {rank or '–'}  {query}")
    for group, results in (
        ("调参", ranks[: len(CASES)]),
        ("留出", ranks[len(CASES) :]),
        ("总计", ranks),
    ):
        cutoffs = (1, limit) if release else (1, 3, 8)
        counts = [sum(r is not None and r <= k for r in results) for k in cutoffs]
        print(f"{mode} {group} {len(results)} 题，前 {'/'.join(map(str, cutoffs))} 命中 {counts}")
    print(f"{mode} 预热后中位耗时 {median(times):.1f} ms")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rerank", action="store_true", help="额外加载交叉编码器评估重排")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--published", action="store_true", help="按网页配置评估当前发布版")
    target.add_argument("--release", type=int, help="按网页配置评估指定发布版")
    args = parser.parse_args()
    try:
        if args.published or args.release is not None:
            release = await read_release(args.release)
            if release is None:
                raise SystemExit("找不到兼容的发布版本，请检查数据库、版本号、切分规则和模型。")
            mode = "rerank" if args.rerank or settings.rag_rerank else "hybrid"
            print(f"发布版 v{release.id} · {mode} · 最低相似度 {settings.rag_min_similarity}")
            await evaluate(mode, release)
            return
        for mode in MODES:
            if mode != "rerank" or args.rerank:
                await evaluate(mode)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

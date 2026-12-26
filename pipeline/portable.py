"""Export a read-only gallery, never the working directory or a resume snapshot."""

from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

from decision.contract import read, require
from .files import load
from .gallery import build, study_file
from .display import _exclusive, _valid_outputs, _finals

GUIDE = """BrickNet Extend · 可动积木车

请先完整解压，再用 Edge 或 Chrome 打开最外层 index.html。无需联网、Python 或模型权重。
所有相对路径请保持不变。在压缩软件的预览窗口中直接打开网页可能看不到图片。

点击车辆查看本次任务。切换到“三维模型”后，可以旋转、拆解或按轮组与碰撞对定位。
选中不同版本进行对照。“推行回放”来自仿真。可用性取决于报告和浏览器对 WebGL 的支持。
“验证视图”使用小图测量。高清图用于展示。图文分、车身主色和 13 项机械必检分开记录。
编号从 0 开始。各版本的编号独立，零件清单在入选版本中提供。
模型仿真仍需实物验证。这个压缩包只供查看和导出，不含继续运行所需的快照。
"""


def _outputs(folder, engine):
    for path in ("index.html", "README.md", "pool.json", "decision.json"):
        yield path
    for cid, car in engine.pool.candidates.items():
        require(re.fullmatch(r"C[0-9]+", cid), "候选号无效")
        compare = f"compare-{cid}.html"
        if (folder / compare).is_file():
            yield compare
        for row in car["versions"].values():
            place = f"{cid}/v{row['version']}"
            yield place + "/model.ldr"
            if row["sequence"]:
                yield place + "/model.path"
            if row.get("local") and (folder / place / "stage-one.json").is_file():
                yield place + "/stage-one.json"
            for rid, entry in row["requests"].items():
                require(re.fullmatch(r"[A-Za-z0-9_-]+", rid), "请求号无效")
                yield f"requests/{rid}.json"
                if not entry.get("report"):
                    continue
                yield f"reports/{rid}.json"
                for base in (f"reports/{rid}.views", f"verifier/{rid}/report.views"):
                    for stem in ("xp_zp", "xp_zm", "xm_zp", "xm_zm"):
                        filename = f"{base}/{stem}.png"
                        if (folder / filename).is_file():
                            yield filename
    for row in _finals(engine):
        stem = f"accepted/{row['candidate_id']}-v{row['version']}"
        yield stem + ".ldr"
        for suffix in (".glb", "-roll.glb", "-parts.csv"):
            if (folder / (stem + suffix)).is_file():
                yield stem + suffix
    if (folder / "display.json").is_file():
        yield "display.json"
    result = read(folder / "decision.json")
    items = list(result.get("display", []))
    if result.get("review_preview"):
        items.append(result["review_preview"])
    for item in items:
        if item.get("status") != "READY":
            continue
        require(_valid_outputs(folder, item), "渲染记录与文件不一致，请重新生成展示图")
        for key in ("image_path", "scene_path"):
            if item.get(key):
                yield item[key]
        yield from item.get("view_paths", {}).values()
        record = item["job"] + ("/preview.json" if item["quality"] == "standard" else "/render.json")
        if (folder / record).is_file():
            yield record


def package(root, target, *, include_study=False):
    root, target = Path(root).resolve(), Path(target).absolute()
    require(
        target.suffix.lower() == ".zip" and not target.exists() and not target.is_symlink(),
        "请指定一个不存在的 .zip 文件",
    )
    page = build(root, include_study=include_study)
    target.parent.mkdir(parents=True, exist_ok=True)

    def include(path, base):
        require(
            not path.is_symlink()
            and path.is_file()
            and path.resolve() == path
            and path.resolve().is_relative_to(base),
            "文件丢失或输出路径越界 " + str(path),
        )
        compression = ZIP_STORED if path.suffix in (".png", ".blend") else ZIP_DEFLATED
        bundle.write(path, path.relative_to(root).as_posix(), compress_type=compression)

    with NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        partial = Path(temp.name)
    try:
        with ZipFile(partial, "w", compression=ZIP_DEFLATED, compresslevel=5) as bundle:
            include(page, root)
            guide = GUIDE
            if include_study:
                include(study_file(root), root)
                guide += "\n首页右上角可打开生成对照实验，按车型筛选或下载通过机械复验的 LDraw。\n展示任务和实验样本分别统计，首页车辆数量不能用于计算实验成功率。\n"
            bundle.writestr("阅读说明.txt", guide.encode("utf-8-sig"))
            for folder in sorted(root.iterdir()):
                if not (folder / "state.json").is_file():
                    continue
                require(
                    folder.resolve() == folder and folder.name not in ("..", ".") and "\\" not in folder.name,
                    "任务目录无效",
                )
                with _exclusive(folder):
                    engine = load(folder)
                    for name in sorted(set(_outputs(folder, engine))):
                        include(folder / name, folder)
        with ZipFile(partial) as archive:
            require(archive.testzip() is None, "展示压缩包校验失败")
        # Use exclusive creation even if another writer appeared during export.
        with partial.open("rb") as source, target.open("xb") as dest:
            shutil.copyfileobj(source, dest)
    finally:
        partial.unlink(missing_ok=True)
    return target

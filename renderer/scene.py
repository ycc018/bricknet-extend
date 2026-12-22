"""Blender Cycles 展示场景。独立进程中为同一装配创建六个相机。"""

import bpy
import numpy as np
from bricknet_render import render as br
from mathutils import Matrix, Vector

from .camera import DIRECTIONS, frame
from .model import load_model, placements


def studio(scene, points, background):
    scene.world = bpy.data.worlds.new("Studio")
    # 相机看到的背景与照亮模型的环境光分开，换白底时不改变零件的曝光。
    tree = scene.world.node_tree
    rays = tree.nodes.new("ShaderNodeLightPath")
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.inputs[1].default_value = (0.34, 0.37, 0.42, 1)
    mix.inputs[2].default_value = (64, 64, 64, 1) if background == "white" else (0.9, 1, 1.15, 1)
    tree.links.new(rays.outputs["Is Camera Ray"], mix.inputs[0])
    tree.links.new(mix.outputs[0], tree.nodes["Background"].inputs["Color"])
    scene.render.film_transparent = background == "transparent"
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"

    low, high = points.min(axis=0), points.max(axis=0)
    center = Vector((low + high) / 2)
    scale = float(np.linalg.norm(high - low)) / 15
    # 距离与发光面宽度随模型缩放，功率按距离平方调整。
    for name, offset, watts, size in (
        ("Key", (8, -8, 12), 1800, 10),
        ("Rim", (-8, 5, 10), 2150, 8),
        ("Fill", (5, 9, 4), 950, 7),
    ):
        light = bpy.data.lights.new(name, "AREA")
        light.shape = "DISK"
        light.energy = watts * scale ** 2
        light.size = size * scale
        obj = bpy.data.objects.new(name, light)
        scene.collection.objects.link(obj)
        obj.location = center + Vector(offset) * scale
        obj.rotation_euler = (center - obj.location).to_track_quat("-Z", "Y").to_euler()


def cameras(scene, points):
    result = {}
    aspect = scene.render.resolution_x / scene.render.resolution_y
    for name in DIRECTIONS:
        data = bpy.data.cameras.new(name)
        data.lens = 60
        data.sensor_fit = "HORIZONTAL"
        matrix, width = frame(points, name, aspect, data.lens, data.sensor_width)
        depth = (matrix[:3, 3] - points) @ matrix[:3, 2]
        data.clip_start = depth.min() / 10
        data.clip_end = depth.max() * 10
        if name != "perspective":
            data.type = "ORTHO"
            data.ortho_scale = width
        camera = bpy.data.objects.new(name, data)
        scene.collection.objects.link(camera)
        camera.matrix_world = Matrix(matrix)
        result[name] = camera
    return result


def render(model, glb_dir, output, quality, views, background, device):
    parts = placements(model, glb_dir)
    width, height, samples = quality
    options = br.RenderOptions(str(model), str(glb_dir), str(output), samples=samples,
                               resolution=f"{width}x{height}", device=device.upper(),
                               ground_mode="VISIBLE" if background == "studio" else "NONE",
                               ground_color=(0.56, 0.62, 0.69), save_blend=str(output / "model.blend"))
    br.clear_scene()
    scene = bpy.context.scene
    br.configure_render(options)
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA" if background == "transparent" else "RGB"
    if background == "white":
        scene.render.dither_intensity = 0  # 纯白区域不掺入 254 灰点
    objects, points = load_model(options, parts)
    ground = br.add_ground(options, objects, bounds=(points.min(axis=0), points.max(axis=0)))
    studio(scene, points, background)
    rig = cameras(scene, points)

    output.mkdir(parents=True, exist_ok=True)
    print(f"{model.name} · {len(parts)} 件 · {width} × {height} · {samples} samples", flush=True)
    # 主图最后渲染并保留为打开场景时的活动相机。
    for name in reversed(views):
        scene.camera = rig[name]
        if ground is not None:
            ground.hide_render = name != "perspective"
        # 直接保存到文件，避免 Blender 将调用方路径中的花括号解释为模板变量。
        scene.render.filepath = f"//{name}.png"
        bpy.ops.render.render()
        image = output / f"{name}.png"
        bpy.data.images["Render Result"].save_render(str(image), scene=scene)
        print(image, flush=True)

    bpy.context.preferences.filepaths.file_preview_type = "NONE"
    br.save_blend(options)

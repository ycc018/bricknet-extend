"""根据模型在相机坐标系内的投影取景。Blender 中 +X 为车头，+Z 向上。"""

import numpy as np


DIRECTIONS = {
    "perspective": (1, -1.42, 0.78),
    "front": (1, 0, 0), "rear": (-1, 0, 0),
    "left": (0, 1, 0), "right": (0, -1, 0), "top": (0, 0, 1),
}


def frame(points, view, aspect, lens=60.0, sensor=36.0, margin=1.15):
    """返回相机的世界变换和正交宽度。透视相机按每个顶点深度计算所需距离。"""
    back = np.array(DIRECTIONS[view], dtype=float)
    back /= np.linalg.norm(back)
    up = (1, 0, 0) if view == "top" else (0, 0, 1)
    right = np.cross(up, back)
    right /= np.linalg.norm(right)
    rotation = np.column_stack((right, np.cross(back, right), back))

    projected = points @ rotation
    low, high = projected.min(axis=0), projected.max(axis=0)
    center = (low + high) / 2
    span = high - low
    width = margin * max(span[0], aspect * span[1])
    if view == "perspective":
        # 两侧视锥平面分别贴近最外侧的点，并给四周保留相同的构图余量。
        tangent = sensor / (2 * lens * margin * np.array([1, aspect]))
        xy, offset = projected[:, :2], projected[:, 2:] * tangent
        lower = (xy - offset).min(axis=0)
        upper = (xy + offset).max(axis=0)
        center[:2] = (lower + upper) / 2
        center[2] = max(((upper - lower) / (2 * tangent)).max(), high[2] + 0.01 * np.linalg.norm(span))
    else:
        center[2] = high[2] + np.linalg.norm(span)
    matrix = np.eye(4)
    matrix[:3, :3] = rotation
    matrix[:3, 3] = rotation @ center
    return matrix, width

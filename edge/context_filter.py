import cv2
import numpy as np


def is_box_in_polygon(
    box: tuple[int, int, int, int],
    polygon_norm: list[list[float]],
    width: int,
    height: int,
    overlap_threshold: float = 0.20,
) -> bool:
    if not polygon_norm or len(polygon_norm) < 3:
        return False

    pts = np.array([[int(p[0] * width), int(p[1] * height)] for p in polygon_norm], dtype=np.int32)
    wx1, wy1, wx2, wy2 = box
    wx1, wy1 = max(0, wx1), max(0, wy1)
    wx2, wy2 = min(width, wx2), min(height, wy2)
    if wx2 <= wx1 or wy2 <= wy1:
        return False

    # 1. Быстрая проверка по центру рамки
    cx, cy = (wx1 + wx2) / 2.0, (wy1 + wy2) / 2.0
    if cv2.pointPolygonTest(pts, (cx, cy), False) >= 0:
        return True

    # 2. Проверка доли пересечения рамки с зоной охраны (спасает на крупных боксах)
    poly_mask = np.zeros((height, width), dtype=np.uint8)
    cv2.fillPoly(poly_mask, [pts], 1)
    roi = poly_mask[wy1:wy2, wx1:wx2]
    box_area = float((wx2 - wx1) * (wy2 - wy1))
    return (float(np.count_nonzero(roi)) / box_area) >= overlap_threshold


def boxes_overlap_or_near(box_a: tuple[int, int, int, int], box_b: tuple[int, int, int, int], margin: int = 40) -> bool:
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    return not (ax2 + margin < bx1 or bx2 + margin < ax1 or ay2 + margin < by1 or by2 + margin < ay1)


def is_security_uniform(frame: np.ndarray, person_box: tuple[int, int, int, int]) -> tuple[bool, float]:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = person_box
    pw, ph = x2 - x1, y2 - y1
    if pw < 20 or ph < 40:
        return False, 0.0

    tx1 = max(0, int(x1 + pw * 0.20))
    tx2 = min(w, int(x2 - pw * 0.20))
    ty1 = max(0, int(y1 + ph * 0.20))
    ty2 = min(h, int(y1 + ph * 0.60))

    torso = frame[ty1:ty2, tx1:tx2]
    if torso.size == 0:
        return False, 0.0

    hsv = cv2.cvtColor(torso, cv2.COLOR_BGR2HSV)
    mask_navy = cv2.inRange(hsv, np.array([100, 60, 20]), np.array([132, 255, 160]))
    mask_hivis = cv2.inRange(hsv, np.array([25, 110, 140]), np.array([65, 255, 255]))
    mask_olive = cv2.inRange(hsv, np.array([35, 45, 25]), np.array([85, 200, 120]))

    combined = cv2.bitwise_or(cv2.bitwise_or(mask_navy, mask_hivis), mask_olive)
    ratio = float(np.count_nonzero(combined)) / float(torso.shape[0] * torso.shape[1])
    return ratio >= 0.35, round(ratio, 2)


def evaluate_context(
    frame: np.ndarray,
    weapon_box: tuple[int, int, int, int],
    person_boxes: list[tuple[int, int, int, int]],
    guard_zone: list[list[float]],
    use_guard_zone: bool,
    use_uniform_filter: bool,
) -> tuple[bool, str]:
    h, w = frame.shape[:2]

    if use_guard_zone and is_box_in_polygon(weapon_box, guard_zone, w, h):
        return True, "ЗОНА ОХРАНЫ"

    if use_uniform_filter:
        for pbox in person_boxes:
            if boxes_overlap_or_near(weapon_box, pbox):
                is_uni, ratio = is_security_uniform(frame, pbox)
                if is_uni:
                    return True, f"УНИФОРМА ({int(ratio * 100)}%)"

    return False, ""
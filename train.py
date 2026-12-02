import random
import shutil
from pathlib import Path

import kagglehub
import yaml
from ultralytics import YOLO

CLASSES = [
    "Automatic Rifle",
    "Bazooka",
    "Handgun",
    "Knife",
    "Grenade Launcher",
    "Shotgun",
    "SMG",
    "Sniper",
    "Sword",
]


def prepare_dataset() -> Path:
    print("[1/3] Скачиваю датасет с Kaggle...")
    raw_dir = Path(kagglehub.dataset_download("snehilsanyal/weapon-detection-test"))
    print(f"Скачано в: {raw_dir}")

    # Собираем все пары (картинка, txt-разметка)
    img_exts = {".jpg", ".jpeg", ".png"}
    images = [p for p in raw_dir.rglob("*") if p.suffix.lower() in img_exts]
    labels_map = {p.stem: p for p in raw_dir.rglob("*.txt") if p.name.lower() != "classes.txt"}

    pairs = []
    for img_path in images:
        lbl_path = labels_map.get(img_path.stem)
        if lbl_path and lbl_path.stat().st_size > 0:
            pairs.append((img_path, lbl_path))

    print(f"Найдено валидных пар (картинка + разметка): {len(pairs)}")
    if not pairs:
        raise RuntimeError("Не нашёл размеченных картинок! Проверь структуру скачанной папки.")

    out_dir = Path(__file__).resolve().parent / "dataset_yolo"
    if out_dir.exists():
        shutil.rmtree(out_dir)

    for split in ("train", "val"):
        (out_dir / "images" / split).mkdir(parents=True, exist_ok=True)
        (out_dir / "labels" / split).mkdir(parents=True, exist_ok=True)

    random.seed(42)
    random.shuffle(pairs)
    split_idx = int(len(pairs) * 0.85)
    splits = {"train": pairs[:split_idx], "val": pairs[split_idx:]}

    for split_name, items in splits.items():
        for idx, (img_p, lbl_p) in enumerate(items):
            new_name = f"{split_name}_{idx}{img_p.suffix.lower()}"
            shutil.copy2(img_p, out_dir / "images" / split_name / new_name)
            shutil.copy2(lbl_p, out_dir / "labels" / split_name / f"{split_name}_{idx}.txt")

    yaml_path = out_dir / "data.yaml"
    yaml_data = {
        "path": str(out_dir.resolve()),
        "train": "images/train",
        "val": "images/val",
        "names": {i: name for i, name in enumerate(CLASSES)},
    }
    with yaml_path.open("w", encoding="utf-8") as f:
        yaml.dump(yaml_data, f, allow_unicode=True)

    print(f"[2/3] Датасет готов: {len(splits['train'])} train / {len(splits['val'])} val")
    return yaml_path


def main():
    yaml_path = prepare_dataset()
    print("[3/3] Запускаю обучение YOLOv8n на GPU (CUDA)...")

    model = YOLO("yolov8n.pt")
    model.train(
        data=str(yaml_path),
        epochs=50,
        imgsz=640,
        batch=16,
        device=0,         
        workers=2,         
        project="runs_weapon",
        name="yolov8_weapons",
        exist_ok=True,
    )
    print("\nГОТОВО! Лучшие веса лежат тут: runs_weapon/yolov8_weapons/weights/best.pt")


if __name__ == "__main__":
    main()
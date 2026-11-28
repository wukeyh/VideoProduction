import base64
import hashlib
import importlib.util
import re
from pathlib import Path

from src.materials.settings import MaterialSettings
from src.planning.llm import complete, parse_json_plan

WEIGHTS_NAME = "mobilenet_v3_small-047dcff4.pth"
# Common aliases make the local ImageNet object labels useful for Chinese searches.
ALIASES = {
    "car": ["汽车", "车辆"], "sports car": ["跑车", "汽车"], "minivan": ["汽车", "面包车"],
    "bus": ["巴士", "公交车"], "truck": ["卡车", "货车"], "bicycle": ["自行车"],
    "motorcycle": ["摩托车"], "airliner": ["飞机"], "ship": ["船舶"], "boat": ["船"],
    "retriever": ["狗", "犬"], "terrier": ["狗", "犬"], "shepherd": ["狗", "犬"],
    "Samoyed": ["萨摩耶", "狗", "犬"], "dog": ["狗", "犬"], "poodle": ["狗", "贵宾犬"], "cat": ["猫"], "kit fox": ["狐狸"],
    "tiger": ["老虎"], "lion": ["狮子"], "elephant": ["大象"], "bird": ["鸟"],
    "fish": ["鱼"], "butterfly": ["蝴蝶"], "horse": ["马"], "rabbit": ["兔子"],
    "laptop": ["笔记本电脑", "电脑"], "notebook": ["笔记本电脑", "电脑"],
    "desktop computer": ["台式电脑", "电脑"], "monitor": ["显示器"], "keyboard": ["键盘"],
    "cellular telephone": ["手机", "电话"], "camera": ["相机"], "microphone": ["麦克风"],
    "coffee": ["咖啡"], "pizza": ["披萨"], "banana": ["香蕉"], "apple": ["苹果"],
    "orange": ["橙子"], "flower": ["花"], "mountain": ["山", "山脉"],
    "seashore": ["海岸", "海边"], "lakeside": ["湖泊"], "volcano": ["火山"],
    "castle": ["城堡", "建筑"], "bridge": ["桥梁"], "library": ["图书馆"],
}


class MetadataVision:
    key = "metadata"

    def analyze(self, path: Path) -> dict:
        return {"description": "", "tags": [], "predictions": []}


class LocalVision:
    key = "mobilenet-v3-small-imagenet-v1"

    def __init__(self, model_dir: Path):
        self.model_dir = model_dir
        self.model = None

    def _load(self):
        import torch
        from torchvision.models import MobileNet_V3_Small_Weights, mobilenet_v3_small

        weights = MobileNet_V3_Small_Weights.IMAGENET1K_V1
        self.model_dir.mkdir(parents=True, exist_ok=True)
        # The official weights name includes its SHA-256 prefix.
        checkpoint = self.model_dir / WEIGHTS_NAME
        if checkpoint.is_file():
            with checkpoint.open("rb") as source:
                if not hashlib.file_digest(source, "sha256").hexdigest().startswith("047dcff4"):
                    raise ValueError("The cached MobileNet checkpoint failed checksum verification.")
        state = torch.hub.load_state_dict_from_url(
            weights.url, model_dir=str(self.model_dir), map_location="cpu", check_hash=True, weights_only=True,
        )
        model = mobilenet_v3_small(weights=None)
        model.load_state_dict(state)
        self.model = model.eval()
        self.transform = weights.transforms()
        self.categories = weights.meta["categories"]

    def analyze(self, path: Path) -> dict:
        import torch
        from PIL import Image

        if self.model is None:
            self._load()
        with Image.open(path) as image:
            tensor = self.transform(image.convert("RGB")).unsqueeze(0)
        with torch.inference_mode():
            values, indices = self.model(tensor).softmax(dim=1)[0].topk(5)
        predictions = [
            {"label": self.categories[index], "confidence": round(float(value), 4)}
            for value, index in zip(values.tolist(), indices.tolist(), strict=True)
        ]
        tags = []
        if predictions[0]["confidence"] >= 0.2:
            for item, category_index in zip(predictions[:3], indices.tolist()[:3], strict=True):
                if item["confidence"] < 0.08:
                    continue
                label = item["label"]
                tags.append(label)
                # ImageNet contains a contiguous set of dog and domestic cat breeds.
                if 151 <= category_index <= 268:
                    tags.extend(["dog", "狗", "犬"])
                elif 281 <= category_index <= 285:
                    tags.extend(["cat", "猫"])
                for key, translations in ALIASES.items():
                    if re.search(r"(?<![a-z])" + re.escape(key.lower()) + r"(?![a-z])", label.lower()):
                        tags.extend(translations)
        tags = list(dict.fromkeys(tags))
        description = "可见物体候选：" + "、".join(tags) if tags else ""
        return {"description": description, "tags": tags, "predictions": predictions}


class APIVision:
    def __init__(self, settings):
        self.settings = settings
        self.key = "vision-api-" + hashlib.sha256(f"{settings.base_url}|{settings.model}".encode()).hexdigest()[:16]

    def analyze(self, path: Path) -> dict:
        image = base64.b64encode(path.read_bytes()).decode("ascii")
        messages = [
            {"role": "system", "content": "Describe the visible image for media search. Return JSON with description (Chinese), tags (short Chinese and English terms). Mention visible subjects, setting and actions. Avoid unsupported inferences. Return no other content."},
            {"role": "user", "content": [
                {"type": "text", "text": "Analyze this frame."},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image}},
            ]},
        ]
        result = parse_json_plan(complete(self.settings, messages))
        description, tags = result.get("description"), result.get("tags")
        if not isinstance(description, str) or not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
            raise ValueError("Vision response requires description and a string array of tags.")
        return {"description": description.strip(), "tags": [tag.strip() for tag in tags if tag.strip()][:40], "predictions": []}


def create_vision(root: Path, settings: MaterialSettings, override: str | None = None):
    backend = override or settings.vision_backend
    model_dir = root / "cache" / "materials" / "models"
    if backend == "auto":
        if settings.vision_api.configured:
            backend = "api"
        elif (model_dir / WEIGHTS_NAME).is_file() and all(importlib.util.find_spec(name) for name in ("torch", "torchvision", "PIL")):
            backend = "local"
        else:
            backend = "metadata"
    if backend == "api":
        settings.vision_api.endpoint()
        return APIVision(settings.vision_api)
    if backend == "local":
        if not all(importlib.util.find_spec(name) for name in ("torch", "torchvision", "PIL")):
            raise RuntimeError("Local recognition requires torch, torchvision and Pillow.")
        return LocalVision(model_dir)
    if backend == "metadata":
        return MetadataVision()
    raise ValueError(f"Unknown vision backend: {backend}")

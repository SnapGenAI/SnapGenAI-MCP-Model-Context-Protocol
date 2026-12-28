"""Model registry: one entry per model, built from docs.snapgen.ai (geminigen-docs, branch main).

Adding a model means adding one entry here. Nothing else in the server changes.

Validation is deliberately permissive where the docs are ambiguous: the backend is the source of
truth, and a false local rejection is worse than a clear backend error.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .client import SnapGenError

KINDS = ("image", "video", "extend", "storyboard")


@dataclass(frozen=True)
class Param:
    type: str  # "str" | "int" | "bool"
    description: str = ""
    choices: tuple | None = None
    min: int | None = None
    max: int | None = None
    default: Any = None  # sent when the caller omits it, only if always_send
    always_send: bool = False

    def describe(self) -> dict:
        out: dict[str, Any] = {"type": self.type}
        if self.description:
            out["description"] = self.description
        if self.choices is not None:
            out["choices"] = list(self.choices)
        if self.min is not None or self.max is not None:
            out["range"] = [self.min, self.max]
        if self.default is not None:
            out["default"] = self.default
        return out


@dataclass(frozen=True)
class Refs:
    """A reference-media slot: the backend form field, a cap, and whether it takes URLs or uuids."""
    field: str
    max: int | None = None
    min: int = 0


@dataclass(frozen=True)
class ModelSpec:
    id: str
    family: str
    kind: str
    endpoint: str  # path under /uapi/v1
    summary: str
    send_model: str | None = None  # value for the `model` form field; None = endpoint takes no model field
    params: dict[str, Param] = field(default_factory=dict)
    image_urls: Refs | None = None
    history: Refs | None = None  # uuids of previous generations (images, or the video to extend)
    video_urls: Refs | None = None
    audio_urls: Refs | None = None
    max_total_refs: int | None = None
    exclusive_refs: bool = False  # only one kind of reference (URLs OR history uuids) per request
    min_prompt_len: int = 1
    max_prompt_len: int | None = None
    takes_prompt: bool = True  # False: the route has no prompt field (draft upgrades)
    # Frames mode: when the option frame_mode[0] equals frame_mode[1], image URLs go to the single fields frame_fields
    # (start, last) instead of the reference lists, and no other images or videos are allowed.
    frame_fields: tuple[str, str] | None = None
    frame_mode: tuple[str, str] = ("mode", "frames")
    frame_audio: bool = False  # reference audios may accompany the frames
    premium: bool = False
    pricing: str = ""  # how the charge is computed; the numbers come from the live price list (pricing.py)
    notes: str = ""
    # Name of the model in the public price list when it differs from send_model / id. The list holds one row per
    # `<price_name>` or `<price_name>_<mode>`.
    price_name: str | None = None
    # What one listed price buys when the list's own price_unit is misleading: Kling always charges
    # duration x price, and storyboards charge one grok-video clip price per scene.
    price_per: str | None = None
    # Price-list row suffixes (`<price_name>_<suffix>`) this model can be charged at, when its own options do not name
    # them (Seedance speed tiers map to backend modes).
    price_modes: tuple[str, ...] | None = None
    # Rules that span several fields: called with (spec, form fields, image URLs, video URLs); may fill in a field.
    check: Callable[[ModelSpec, dict[str, Any], list[str], list[str]], None] | None = None

    def describe(self) -> dict:
        refs: dict[str, Any] = {}
        for label, r in (("reference_image_urls", self.image_urls), ("reference_history_uuids", self.history),
                         ("reference_video_urls", self.video_urls), ("reference_audio_urls", self.audio_urls)):
            if r:
                refs[label] = {"max": r.max, "min_required": r.min}
        return {
            "id": self.id, "family": self.family, "kind": self.kind, "summary": self.summary,
            "premium_plan_required": self.premium, "pricing": self.pricing or "see estimated_credit on submit",
            "options": {k: p.describe() for k, p in self.params.items()},
            "references": refs or "none supported",
            "notes": self.notes,
        }


# ---------------------------------------------------------------- helpers
def P(type, description="", choices=None, min=None, max=None, default=None, always_send=False):
    return Param(type, description, tuple(choices) if choices is not None else None, min, max, default, always_send)


ASPECT_RATIOS_6 = ("16:9", "9:16", "1:1", "3:4", "4:3", "21:9")
GROK_MODES = ("custom", "normal", "extremely-crazy", "extremely-spicy-or-crazy")
MODES_NOTE = "mode: custom/normal are standard; the other two are the 'fun' and 'spicy' presets."

_REGISTRY: dict[str, ModelSpec] = {}


def _add(spec: ModelSpec) -> None:
    assert spec.id not in _REGISTRY, spec.id
    _REGISTRY[spec.id] = spec


# ---------------------------------------------------------------- images: nano banana
# Google serves only these three now; every other id (nano-banana-pro, nano-banana-2, imagen-pro...) gets
# 400 MODEL_NOT_SUPPORTED_BY_GOOGLE.
_NB_RATIOS_5 = ("1:1", "16:9", "9:16", "4:3", "3:4")
_NB_RATIOS_14 = _NB_RATIOS_5 + ("2:3", "3:2", "4:5", "5:4", "21:9", "1:4", "4:1", "1:8", "8:1")
for _m, _s, _res, _ratios in (
    ("nano-banana-2.1", "Nano Banana 2.1, balanced quality and price.", ("1K", "2K", "4K"), _NB_RATIOS_14),
    ("nano-banana-3", "Nano Banana 3, the newest, and the only one with 8K output.", ("1K", "2K", "4K", "8K"),
     _NB_RATIOS_14),
    ("nano-banana-2-lite", "Nano Banana 2 Lite, the fastest.", ("1K", "2K", "4K"), _NB_RATIOS_5),
):
    _add(ModelSpec(
        id=_m, family="nano-banana", kind="image", endpoint="/generate_image", send_model=_m, summary=_s,
        params={
            "aspect_ratio": P("str", choices=_ratios, default="1:1"),
            "resolution": P("str", choices=_res, default="1K"),
        },
        # The backend takes up to 5 reference image URLs, and previous generations as `ref_histories`
        # (a `ref_history` field is silently ignored there, so references were being dropped).
        image_urls=Refs("file_urls", 5), history=Refs("ref_histories", 1),
        pricing="Flat price per image, by resolution.",
    ))

# ---------------------------------------------------------------- images: others
_add(ModelSpec(
    id="grok-image", family="grok", kind="image", endpoint="/imagen/grok",
    summary="Grok image generation, up to 6 images per request.",
    params={
        "orientation": P("str", choices=("landscape", "portrait", "square"), default="landscape"),
        "num_result": P("int", "Number of images (each is charged).", min=1, max=6, default=1),
        "mode": P("str", choices=("SPEED", "QUALITY"), default="SPEED"),
    },
    history=Refs("ref_history", 1),
    notes="No reference image URLs: only a previous generation uuid (reference_history_uuids).",
))
_add(ModelSpec(
    id="gpt-image-2", family="gpt-image", kind="image", endpoint="/imagen/gpt-image-2", premium=True,
    summary="GPT Image 2: quality tiers, transparent backgrounds, up to 12K.",
    params={
        "mode": P("str", "Quality tier; higher costs more.", choices=("low", "medium", "high"), default="low"),
        "aspect_ratio": P("str", choices=("1:1", "16:9", "9:16", "4:3", "3:4", "21:9", "3:2", "2:3"), default="1:1"),
        "resolution": P("str", choices=("1K", "2K", "4K", "8K", "10K", "12K"), default="2K"),
        "background": P("str", choices=("auto", "transparent", "opaque"), default="auto"),
    },
    history=Refs("ref_history", 1),
    pricing="Depends on mode x resolution.",
    notes="No reference image URLs: only a previous generation uuid (reference_history_uuids).",
))
_add(ModelSpec(
    id="gpt-image-2.5-lower", family="gpt-image", kind="image", endpoint="/imagen/gpt-image-2.5-lower",
    premium=True, summary="GPT Image 2.5 Lower: flat-rate, fixed quality at 720p output.",
    params={"aspect_ratio": P("str", choices=("1:1", "16:9", "9:16", "4:3", "3:4", "21:9", "3:2", "2:3"),
                              default="1:1")},
    history=Refs("ref_history", 10), pricing="Flat rate per image.",
    notes="No mode/resolution/background options. No reference image URLs: only previous generation uuids.",
))

for _m, _s in (("gpt-image-2.6-flare", "GPT Image 2.6 Flare: five quality tiers up to max, up to 12K."),
               ("gpt-image-2.6-sunburst", "GPT Image 2.6 Sunburst: the alternate 2.6 style, same options as Flare.")):
    _add(ModelSpec(
        id=_m, family="gpt-image", kind="image", endpoint=f"/imagen/{_m}", summary=_s,
        params={
            "mode": P("str", "Quality tier; higher costs more.", choices=("low", "medium", "high", "xhigh", "max"),
                      default="low"),
            "resolution": P("str", choices=("1K", "2K", "4K", "8K", "10K", "12K"), default="1K"),
            "aspect_ratio": P("str", choices=("1:1", "16:9", "9:16", "4:3", "3:4", "21:9", "3:2", "2:3"),
                              default="1:1"),
        },
        history=Refs("ref_history", 1), pricing="Depends on mode x resolution.",
        notes="Available on every plan. No reference image URLs: only a previous generation uuid "
              "(reference_history_uuids).",
    ))

_add(ModelSpec(
    id="muse-image", family="muse", kind="image", endpoint="/imagen/muse", premium=True,
    summary="Muse AI image: one image per request, from text or up to 10 reference images.",
    params={"orientation": P("str", choices=("landscape", "portrait", "square"), default="landscape")},
    image_urls=Refs("file_urls", 10), history=Refs("ref_history", 1),
    pricing="Flat rate per image.", price_name="meta-ai-image",
    notes="Up to 10 references in total (image URLs plus at most one previous image generation uuid).",
))

# ---------------------------------------------------------------- video: Veo / Omni
# Google serves only these two now; every other Veo/Omni id gets 400 MODEL_NOT_SUPPORTED_BY_GOOGLE.
def _check_veo(spec: ModelSpec, fields: dict[str, Any], images: list[str], videos: list[str]) -> None:
    """Rules across fields that the backend does not check on submit, so the job would only fail later."""
    if videos:
        if fields.setdefault("mode_image", "ingredient") != "ingredient":
            raise SnapGenError(f"{spec.id}: a reference video needs mode_image='ingredient'.")
    elif fields.get("mode_image", "frame") == "frame":
        if len(images) > 2:
            raise SnapGenError(f"{spec.id} in frame mode takes at most 2 images (start frame, end frame). "
                               "For 3 images use mode_image='ingredient'.")
        if len(images) == 2 and fields.get("duration", 0) > 10:
            raise SnapGenError(f"{spec.id}: duration can be at most 10 seconds with both a start and an end frame.")


for _m, _s, _dur, _vid, _price, _note in (
    ("veo-3.1-lite", "Veo 3.1 Lite: 4, 6 or 8s with synchronized audio, start/end frames or reference images.",
     P("int", "Seconds.", choices=(4, 6, 8), default=8), None,
     "Flat price per video, by resolution; higher with reference images than from text alone.", ""),
    ("omni-1.2-flash", "Omni 1.2 Flash: any length from 3 to 15s, start/end frames, reference images, or editing a video.",
     P("int", "Seconds; at most 10 when both a start and an end frame are given.", min=3, max=15, default=8),
     Refs("ref_videos", 1), "Price by duration; editing a video has its own flat price.",
     " One reference video (max 30s) is edited to follow the prompt: ingredient mode only, and the result keeps that "
     "video's length, up to 15s."),
):
    _add(ModelSpec(
        id=_m, family="veo", kind="video", endpoint="/video-gen/veo", send_model=_m, summary=_s,
        params={
            "resolution": P("str", choices=("720p", "1080p"), default="720p"),
            "duration": _dur,
            "aspect_ratio": P("str", choices=("16:9", "9:16"), default="16:9"),
            "mode_image": P("str", "frame = start/end frame images (1-2); ingredient = style/content images (1-3).",
                            choices=("frame", "ingredient"), default="frame"),
        },
        image_urls=Refs("ref_images", 3), video_urls=_vid, check=_check_veo, pricing=_price,
        notes="In frame mode, send images in order: start frame first, end frame second." + _note,
    ))
_add(ModelSpec(
    id="veo-extend", family="veo", kind="extend", endpoint="/video-extend/veo",
    summary="Continue a veo-3.1-lite or omni-1.2-flash video from its last frame. Model, aspect ratio and "
            "resolution are inherited.",
    notes="Videos made with any other Veo or Omni model can no longer be extended.",
    history=Refs("ref_history", 1, min=1), pricing="Charged the original video's model price (call describe_model on that model).",
))

# ---------------------------------------------------------------- video: Grok family
_GROK_COMMON = {
    "duration": P("int", choices=(6, 10, 15)),
    "mode": P("str", MODES_NOTE, choices=GROK_MODES, default="custom"),
    "skip_audio": P("bool", "True = silent video.", default=False),
}
_add(ModelSpec(
    id="grok-3", family="grok", kind="video", endpoint="/video-gen/grok", send_model="grok-3",
    summary="Grok video (standard). Shares its daily allowance with grok-lower.",
    params={
        "resolution": P("str", choices=("480p", "720p"), default="480p"),
        "aspect_ratio": P("str", choices=("landscape", "portrait", "square", "vertical", "horizontal"),
                          default="landscape"),
        **_GROK_COMMON,
    },
    image_urls=Refs("file_urls"), history=Refs("ref_images"), exclusive_refs=True, price_name="grok-video",
    pricing="Flat price per clip, by resolution x duration.",
    notes="Use only one reference method per request: image URLs OR history uuids.",
))
_add(ModelSpec(
    id="grok-lower", family="grok", kind="video", endpoint="/video-gen/grok-lower", premium=True,
    summary="Cheaper Grok video, up to 5 reference images. Shares its daily allowance with grok-3.",
    params={
        "resolution": P("str", choices=("480p", "720p", "1080p"), default="480p"),
        "aspect_ratio": P("str", choices=("landscape", "portrait", "square", "3:2", "2:3"), default="landscape"),
        **_GROK_COMMON,
    },
    image_urls=Refs("file_urls", 5), history=Refs("ref_images", 5), exclusive_refs=True,
    pricing="Flat price per clip, by resolution x duration.",
    notes="With 2+ images, refer to them in the prompt as @image1, @image2... 1 image = first frame. "
          "Use only one reference method per request.",
))
_add(ModelSpec(
    id="grok-1.5-lite", family="grok", kind="video", endpoint="/video-gen/grok-1.5-lite", premium=True,
    summary="Grok 1.5 Lite: text-to-video or one image animated.",
    params={
        "resolution": P("str", choices=("480p", "720p", "1080p"), default="480p"),
        "aspect_ratio": P("str", choices=("landscape", "portrait", "square", "3:2", "2:3"), default="landscape"),
        **_GROK_COMMON,
    },
    image_urls=Refs("file_urls", 1), history=Refs("ref_images", 1), exclusive_refs=True,
    pricing="Flat price per clip, by resolution x duration.",
))
_add(ModelSpec(
    id="grok-extend", family="grok", kind="extend", endpoint="/video-extend/grok",
    summary="Continue a Grok video from its last frame.", history=Refs("ref_history", 1, min=1),
    pricing="Charged the original video's model price (call describe_model on that model).",
))
_add(ModelSpec(
    id="grok-1.5-lite-extend", family="grok", kind="extend", endpoint="/video-extend/grok-1.5-lite", premium=True,
    summary="Continue a Grok 1.5 Lite video. Omitted options inherit from the original.",
    params={
        "duration": P("int", choices=(6, 10, 15)),
        "resolution": P("str", choices=("480p", "720p", "1080p")),
        "mode": P("str", MODES_NOTE, choices=GROK_MODES),
        "skip_audio": P("bool"),
    },
    history=Refs("ref_history", 1, min=1),
    pricing="Same as grok-1.5-lite.", price_name="grok-1.5-lite",
))
_add(ModelSpec(
    id="grok-storyboard", family="grok", kind="storyboard", endpoint="/video-storyboard/grok", premium=True,
    send_model="grok-video",
    summary="Multi-scene Grok video: 2-10 scenes chained and merged. Use generate_storyboard.",
    params={
        "aspect_ratio": P("str", choices=("landscape", "portrait", "square"), default="landscape"),
        "resolution": P("str", choices=("480p", "720p"), default="480p"),
    },
    pricing="Each scene is charged the grok-3 clip price for its duration at the storyboard resolution.",
    price_per="scene",
    notes="Each scene: prompt + duration (6 or 10s). Max 45s total.",
))

# ---------------------------------------------------------------- video: Seedance
_SD_ASPECT = P("str", choices=ASPECT_RATIOS_6)
for _m, _s, _modes, _dur, _imgs, _vid, _aud, _price in (
    ("seedance-2-omni", "Seedance 2 Omni: multimodal references.", ("fast-vip", "pro-vip"),
     P("int", min=4, max=15), 4, 1, 1, ""),
    ("seedance-2-mini", "Seedance 2 Mini: fast, first/last frame references.", ("business_mini_vip",),
     P("int", min=4, max=15), 2, None, None, ""),
    ("seedance-2-5-omni", "Seedance 2.5 Omni: up to 30s, up to 14 reference images.", ("pro-vip",),
     P("int", min=4, max=30), 14, 1, 4, ""),
):
    _add(ModelSpec(
        id=_m, family="seedance", kind="video", endpoint="/video-gen/seedance", send_model=_m, summary=_s,
        params={"mode": P("str", "Required by the backend; defaults to the first choice.", choices=_modes,
                          default=_modes[0], always_send=True),
                "duration": _dur, "aspect_ratio": _SD_ASPECT},
        image_urls=Refs("ref_images", _imgs),
        video_urls=Refs("ref_videos", _vid) if _vid else None,
        audio_urls=Refs("ref_audios", _aud) if _aud else None,
        pricing=_price or "Duration x credits per second (varies by mode).",
        notes="Reference images up to 15MB each. Reference video: mp4/webm, max 15s." if _vid else
              "Reference images up to 15MB each.",
    ))
# /video-gen/seedance-v2: the names the website shows. 2.6 and HappyWan exist on this route only. sd-2-lower /
# sd-2-5-lower are retired (400 "no longer available") and seedance-2.5-edit is hidden on the website.
_SD_FRAMES = P("str", "omni = reference images/videos/audios; frames = 1-2 reference_image_urls are the start frame, "
                      "then the last frame.", choices=("omni", "frames"), default="omni", always_send=True)
_SD_V2_NOTE = ("References are URLs; refer to them in the prompt by position (image 1, video 2). Reference audio needs a "
               "reference image or video. Not extendable. ")
for (_m, _s, _mode, _speeds, _res, _dur, _imgs, _vids, _auds, _total, _prompt, _price, _pmodes, _note) in (
    ("seedance-2.6", "Seedance 2.6: the newest Seedance, with sound, 4-30s up to 4K, frames or multi-reference.",
     _SD_FRAMES, None, ("720p", "1080p", "4k"), (4, 30), 30, 10, 10, 50, 15000, "seedance-2-6-plus_standard", None,
     "Images at least 300x300px, ratio 1:2.5 to 2.5:1, max 15MB. Videos mp4/webm, audios mp3/wav, 30s each."),
    ("seedance-2.6-flash", "Seedance 2.6 Flash: faster and cheaper 2.6, with sound, 4-30s up to 1080p.",
     _SD_FRAMES, None, ("480p", "720p", "1080p"), (4, 30), 10, 5, 5, None, 15000, "seedance-2-6-flash-plus_standard",
     None, "Images at least 300x300px, ratio 1:2.5 to 2.5:1, max 15MB. Videos mp4/webm, audios mp3/wav, 30s each."),
    ("seedance-2.5-flash", "Seedance 2.5 Flash: fast multi-reference video up to 30s.",
     None, ("vip", "slow"), ("480p", "720p"), (4, 30), 10, 5, 5, None, 15000, "seedance-2-5-flash", ("cheap", "vip"),
     "Images max 15MB."),
    ("seedance-2.5-draft", "Seedance 2.5 Draft: cheap 480p preview, upgradable to 1080p/4K later.",
     None, None, ("480p",), (4, 30), 30, 10, 10, 50, 15000, "seedance-2-5-draft", ("pro-vip",),
     "Images max 15MB. Upgrade a finished draft with extend_video(model='seedance-2.5-draft-upgrade')."),
    ("happywan", "HappyWan: video with sound, 4-45s up to 1080p, frames or up to 50 reference images.",
     _SD_FRAMES, None, ("480p", "720p", "1080p"), (4, 45), 50, 10, 10, None, 20000, "happywan_standard", None,
     "Images at least 240x240px. Videos mp4/mov and audios mp3/wav/m4a: 2-45s each, 45s in total per type. "
     "Takes 5-20 minutes, longer at 1080p."),
    ("happywan-prime", "HappyWan Prime: higher quality HappyWan, same options.",
     _SD_FRAMES, None, ("480p", "720p", "1080p"), (4, 45), 50, 10, 10, None, 20000, "happywan-prime_standard", None,
     "Images at least 240x240px. Videos mp4/mov and audios mp3/wav/m4a: 2-45s each, 45s in total per type. "
     "Takes 5-20 minutes, longer at 1080p."),
):
    _params = {
        # The backend default (720p) is invalid for the 480p-only draft, so a single choice is always sent.
        "resolution": P("str", choices=_res, default=_res[0] if len(_res) == 1 else "720p", always_send=len(_res) == 1),
        "duration": P("int", "Seconds.", min=_dur[0], max=_dur[1], default=5),
        "aspect_ratio": P("str", "Ignored with a start frame: the video follows that image." if _mode else "",
                          choices=ASPECT_RATIOS_6, default="16:9"),
    }
    if _speeds:
        _params["speed"] = P("str", "Queue tier: vip (default) or slow (cheaper, longer wait).", choices=_speeds,
                             default="vip")
    if _mode:
        _params["mode"] = _mode
    _add(ModelSpec(
        id=_m, family="happywan" if _m.startswith("happywan") else "seedance", kind="video",
        endpoint="/video-gen/seedance-v2", send_model=_m, summary=_s, premium=True, params=_params,
        image_urls=Refs("reference_images", _imgs), video_urls=Refs("reference_videos", _vids),
        audio_urls=Refs("reference_audios", _auds), max_total_refs=_total, max_prompt_len=_prompt,
        frame_fields=("start_frame", "last_frame") if _mode else None, price_name=_price, price_modes=_pmodes,
        pricing="Duration x credits per second, by resolution; reference videos add a surcharge.",
        notes=_SD_V2_NOTE + _note,
    ))
_add(ModelSpec(
    id="seedance-extend", family="seedance", kind="extend", endpoint="/video-extend/seedance",
    summary="Continue a Seedance video. All settings inherit from the original.",
    notes="Not every Seedance run can be extended (2.6 never can); the backend says so before charging.",
    history=Refs("ref_history", 1, min=1), pricing="Charged the original video's model price (call describe_model on that model).",
))

_add(ModelSpec(
    id="seedance-2.5-draft-upgrade", family="seedance", kind="extend", endpoint="/video-gen/seedance/upgrade-draft",
    premium=True, takes_prompt=False,
    summary="Re-render a completed seedance-2.5-draft video at 1080p or 4K with the same prompt and settings.",
    params={"resolution": P("str", choices=("1080p", "4k"), default="1080p")},
    history=Refs("ref_history", 1, min=1), price_name="seedance-2-5-draft", price_modes=("pro-vip",),
    pricing="Seconds of the draft x credits per second at the target resolution.",
    notes="No prompt needed. Each draft can be upgraded once; a failed upgrade can be retried. Drafts that ran on the "
          "Seedance Plus queue (model name ending in -plus) cannot be upgraded here.",
))

# ---------------------------------------------------------------- video: Kling
_KLING = {  # id: (summary, modes, duration param or None, needs ref video, description)
    # 3.0 needs the tier and the resolution in one mode: a plain "professional" is charged as professional but runs as
    # standard 720p.
    "kling-video-3-0": ("Kling 3.0: text/image-to-video, up to 15s and 4K.",
                        ("standard_720", "standard_1080", "standard_4K", "professional_720", "professional_1080",
                         "professional_4K"),
                        P("int", min=3, max=15), False),
    # 2.5 and 2.6 accept only 5 or 10 seconds (the backend rejects 3 and 4, verified live 2026-10-24); 3.0 takes 3-15.
    "kling-video-2-6": ("Kling 2.6: stable, supports voiceover via professional_audio.",
                        ("standard", "professional", "professional_audio"), P("int", choices=(5, 10)), False),
    "kling-video-2-5": ("Kling 2.5: 'relax' mode is cheapest.", ("relax", "standard", "professional"),
                        P("int", choices=(5, 10)), False),
    # Kling 2.1 and 1.6 are retired: the backend refuses them (kling_models.py).
    "kling-video-motion-3": ("Kling Motion Control 3: transfers motion from a reference video onto an image.",
                             ("standard", "professional"), None, True),
    "kling-video-motion": ("Kling Motion Control.", ("standard", "professional"), None, True),
    "kling-video-3-0-edit": ("Kling 3.0 Edit: edit an existing video with a prompt + key frame.",
                             ("standard", "professional"), None, True),
}
# Verified live 2026-10-20: these reject text-only requests ("Please attach an image").
_KLING_NEEDS_IMAGE = {"kling-video-2-5"}
for _m, (_s, _modes, _dur, _needs_video) in _KLING.items():
    _p: dict[str, Param] = {
        "mode": P("str", "Quality tier and resolution." if _m == "kling-video-3-0" else
                  "standard = 720p, professional = 1080p.", choices=_modes, default=_modes[0] if
                  _m == "kling-video-3-0" else "standard", always_send=_m == "kling-video-3-0"),
        "aspect_ratio": P("str", choices=("16:9", "9:16", "1:1"), default="16:9"),
    }
    if _dur:
        _p["duration"] = _dur
    _add(ModelSpec(
        id=_m, family="kling", kind="video", endpoint="/video-gen/kling", send_model=_m, summary=_s,
        params=_p, image_urls=Refs("ref_images", 4, min=1 if _m in _KLING_NEEDS_IMAGE else 0),
        video_urls=Refs("ref_videos", 1, min=1 if _needs_video else 0),
        min_prompt_len=10, price_per="second",
        pricing=("Credits per second of the reference video." if _needs_video else "Duration x credits per second."),
        notes=("Requires one reference video (reference_video_urls); duration follows that video. "
               "A reference image is recommended." if _needs_video else
               "Prompt must be at least 10 characters. Reference videos are optional."
               + (" REQUIRES at least one reference image (image-to-video only)." if _m in _KLING_NEEDS_IMAGE else "")),
    ))

# Kling 4.0 family (docs.snapgen.ai, main, 2026-10-21). For these models `mode` IS the output resolution.
_K4_ASPECT = P("str", choices=("16:9", "9:16", "1:1"), default="16:9")
_K4_MODE_IMAGE = P("str", "frame = first image is the start frame, second is the end frame; ingredient = "
                          "reference images you can cite in the prompt as @image1, @image2.",
                   choices=("frame", "ingredient"), default="frame")
_K4_REF_VIDEO_CHARGE = ("Reference videos are charged extra: total reference seconds (each video rounded up) x "
                        "per-second price x 60%, rounded up. The full amount comes back as estimated_credit.")
_add(ModelSpec(
    id="kling-video-4-0", family="kling", kind="video", endpoint="/video-gen/kling", send_model="kling-video-4-0",
    summary="Kling 4.0: cinematic motion at 720p or 1080p, 3-30s, start/end frames, reference images and videos.",
    params={
        "mode": P("str", "Output resolution.", choices=("720p", "1080p"), default="720p"),
        "duration": P("int", min=3, max=30),
        "aspect_ratio": _K4_ASPECT,
        "mode_image": _K4_MODE_IMAGE,
    },
    image_urls=Refs("ref_images", 10), video_urls=Refs("ref_videos", 2), min_prompt_len=10,
    pricing="Duration x credits per second. " + _K4_REF_VIDEO_CHARGE, price_per="second",
    notes="Prompt at least 10 characters. Up to 10 images; up to 2 reference videos of at most 30s each. "
          "With reference videos attached, images are always used as references, never as start/end frames.",
))
_add(ModelSpec(
    id="kling-video-4-0-flash", family="kling", kind="video", endpoint="/video-gen/kling",
    send_model="kling-video-4-0-flash",
    summary="Kling 4.0 Flash: faster, cheaper Kling 4.0 at 720p, 3-20s, start frame, reference images and videos.",
    params={
        "mode": P("str", "Output resolution (720p only).", choices=("720p",), default="720p"),
        "duration": P("int", min=3, max=20),
        "aspect_ratio": _K4_ASPECT,
        "mode_image": _K4_MODE_IMAGE,
    },
    image_urls=Refs("ref_images", 10), video_urls=Refs("ref_videos", 2), min_prompt_len=10,
    pricing="Duration x credits per second. " + _K4_REF_VIDEO_CHARGE, price_per="second",
    notes="Prompt at least 10 characters. Start frame only (no end frame). Up to 10 images; up to 2 reference "
          "videos of at most 20s each. With reference videos attached, images are always used as references.",
))
_add(ModelSpec(
    id="kling-video-motion-4", family="kling", kind="video", endpoint="/video-gen/kling",
    send_model="kling-video-motion-4",
    summary="Kling 4.0 Motion Control: copies the movement of a reference video onto the character in an image.",
    params={"mode": P("str", "Output resolution.", choices=("720p", "1080p"), default="720p")},
    image_urls=Refs("ref_images", 1, min=1), video_urls=Refs("ref_videos", 1, min=1), min_prompt_len=10,
    pricing="Credits per second of the motion video, no extra reference video charge.", price_per="second",
    notes="Requires exactly one character image (reference_image_urls) and one motion video up to 30s "
          "(reference_video_urls). Duration and aspect ratio come from the motion video and cannot be set.",
))


def _check_kling45(spec: ModelSpec, fields: dict[str, Any], images: list[str], videos: list[str]) -> None:
    if fields.get("mode_image", "frame") == "frame" and len(images) > 2:
        raise SnapGenError(f"{spec.id} in frame mode takes at most 2 images (start frame, end frame). For up to 10 "
                           "reference images use mode_image='ingredient'.")


_add(ModelSpec(
    id="kling-video-4-5-preview", family="kling", kind="video", endpoint="/video-gen/kling",
    send_model="kling-video-4-5-preview", premium=True,
    summary="Kling 4.5 Preview: the newest Kling, 3-45s, start/end frames or up to 10 reference images.",
    params={
        "mode": P("str", "Output resolution. A 480p video is a draft you can upgrade to 1080p later.",
                  choices=("480p", "1080p"), default="480p", always_send=True),
        "duration": P("int", "Seconds.", min=3, max=45, default=5),
        "aspect_ratio": P("str", "Ignored with a start frame: the video follows that image.", choices=ASPECT_RATIOS_6,
                          default="16:9"),
        "mode_image": _K4_MODE_IMAGE,
    },
    image_urls=Refs("ref_images", 10), max_prompt_len=10000, check=_check_kling45, price_per="second",
    pricing="Duration x credits per second, by resolution.",
    notes="Frame mode: 1-2 images. Ingredient mode: up to 10. No reference videos. Upgrade a finished 480p draft with "
          "extend_video(model='kling-video-4-5-draft-upgrade').",
))
_add(ModelSpec(
    id="kling-video-4-5-draft-upgrade", family="kling", kind="extend", endpoint="/video-gen/kling/upgrade-draft",
    premium=True, takes_prompt=False,
    summary="Re-render a completed 480p kling-video-4-5-preview video at 1080p with the same prompt and settings.",
    params={"resolution": P("str", choices=("1080p",), default="1080p")},
    history=Refs("ref_history", 1, min=1), price_name="kling-video-4-5-preview", price_modes=("1080p",),
    price_per="second", pricing="Seconds of the draft x the 1080p credits per second.",
    notes="No prompt needed. Each draft can be upgraded once, within 14 days.",
))

# ---------------------------------------------------------------- video: others
_add(ModelSpec(
    id="minimax-h3", family="minimax", kind="video", endpoint="/video-gen/minimax", send_model="minimax-h3",
    summary="Minimax H3 (Hailuo): dynamic motion, native audio, rich multimodal references.",
    params={
        "mode": P("str", choices=("standard",), default="standard", always_send=True),
        "duration": P("int", min=5, max=15),
        "aspect_ratio": P("str", choices=ASPECT_RATIOS_6),
    },
    image_urls=Refs("ref_images", 9), video_urls=Refs("ref_videos", 2), audio_urls=Refs("ref_audios", 2),
    max_total_refs=13, pricing="Duration x credits per second.",
    notes="Combined images + videos + audios must not exceed 13.",
))
_add(ModelSpec(
    id="flux-3", family="flux", kind="video", endpoint="/video-gen/flux", send_model="flux-3",
    summary="FLUX 3 video (Black Forest Labs): native audio, strong text rendering, up to 20s.",
    params={
        "mode": P("str", choices=("vip",), default="vip", always_send=True),
        "duration": P("int", min=5, max=20),
        "aspect_ratio": P("str", choices=("16:9", "9:16", "1:1", "3:4", "4:3", "2:1", "21:9")),
    },
    image_urls=Refs("ref_images", 10), pricing="Duration x credits per second.",
))
_add(ModelSpec(
    id="muse-ai-video", family="muse", kind="video", endpoint="/video-gen/muse", send_model="muse-ai-video",
    premium=True, summary="Muse AI video: always 10s, text-to-video or up to 10 reference images. Takes 1-5 min.",
    params={
        "orientation": P("str", choices=("portrait", "vertical", "landscape", "square"), default="portrait"),
        "duration": P("int", choices=(10,), default=10),
    },
    image_urls=Refs("file_urls", 10), history=Refs("ref_history", 1),
    notes="Up to 10 references in total (image URLs plus at most one image history uuid). Resolution is fixed.",
))


def _check_muse2(spec: ModelSpec, fields: dict[str, Any], images: list[str], videos: list[str]) -> None:
    n = len(images) + len(fields.get("ref_history", []))
    if videos and n:
        raise SnapGenError(f"{spec.id} takes reference images or reference videos, not both.")
    if n > 10:
        raise SnapGenError(f"{spec.id} accepts at most 10 reference images in total.")


_add(ModelSpec(
    id="muse-2", family="muse", kind="video", endpoint="/video-gen/muse-2", premium=True,
    summary="Muse 2: 3-30s at 720p with audio, from text, start/end frames, or image, video and audio references.",
    params={
        "orientation": P("str", choices=("portrait", "vertical", "landscape", "square"), default="portrait"),
        "duration": P("int", "Seconds.", min=3, max=30, default=10),
        "image_mode": P("str", "frame = 1-2 reference_image_urls are the start and end frame; ingredient = images are "
                               "references. Omitted: one image is the start frame, several are references.",
                        choices=("frame", "ingredient")),
    },
    image_urls=Refs("file_urls", 10), history=Refs("ref_history", 1), video_urls=Refs("ref_videos", 5),
    audio_urls=Refs("ref_audios", 5), frame_fields=("first_frame", "last_frame"), frame_mode=("image_mode", "frame"),
    frame_audio=True, max_prompt_len=32000, check=_check_muse2, price_per="started block",
    pricing="One listed price per started block of duration_s seconds (a 12s video is 3 blocks of 5s).",
    notes="Up to 10 images in total (image URLs plus at most one previous image generation uuid), or up to 5 videos, "
          "not both; up to 5 audios with either. Images max 10MB, videos and audios max 50MB. Takes 1-5+ min.",
))


# ---------------------------------------------------------------- public API
def all_models() -> list[ModelSpec]:
    return list(_REGISTRY.values())


def get_model(model_id: str, kind: str | tuple | None = None) -> ModelSpec:
    spec = _REGISTRY.get(model_id)
    if spec is None:
        raise SnapGenError(f"Unknown model '{model_id}'. Call list_models to see valid ids.")
    kinds = (kind,) if isinstance(kind, str) else kind
    if kinds and spec.kind not in kinds:
        hint = {"image": "generate_image", "video": "generate_video", "extend": "extend_video",
                "storyboard": "generate_storyboard"}[spec.kind]
        raise SnapGenError(f"'{model_id}' is a {spec.kind} model. Use {hint} instead.")
    return spec


def _coerce(name: str, p: Param, value: Any) -> Any:
    if p.type == "int":
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise SnapGenError(f"Option '{name}' must be an integer.")
        try:
            value = int(value)
        except ValueError:
            raise SnapGenError(f"Option '{name}' must be an integer.") from None
    elif p.type == "bool":
        if isinstance(value, str):
            value = value.strip().lower() in ("true", "1", "yes")
        value = bool(value)
    else:
        value = str(value)
    if p.choices is not None and value not in p.choices:
        raise SnapGenError(f"Option '{name}' must be one of {list(p.choices)}, got {value!r}.")
    if p.min is not None and value < p.min or p.max is not None and value > p.max:
        raise SnapGenError(f"Option '{name}' must be between {p.min} and {p.max}, got {value}.")
    return value


def _check_refs(label: str, refs: Refs | None, values: list[str] | None, model: str) -> list[str]:
    values = [v for v in (values or []) if v]
    if refs is None:
        if values:
            raise SnapGenError(f"{model} does not support {label}. Call describe_model('{model}') for details.")
        return []
    if refs.max is not None and len(values) > refs.max:
        raise SnapGenError(f"{model} accepts at most {refs.max} {label}, got {len(values)}.")
    if len(values) < refs.min:
        raise SnapGenError(f"{model} requires at least {refs.min} {label}.")
    return values


def build_request(
    spec: ModelSpec, prompt: str, options: dict[str, Any] | None = None, *,
    image_urls: list[str] | None = None, history_uuids: list[str] | None = None,
    video_urls: list[str] | None = None, audio_urls: list[str] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Validate a call against the spec and return (endpoint, form fields). Raises SnapGenError."""
    prompt = (prompt or "").strip()
    if spec.takes_prompt and len(prompt) < spec.min_prompt_len:
        need = f"at least {spec.min_prompt_len} characters" if spec.min_prompt_len > 1 else "a non-empty prompt"
        raise SnapGenError(f"{spec.id} needs {need}.")
    if spec.max_prompt_len is not None and len(prompt) > spec.max_prompt_len:
        raise SnapGenError(f"{spec.id} accepts prompts of at most {spec.max_prompt_len} characters, got {len(prompt)}.")

    options = dict(options or {})
    unknown = sorted(set(options) - set(spec.params))
    if unknown:
        allowed = sorted(spec.params) or "none"
        raise SnapGenError(f"Unknown option(s) {unknown} for {spec.id}. Allowed options: {allowed}.")

    fields: dict[str, Any] = {"prompt": prompt} if spec.takes_prompt else {}
    if spec.send_model:
        fields["model"] = spec.send_model
    for name, p in spec.params.items():
        if name in options and options[name] is not None:
            fields[name] = _coerce(name, p, options[name])
        elif p.always_send and p.default is not None:
            fields[name] = p.default

    if spec.frame_fields and fields.get(spec.frame_mode[0]) == spec.frame_mode[1]:
        option, value = spec.frame_mode
        frames = [v for v in (image_urls or []) if v]
        if any(history_uuids or []):
            raise SnapGenError(f"{spec.id} frames must be image URLs (reference_image_urls).")
        if len(frames) > 2:
            raise SnapGenError(f"{spec.id} with {option}='{value}' takes at most 2 images (start frame, last frame).")
        if any(video_urls or []) or (any(audio_urls or []) and not spec.frame_audio):
            raise SnapGenError(f"{spec.id} with {option}='{value}' takes only start/last frame images"
                               f"{' and audios' if spec.frame_audio else ''}.")
        fields.update(zip(spec.frame_fields, frames))
        auds = _check_refs("reference audios", spec.audio_urls, audio_urls, spec.id)
        if auds:
            fields[spec.audio_urls.field] = auds
        return spec.endpoint, fields

    imgs = _check_refs("reference images", spec.image_urls, image_urls, spec.id)
    hist = _check_refs("reference history uuids", spec.history, history_uuids, spec.id)
    vids = _check_refs("reference videos", spec.video_urls, video_urls, spec.id)
    auds = _check_refs("reference audios", spec.audio_urls, audio_urls, spec.id)
    if spec.max_total_refs is not None and len(imgs) + len(vids) + len(auds) > spec.max_total_refs:
        raise SnapGenError(f"{spec.id} accepts at most {spec.max_total_refs} reference files in total.")
    if imgs and hist and (spec.exclusive_refs or (spec.image_urls and spec.history
                                                   and spec.image_urls.field == spec.history.field)):
        raise SnapGenError(f"{spec.id}: use either image URLs or history uuids, not both.")
    for refs, vals in ((spec.image_urls, imgs), (spec.history, hist), (spec.video_urls, vids),
                       (spec.audio_urls, auds)):
        if refs and vals:
            fields.setdefault(refs.field, []).extend(vals)
    if spec.check:
        spec.check(spec, fields, imgs, vids)
    return spec.endpoint, fields

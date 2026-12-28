import httpx
import pytest
import respx

from snapgen_mcp import registry, server
from snapgen_mcp.client import SnapGenClient, SnapGenError

BASE = "https://api.snapgen.ai/uapi/v1"


@pytest.fixture(autouse=True)
def client(monkeypatch):
    monkeypatch.setattr(server, "_client", SnapGenClient(api_key="k", base_url="https://api.snapgen.ai"))


def build(model, prompt="a fox in the snow, cinematic", options=None, **kw):
    return registry.build_request(registry.get_model(model), prompt, options, **kw)


def test_every_spec_is_internally_consistent():
    for m in registry.all_models():
        assert m.kind in registry.KINDS and m.endpoint.startswith("/")
        for name, p in m.params.items():
            if p.default is not None and p.choices is not None:
                assert p.default in p.choices, (m.id, name)
        m.describe()  # must not raise


def test_model_counts_and_families():
    models = registry.all_models()
    assert len([m for m in models if m.kind in ("image", "video")]) == 37
    assert {m.family for m in models} == {"nano-banana", "grok", "gpt-image", "veo", "seedance",
                                          "kling", "happywan", "minimax", "flux", "muse"}


def test_veo_request():
    ep, f = build("veo-3.1-lite", options={"duration": 4, "resolution": "720p"},
                  image_urls=["https://x/a.png"])
    assert ep == "/video-gen/veo"
    assert f["model"] == "veo-3.1-lite" and f["duration"] == 4 and f["ref_images"] == ["https://x/a.png"]


def test_only_the_google_models_the_api_still_serves_are_offered():
    ids = {m.id for m in registry.all_models() if m.family in ("nano-banana", "veo") and m.kind != "extend"}
    assert ids == {"nano-banana-2.1", "nano-banana-3", "nano-banana-2-lite", "veo-3.1-lite", "omni-1.2-flash"}
    for gone in ("nano-banana-pro", "nano-banana-2", "veo-3.1", "veo-3.1-fast", "veo-2", "omni-flash"):
        with pytest.raises(SnapGenError, match="Unknown model"):
            registry.get_model(gone)


@respx.mock
async def test_default_models_are_supported():
    image = respx.post(f"{BASE}/generate_image").mock(return_value=httpx.Response(200, json={"uuid": "i"}))
    video = respx.post(f"{BASE}/video-gen/veo").mock(return_value=httpx.Response(200, json={"uuid": "v"}))
    await server.generate_image("a fox")
    await server.generate_video("a fox")
    assert "nano-banana-2.1" in image.calls[0].request.content.decode()
    assert "veo-3.1-lite" in video.calls[0].request.content.decode()


def test_omni_1_2_durations_frames_and_editing():
    for seconds in (3, 15):
        assert build("omni-1.2-flash", options={"duration": seconds})[1]["duration"] == seconds
    with pytest.raises(SnapGenError, match="duration"):
        build("omni-1.2-flash", options={"duration": 16})
    with pytest.raises(SnapGenError, match="at most 10 seconds"):
        build("omni-1.2-flash", options={"duration": 11}, image_urls=["a", "b"])
    with pytest.raises(SnapGenError, match="at most 2 images"):
        build("veo-3.1-lite", image_urls=["a", "b", "c"])
    _, f = build("omni-1.2-flash", video_urls=["v"])
    assert f["ref_videos"] == ["v"] and f["mode_image"] == "ingredient"  # the backend default is frame
    with pytest.raises(SnapGenError, match="ingredient"):
        build("omni-1.2-flash", options={"mode_image": "frame"}, video_urls=["v"])


def test_unknown_option_lists_allowed():
    with pytest.raises(SnapGenError, match="Allowed options"):
        build("nano-banana-2.1", options={"bogus": 1})


def test_grok_lower_has_no_model_field_and_caps_refs():
    ep, f = build("grok-lower", options={"duration": 10}, image_urls=["u1", "u2"])
    assert ep == "/video-gen/grok-lower" and "model" not in f and f["file_urls"] == ["u1", "u2"]
    with pytest.raises(SnapGenError, match="at most 5"):
        build("grok-lower", image_urls=[f"u{i}" for i in range(6)])


def test_grok_rejects_mixing_url_and_history():
    with pytest.raises(SnapGenError, match="either"):
        build("grok-3", image_urls=["u"], history_uuids=["h"])


def test_kling_motion_requires_video_and_long_prompt():
    with pytest.raises(SnapGenError, match="at least 1 reference videos"):
        build("kling-video-motion-3", image_urls=["u"])
    with pytest.raises(SnapGenError, match="at least 10"):
        build("kling-video-3-0", prompt="short")
    ep, f = build("kling-video-motion-3", video_urls=["https://x/v.mp4"], image_urls=["https://x/i.png"])
    assert "duration" not in registry.get_model("kling-video-motion-3").params
    assert f["ref_videos"] == ["https://x/v.mp4"]


def test_minimax_always_sends_required_mode_and_caps_total():
    _, f = build("minimax-h3")
    assert f["mode"] == "standard"
    # per-type caps (9 + 2 + 2) already sum to the 13 total, so exceeding any single cap is what trips
    with pytest.raises(SnapGenError, match="at most 9"):
        build("minimax-h3", image_urls=["i"] * 10)
    assert build("minimax-h3", image_urls=["i"] * 9, video_urls=["v"] * 2, audio_urls=["a"] * 2)


def test_seedance_per_model_limits():
    for gone in ("sd-2-lower", "sd-2-5-lower"):  # retired: 400 "no longer available"
        with pytest.raises(SnapGenError, match="Unknown model"):
            registry.get_model(gone)
    with pytest.raises(SnapGenError, match="does not support reference videos"):
        build("seedance-2-mini", video_urls=["v"])
    assert build("seedance-2-5-omni", options={"duration": 30})[1]["duration"] == 30


def test_image_models_without_url_support():
    with pytest.raises(SnapGenError, match="does not support reference images"):
        build("gpt-image-2", image_urls=["u"])
    assert build("gpt-image-2", history_uuids=["h"])[1]["ref_history"] == ["h"]


def test_wrong_kind_points_to_right_tool():
    with pytest.raises(SnapGenError, match="generate_video"):
        registry.get_model("veo-3.1-lite", "image")
    with pytest.raises(SnapGenError, match="Unknown model"):
        registry.get_model("nope")


def test_bool_and_int_coercion():
    _, f = build("grok-1.5-lite", options={"skip_audio": "true", "duration": "10"})
    assert f["skip_audio"] is True and f["duration"] == 10


async def test_list_and_describe_tools():
    out = await server.list_models(kind="video", family="seedance")
    assert out["count"] == 7 and all(m["family"] == "seedance" for m in out["models"])
    d = await server.describe_model("kling-video-2-6")
    assert "professional_audio" in d["options"]["mode"]["choices"]


@respx.mock
async def test_generate_video_sends_form_to_right_endpoint():
    route = respx.post(f"{BASE}/video-gen/seedance").mock(return_value=httpx.Response(
        200, json={"uuid": "u1", "model_name": "seedance-2-mini", "estimated_credit": 20}))
    out = await server.generate_video("a dog surfing", model="seedance-2-mini", options={"duration": 5})
    body = route.calls[0].request.content.decode()
    assert "model=seedance-2-mini" in body and "duration=5" in body
    assert out["uuid"] == "u1" and out["estimated_credit"] == 20


@respx.mock
async def test_extend_video():
    route = respx.post(f"{BASE}/video-extend/veo").mock(return_value=httpx.Response(200, json={"uuid": "u2"}))
    await server.extend_video("veo-extend", "vid-uuid", "the camera pans up")
    assert "ref_history=vid-uuid" in route.calls[0].request.content.decode()


@respx.mock
async def test_storyboard_validation_and_send():
    scenes = [{"prompt": "a", "duration": 6}, {"prompt": "b", "duration": 10}]
    route = respx.post(f"{BASE}/video-storyboard/grok").mock(return_value=httpx.Response(200, json={"uuid": "u3"}))
    await server.generate_storyboard(scenes)
    assert "scenes=" in route.calls[0].request.content.decode()
    with pytest.raises(SnapGenError, match="between 2 and 10"):
        await server.generate_storyboard(scenes[:1])
    with pytest.raises(SnapGenError, match="45"):
        await server.generate_storyboard([{"prompt": "x", "duration": 10}] * 5)


@respx.mock
async def test_premium_required_message():
    respx.post(f"{BASE}/imagen/muse").mock(return_value=httpx.Response(
        403, json={"detail": {"error_code": "PREMIUM_PLAN_REQUIRED"}}))
    with pytest.raises(SnapGenError, match="Premium"):
        await server.generate_image("a cat", model="muse-image")


def test_seedance_always_sends_mode():
    assert build("seedance-2-omni")[1]["mode"] == "fast-vip"
    assert build("seedance-2-omni", options={"mode": "pro-vip"})[1]["mode"] == "pro-vip"


def test_kling_image_required_models_and_removed_16():
    with pytest.raises(SnapGenError, match="at least 1 reference images"):
        build("kling-video-2-5")
    assert build("kling-video-2-5", image_urls=["https://x/i.png"])[1]["ref_images"] == ["https://x/i.png"]
    with pytest.raises(SnapGenError, match="Unknown model"):
        registry.get_model("kling-video-1-6-5s")


def test_registry_ships_no_price_numbers():
    # Numbers come from the live price list (pricing.py); a hard-coded one goes stale silently.
    import re
    for m in registry.all_models():
        assert not re.search(r"\d+\s*credits?", m.pricing), (m.id, m.pricing)


def test_kling4_models_resolution_is_the_mode():
    ep, f = build("kling-video-4-0", options={"mode": "1080p", "duration": 30, "mode_image": "ingredient"},
                  image_urls=["https://x/a.png"], video_urls=["https://x/v1.mp4", "https://x/v2.mp4"])
    assert ep == "/video-gen/kling" and f["model"] == "kling-video-4-0" and f["mode"] == "1080p"
    assert f["duration"] == 30 and f["mode_image"] == "ingredient" and len(f["ref_videos"]) == 2
    with pytest.raises(SnapGenError, match="duration"):
        build("kling-video-4-0", options={"duration": 31})
    with pytest.raises(SnapGenError, match="at most 2 reference videos"):
        build("kling-video-4-0", video_urls=["a", "b", "c"])
    with pytest.raises(SnapGenError, match="at most 10 reference images"):
        build("kling-video-4-0", image_urls=["i"] * 11)
    with pytest.raises(SnapGenError, match="mode"):
        build("kling-video-4-0", options={"mode": "standard"})  # the old mode names do not apply to 4.0


def test_kling4_flash_is_720p_and_20s_max():
    assert build("kling-video-4-0-flash", options={"duration": 20})[1]["duration"] == 20
    with pytest.raises(SnapGenError, match="mode"):
        build("kling-video-4-0-flash", options={"mode": "1080p"})
    with pytest.raises(SnapGenError, match="duration"):
        build("kling-video-4-0-flash", options={"duration": 21})


def test_kling4_motion_needs_one_image_and_one_video_and_ignores_duration():
    spec = registry.get_model("kling-video-motion-4")
    assert "duration" not in spec.params and "aspect_ratio" not in spec.params
    with pytest.raises(SnapGenError, match="at least 1 reference videos"):
        build("kling-video-motion-4", image_urls=["i"])
    with pytest.raises(SnapGenError, match="at least 1 reference images"):
        build("kling-video-motion-4", video_urls=["v"])
    with pytest.raises(SnapGenError, match="at most 1 reference videos"):
        build("kling-video-motion-4", image_urls=["i"], video_urls=["v1", "v2"])
    _, f = build("kling-video-motion-4", options={"mode": "1080p"}, image_urls=["i"], video_urls=["v"])
    assert f["mode"] == "1080p" and f["ref_images"] == ["i"] and f["ref_videos"] == ["v"]


def test_kling4_prompt_must_be_at_least_ten_characters():
    with pytest.raises(SnapGenError, match="at least 10"):
        build("kling-video-4-0", prompt="too short")


def test_kling_25_and_26_accept_only_5_or_10_seconds_but_30_takes_3_to_15():
    for model in ("kling-video-2-5", "kling-video-2-6"):
        for ok in (5, 10):
            assert build(model, options={"duration": ok}, image_urls=["i"])[1]["duration"] == ok
        for bad in (3, 4, 7, 15):
            with pytest.raises(SnapGenError, match="duration"):
                build(model, options={"duration": bad}, image_urls=["i"])
    assert build("kling-video-3-0", options={"duration": 3})[1]["duration"] == 3
    assert build("kling-video-3-0", options={"duration": 15})[1]["duration"] == 15


def test_flux_and_minimax_pricing_notes_say_per_second():
    assert "per second" in registry.get_model("flux-3").pricing
    assert "per second" in registry.get_model("minimax-h3").pricing


def test_nano_banana_2_1_is_listed_and_sends_its_own_model():
    ep, f = build("nano-banana-2.1", options={"resolution": "2K"})
    assert ep == "/generate_image" and f["model"] == "nano-banana-2.1" and f["resolution"] == "2K"


def test_nano_banana_history_goes_in_ref_histories_and_urls_are_capped():
    # The backend reads previous generations from `ref_histories`; `ref_history` would be dropped silently.
    _, f = build("nano-banana-2.1", history_uuids=["h1"], image_urls=["u1"])
    assert f["ref_histories"] == ["h1"] and f["file_urls"] == ["u1"] and "ref_history" not in f
    with pytest.raises(SnapGenError, match="at most 5"):
        build("nano-banana-2.1", image_urls=[f"u{i}" for i in range(6)])


def test_muse_image_request():
    ep, f = build("muse-image", options={"orientation": "square"}, image_urls=["u1", "u2"], history_uuids=["h1"])
    assert ep == "/imagen/muse" and "model" not in f
    assert f["orientation"] == "square" and f["file_urls"] == ["u1", "u2"] and f["ref_history"] == ["h1"]


def test_muse_video_takes_several_references():
    _, f = build("muse-ai-video", image_urls=[f"u{i}" for i in range(10)], history_uuids=["h1"])
    assert len(f["file_urls"]) == 10 and f["ref_history"] == ["h1"]
    with pytest.raises(SnapGenError, match="at most 10"):
        build("muse-ai-video", image_urls=[f"u{i}" for i in range(11)])


def test_vela_is_removed():
    # Vela is permanently disabled on uapi, so it must not be offered.
    for model in ("vela-image", "vela-ai-video"):
        with pytest.raises(SnapGenError, match="Unknown model"):
            registry.get_model(model)


@respx.mock
async def test_model_under_maintenance_is_explained():
    respx.post(f"{BASE}/imagen/muse").mock(return_value=httpx.Response(
        400, json={"detail": {"error_code": "MODEL_UNDER_MAINTENANCE", "error_message": "under maintenance"}}))
    with pytest.raises(SnapGenError, match="temporarily under maintenance"):
        await server.generate_image("a cat", model="muse-image")


# ---------------------------------------------------------------- models added 2026-12
def test_nano_banana_3_has_8k_and_the_wide_ratio_list():
    assert build("nano-banana-3", options={"resolution": "8K", "aspect_ratio": "8:1"})[1]["resolution"] == "8K"
    assert build("nano-banana-2.1", options={"aspect_ratio": "4:5"})[1]["aspect_ratio"] == "4:5"
    with pytest.raises(SnapGenError, match="aspect_ratio"):
        build("nano-banana-2-lite", options={"aspect_ratio": "4:5"})


def test_seedance_26_and_happywan_use_the_v2_route():
    for model, res, seconds, images in (("seedance-2.6", "4k", 30, 30), ("seedance-2.6-flash", "480p", 30, 10),
                                        ("happywan", "480p", 45, 50), ("happywan-prime", "1080p", 45, 50)):
        ep, f = build(model, options={"resolution": res, "duration": seconds}, image_urls=["i"] * images)
        assert ep == "/video-gen/seedance-v2" and f["model"] == model and f["mode"] == "omni"
        assert len(f["reference_images"]) == images
        with pytest.raises(SnapGenError, match="duration"):
            build(model, options={"duration": seconds + 1})
        with pytest.raises(SnapGenError, match=f"at most {images} reference images"):
            build(model, image_urls=["i"] * (images + 1))
        _, f = build(model, options={"mode": "frames"}, image_urls=["start", "end"])
        assert f["start_frame"] == "start" and f["last_frame"] == "end" and "reference_images" not in f
        with pytest.raises(SnapGenError, match="only start/last frame images"):
            build(model, options={"mode": "frames"}, image_urls=["a"], video_urls=["v"])
    for model, res in (("seedance-2.6", "480p"), ("seedance-2.6-flash", "4k"), ("happywan", "4k")):
        with pytest.raises(SnapGenError, match="resolution"):
            build(model, options={"resolution": res})


def test_prompt_limits_follow_the_model():
    assert build("seedance-2.6", prompt="x" * 15000)
    with pytest.raises(SnapGenError, match="at most 15000"):
        build("seedance-2.6", prompt="x" * 15001)
    assert build("happywan", prompt="x" * 20000)
    with pytest.raises(SnapGenError, match="at most 10000"):
        build("kling-video-4-5-preview", prompt="x" * 10001)


def test_kling_45_preview_frames_ingredients_and_upgrade():
    ep, f = build("kling-video-4-5-preview", options={"duration": 45, "aspect_ratio": "21:9"}, image_urls=["a", "b"])
    assert ep == "/video-gen/kling" and f["mode"] == "480p" and f["ref_images"] == ["a", "b"]
    with pytest.raises(SnapGenError, match="at most 2 images"):
        build("kling-video-4-5-preview", image_urls=["a", "b", "c"])
    assert build("kling-video-4-5-preview", options={"mode_image": "ingredient"}, image_urls=["i"] * 10)
    with pytest.raises(SnapGenError, match="mode"):
        build("kling-video-4-5-preview", options={"mode": "720p"})
    with pytest.raises(SnapGenError, match="does not support reference videos"):
        build("kling-video-4-5-preview", video_urls=["v"])
    ep, f = build("kling-video-4-5-draft-upgrade", prompt="", history_uuids=["d1"])
    assert ep == "/video-gen/kling/upgrade-draft" and f == {"ref_history": ["d1"]}


def test_muse_2_references():
    ep, f = build("muse-2", options={"duration": 30}, image_urls=["u"] * 9, history_uuids=["h"], audio_urls=["a"])
    assert ep == "/video-gen/muse-2" and "model" not in f and "image_mode" not in f
    assert len(f["file_urls"]) == 9 and f["ref_history"] == ["h"] and f["ref_audios"] == ["a"]
    _, f = build("muse-2", options={"image_mode": "frame"}, image_urls=["s", "e"], audio_urls=["a"])
    assert f["first_frame"] == "s" and f["last_frame"] == "e" and f["ref_audios"] == ["a"] and "file_urls" not in f
    assert len(build("muse-2", video_urls=["v"] * 5)[1]["ref_videos"]) == 5
    with pytest.raises(SnapGenError, match="not both"):
        build("muse-2", image_urls=["u"], video_urls=["v"])
    with pytest.raises(SnapGenError, match="not both"):
        build("muse-2", history_uuids=["h"], video_urls=["v"])
    with pytest.raises(SnapGenError, match="at most 10 reference images"):
        build("muse-2", image_urls=["u"] * 10, history_uuids=["h"])
    with pytest.raises(SnapGenError, match="must be image URLs"):
        build("muse-2", options={"image_mode": "frame"}, history_uuids=["h"])
    with pytest.raises(SnapGenError, match="duration"):
        build("muse-2", options={"duration": 31})


def test_kling_21_is_removed():
    for model in ("kling-video-2-1-5s", "kling-video-2-1-10s"):
        with pytest.raises(SnapGenError, match="Unknown model"):
            registry.get_model(model)


@respx.mock
async def test_draft_upgrade_sends_no_prompt():
    route = respx.post(f"{BASE}/video-gen/kling/upgrade-draft").mock(
        return_value=httpx.Response(200, json={"uuid": "up"}))
    out = await server.extend_video("kling-video-4-5-draft-upgrade", "draft-uuid")
    body = route.calls[0].request.content.decode()
    assert out["uuid"] == "up" and "ref_history=draft-uuid" in body and "prompt" not in body


def test_gpt_image_26():
    for model in ("gpt-image-2.6-flare", "gpt-image-2.6-sunburst"):
        ep, f = build(model, options={"mode": "max", "resolution": "12K"}, history_uuids=["h"])
        assert ep == f"/imagen/{model}" and f["mode"] == "max" and f["ref_history"] == ["h"]
        assert not registry.get_model(model).premium


def test_grok_image_takes_at_most_6():
    with pytest.raises(SnapGenError, match="between 1 and 6"):
        build("grok-image", options={"num_result": 7})


def test_kling_30_always_sends_tier_and_resolution():
    # A plain "professional" is charged as professional but runs as standard 720p.
    assert build("kling-video-3-0")[1]["mode"] == "standard_720"
    assert build("kling-video-3-0", options={"mode": "professional_4K"})[1]["mode"] == "professional_4K"
    with pytest.raises(SnapGenError, match="mode"):
        build("kling-video-3-0", options={"mode": "professional"})


def test_seedance_25_flash_and_draft():
    assert build("seedance-2.5-flash", options={"speed": "slow"})[1]["speed"] == "slow"
    _, f = build("seedance-2.5-draft")
    assert f["resolution"] == "480p" and "mode" not in f  # the backend default 720p is invalid for a draft
    ep, f = build("seedance-2.5-draft-upgrade", prompt="", options={"resolution": "4k"}, history_uuids=["d"])
    assert ep == "/video-gen/seedance/upgrade-draft" and f == {"resolution": "4k", "ref_history": ["d"]}

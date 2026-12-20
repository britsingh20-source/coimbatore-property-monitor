import json

import telegram_channel_prompt as tcp


JOB = {
    "video_id": "abc123",
    "source_url": "https://www.youtube.com/watch?v=abc123",
    "property_location": "Maharani Avenue, Vadavalli South, Coimbatore, Tamil Nadu",
    "property": {
        "property_type": "Independent House",
        "land_area": "3.5 Cents",
        "price": "₹1.20 Crore",
        "approval": "DTCP Approved",
        "road_width": "NOT SPECIFIED",
    },
    "verified_facts": "3 bedrooms with attached bathrooms., Call 9876543210 for visit., Borewell and Siruvani water.",
}


def test_exact_format_without_phone():
    msg, reason = tcp.build_channel_prompt(JOB)
    assert reason == "ok"
    assert msg.splitlines() == [
        "PROMPT",
        "Area: Vadavalli",
        "Location: Vadavalli South, Coimbatore",
        "Type: Independent House",
        "Land: 3.5 Cents",
        "Price: ₹1.20 Crore",
        "Approval: DTCP Approved",
        "Facts: 3 bedrooms with attached bathrooms; Borewell and Siruvani water",
        "YouTube: https://www.youtube.com/watch?v=abc123",
        "Channel: kathavuen",
    ]
    assert "9876543210" not in msg


def test_missing_compulsory_fields_skip():
    for field, value in (("price", "NOT SPECIFIED"), ("property_type", "Commercial Shop")):
        job = json.loads(json.dumps(JOB))
        job["property"][field] = value
        assert tcp.build_channel_prompt(job)[0] is None
    job = json.loads(json.dumps(JOB))
    job["property_location"] = "Coimbatore"
    assert tcp.build_channel_prompt(job)[0] is None
    job = json.loads(json.dumps(JOB))
    job["source_url"] = ""
    msg, reason = tcp.build_channel_prompt(job)
    assert msg is None and "YouTube" in reason


def test_area_and_channel_per_zone():
    cases = {
        "Teachers Colony, Karamadai, Coimbatore": ("Karamadai", "smartbuycart7"),
        "Bilichi, Coimbatore": ("Karamadai", "smartbuycart7"),
        "P&T Colony, Kavundampalayam": ("Vadavalli", "kathavuen"),
        "Keeranatham, Saravanampatti, Coimbatore": ("Saravanampatti", "veeducbe7"),
        "Cheran Ma Nagar, Coimbatore": ("Saravanampatti", "veeducbe7"),
        "Thoppampatti, Thudiyalur, Coimbatore": ("Idigarai", "veeduvaanga"),
        "GN Mills, Coimbatore": ("Idigarai", "veeduvaanga"),
        "Singanallur, Coimbatore": ("Other", "AUTO"),
        # Annur-Mettupalayam road is not the Karamadai-side Mettupalayam Road
        "Pogalur, Annur to Mettupalayam Road, Coimbatore": ("Other", "AUTO"),
        "Mettupalayam Road, Vellamalai, Coimbatore": ("Karamadai", "smartbuycart7"),
    }
    for location, (area, channel) in cases.items():
        job = json.loads(json.dumps(JOB))
        job["property_location"] = location
        msg, reason = tcp.build_channel_prompt(job)
        assert reason == "ok", location
        assert f"Area: {area}" in msg.splitlines(), location
        assert msg.splitlines()[-1] == f"Channel: {channel}", location


def test_type_mapping():
    assert tcp._type("Vacant Land") == "Residential Plot"
    assert tcp._type("Independent House / Duplex Villa") == "Villa"
    assert tcp._type("Residential Plots & Independent Houses") == ""


class _Resp:
    ok = True
    status_code = 200
    content = b"x"
    text = ""

    def json(self):
        return {"ok": True, "result": {"message_id": 7}}


def test_posts_once_then_skips_duplicate(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(tcp.requests, "post", lambda url, **kw: calls.append(kw) or _Resp())
    state = tmp_path / "state.json"
    assert tcp.post_to_channel(JOB, "TOKEN", "@chan", state) == 7
    assert calls[0]["data"]["chat_id"] == "@chan"
    other = dict(JOB, video_id="different")  # same project/price/location
    assert tcp.post_to_channel(other, "TOKEN", "@chan", state) is None
    assert len(calls) == 1


def test_failure_never_raises(tmp_path, monkeypatch):
    def boom(url, **kw):
        raise RuntimeError("network down")
    monkeypatch.setattr(tcp.requests, "post", boom)
    assert tcp.post_to_channel(JOB, "TOKEN", "@chan", tmp_path / "s.json") is None
    assert not (tmp_path / "s.json").exists()


def test_no_channel_configured_is_noop(tmp_path, monkeypatch):
    monkeypatch.delenv("TELEGRAM_PROMPT_CHANNEL", raising=False)
    assert tcp.post_to_channel(JOB, "TOKEN", None, tmp_path / "s.json") is None


def test_detailed_prompt_has_no_phone_and_one_document_post(tmp_path, monkeypatch):
    detailed = tcp.build_detailed_prompt(JOB)
    assert "9003787621" not in detailed and "SITE VISIT" not in detailed
    assert "VERIFIED PROPERTY INFORMATION" in detailed
    calls = []
    monkeypatch.setattr(tcp.requests, "post", lambda url, **kw: calls.append((url, kw)) or _Resp())
    tcp.post_to_channel(JOB, "TOKEN", "@chan", tmp_path / "s.json")
    assert len(calls) == 1 and calls[0][0].endswith("/sendDocument")
    assert calls[0][1]["data"]["caption"].startswith("PROMPT\n")


def test_caption_fits_telegram_limit():
    job = json.loads(json.dumps(JOB))
    job["verified_facts"] = ", ".join(f"Fact number {i} about the house is verified." for i in range(80))
    msg, _ = tcp.build_channel_prompt(job)
    cap = tcp.fit_caption(msg)
    assert len(cap) <= 1024 and cap.endswith("Channel: kathavuen") and "Price: ₹1.20 Crore" in cap

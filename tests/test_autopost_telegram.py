import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "autopost"))
import write_job  # noqa: E402
import telegram_flow  # noqa: E402

CH = {"slug": "veedu-vaanga", "name": "Veedu Vaanga", "phone": "9629627467"}
GOOD = {
    "voice_text": ("Just three to five lakhs advance kuduthaa, sontha duplex veedu ungalukku! Nambave mudiyalaya? "
                   "Konjam kavaninga... Kinathukadavu la, east facing, DTCP approved duplex house, main road pakkam. "
                   "Adutha highlight... thirteen eighty five square feet, two BHK, semi furnished, covered car parking. "
                   "Ninety percent bank loan kidaikkum. Price fifty six and half lakhs. Visit book panna "
                   "nine six two nine, six two seven, four six seven ku call pannunga."),
    "turn1": "Konjam kavaninga", "turn2": "Adutha highlight",
    "caption": "🏠 ₹56.5 Lakhs ...\n📞 Site visit: 9629627467\n\n#CoimbatoreProperty #KinathukadavuProperty #CoimbatoreRealEstate",
    "yt_title": "2BHK Duplex House ₹56.5 Lakhs | Kinathukadavu #Shorts",
}
AVOID = {"pivots": ["Nalla news enna na"], "openings": [], "hooks": [], "last_format": None}


class WriteJobTests(unittest.TestCase):
    def test_spoken_phone(self):
        self.assertEqual(write_job.spoken_phone("9003787621"), "nine double zero three, seven eight seven, six two one")
        self.assertEqual(write_job.spoken_phone("9629627467"), "nine six two nine, six two seven, four six seven")
        self.assertEqual(write_job.spoken_phone("7708781135"), "seven seven zero eight, seven eight one, one three five")
        self.assertEqual(write_job.spoken_phone("7845844721"), "seven eight four five, eight four four, seven two one")

    def test_good_script_passes(self):
        self.assertEqual(write_job.check(GOOD, CH, write_job.spoken_phone(CH["phone"]), AVOID, False), [])

    def test_rules_catch_problems(self):
        bad = dict(GOOD, voice_text=GOOD["voice_text"].replace("Ninety percent", "90% loan, no broker"),
                   turn1="Nalla news enna na", caption=GOOD["caption"] + " #Extra")
        problems = " | ".join(write_job.check(bad, CH, write_job.spoken_phone(CH["phone"]), AVOID, False))
        bad["voice_text"] += " BigDeal Properties tharaanga."
        bad["turn1"] = "Nalla news enna na?"
        problems = " | ".join(write_job.check(bad, CH, write_job.spoken_phone(CH["phone"]), AVOID, False))
        for part in ("digits", "no broker", "used recently", "3 hashtags", "company"):
            self.assertIn(part, problems)


class FindVideoIdTests(unittest.TestCase):
    def test_reply_to_prompt_message(self):
        queue = {"prompts": [{"video_id": "c9m7GtMgzP4", "prompt_message_id": 1915}]}
        msg = {"video": {"file_id": "x"}, "reply_to_message": {"message_id": 1915}}
        self.assertEqual(telegram_flow.find_video_id(msg, "", queue), "c9m7GtMgzP4")

    def test_caption_and_hint(self):
        self.assertEqual(telegram_flow.find_video_id({"caption": "VIDEO_ID: c9m7GtMgzP4"}, "", {}), "c9m7GtMgzP4")
        self.assertEqual(telegram_flow.find_video_id({}, "c9m7GtMgzP4", {}), "c9m7GtMgzP4")
        self.assertEqual(telegram_flow.find_video_id({}, "", {}), "")


if __name__ == "__main__":
    unittest.main()

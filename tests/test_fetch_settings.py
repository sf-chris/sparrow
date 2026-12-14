"""The Fetch Agent follows the request's resolved preference contract
(Settings › Defaults and the person's own), never the legacy app config, and
carries the copy-choosing standards (stereo playback, HEVC fine, smallest
healthy copy when smaller files are preferred)."""
import json
import re
import unittest

from backend.agents import acquisition_review, prompts
from backend.agents.models import AgentSession, Job
from backend.models import Quality, SparrowConfig


def settings_in(prompt: str) -> dict:
    block = prompt.split("## Settings for this request", 1)[1]
    return json.loads(re.search(r"\{.*?\n\}", block, re.S).group(0))


def contract_job(**values):
    return Job(tmdb_id=1, media_type="movie", title="You Can See Everything", year=2026,
               preferences={"values": values, "sources": {k: "server" for k in values}})


class FetchSettingsTests(unittest.TestCase):
    def test_the_contract_wins_over_the_legacy_config(self):
        cfg = SparrowConfig(prefer_smaller_files=False, quality_preference=Quality.Q_720P,
                            season_pack_size_limit_gb=0)
        job = contract_job(prefer_smaller_files=True, preferred_quality="1080p", max_file_size_gb=8)
        prompt = prompts.fetch_system(AgentSession(), job, "", cfg=cfg)
        settings = settings_in(prompt)
        self.assertIs(settings["prefer_smaller_files"], True)
        self.assertEqual(settings["preferred_quality"], "1080p")
        self.assertEqual(settings["max_file_size_gb"], 8)
        self.assertNotIn('"prefer_smaller_files": false', prompt)

    def test_a_job_without_a_contract_falls_back_to_the_config(self):
        cfg = SparrowConfig(prefer_smaller_files=True, quality_preference=Quality.Q_720P)
        job = Job(tmdb_id=1, media_type="movie", title="Old request", year=2020)
        settings = settings_in(prompts.fetch_system(AgentSession(), job, "", cfg=cfg))
        self.assertEqual((settings["prefer_smaller_files"], settings["preferred_quality"],
                          settings["max_file_size_gb"]), (True, "720p", "none"))

    def test_the_contract_alone_is_enough(self):
        job = contract_job(prefer_smaller_files=True, max_file_size_gb=0)
        settings = settings_in(prompts.fetch_system(AgentSession(), job, ""))
        self.assertEqual((settings["prefer_smaller_files"], settings["max_file_size_gb"]), (True, "none"))

    def test_both_fetch_prompts_carry_the_copy_standards(self):
        job = contract_job(prefer_smaller_files=True)
        for scouting in (True, False):
            prompt = prompts.fetch_system(AgentSession(), job, "", cfg=SparrowConfig(), scouting=scouting)
            self.assertIn("levelled stereo", prompt)
            self.assertIn("Atmos", prompt)
            self.assertIn("HEVC/x265", prompt)
            self.assertIn("take the smallest", prompt)

    def test_the_pick_review_says_the_same(self):
        self.assertIn("levelled stereo", acquisition_review.REVIEW_SYSTEM)
        self.assertIn("better_row", acquisition_review.REVIEW_SYSTEM)
        job = contract_job(prefer_smaller_files=True)
        rows = [{"rid": "r1", "name": "Film.2026.1080p.x265", "coverage": "single", "files": 1, "dual": False,
                 "subs": True, "episode_size": 2.3e9, "size": 2.3e9, "seeders": 100, "quality": "1080p",
                 "source": "web"}]
        line = acquisition_review.record(job, [], rows, "r1", "smallest healthy copy")
        self.assertIn("smaller files preferred", line)
        line = acquisition_review.record(contract_job(prefer_smaller_files=False), [], rows, "r1", "ok")
        self.assertNotIn("smaller files preferred", line)


if __name__ == "__main__":
    unittest.main()

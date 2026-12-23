
import unittest

from core.qwen_worker import QwenWorker, QwenWorkerError


class QwenSkillSelectionTests(unittest.TestCase):

    def test_valid_selection_is_accepted(self):
        result = QwenWorker._validate_skill_selection({
            "selected_skills": [
                {
                    "name": "godot-animation",
                    "reason": "The task requires walking animations.",
                },
                {
                    "name": "godot-character",
                    "reason": "The player needs movement logic.",
                },
            ],
            "additional_search_terms": [
                "SpriteFrames",
                "AnimationTree",
            ],
        })

        self.assertEqual(len(result["selected_skills"]), 2)
        self.assertEqual(
            result["selected_skills"][0]["name"],
            "godot-animation",
        )
        self.assertIn(
            "AnimationTree",
            result["additional_search_terms"],
        )

    def test_duplicate_skills_are_removed(self):
        result = QwenWorker._validate_skill_selection({
            "selected_skills": [
                {"name": "godot-animation", "reason": "First reason."},
                {"name": "godot-animation", "reason": "Second reason."},
            ],
            "additional_search_terms": [],
        })

        self.assertEqual(len(result["selected_skills"]), 1)

    def test_duplicate_search_terms_are_removed(self):
        result = QwenWorker._validate_skill_selection({
            "selected_skills": [],
            "additional_search_terms": [
                "SpriteFrames",
                "SpriteFrames",
                "AnimationTree",
            ],
        })

        self.assertEqual(
            result["additional_search_terms"],
            ["SpriteFrames", "AnimationTree"],
        )

    def test_missing_selected_skills_is_rejected(self):
        with self.assertRaises(QwenWorkerError):
            QwenWorker._validate_skill_selection({
                "additional_search_terms": [],
            })

    def test_missing_search_terms_is_rejected(self):
        with self.assertRaises(QwenWorkerError):
            QwenWorker._validate_skill_selection({
                "selected_skills": [],
            })

    def test_invalid_skill_name_is_rejected(self):
        with self.assertRaises(QwenWorkerError):
            QwenWorker._validate_skill_selection({
                "selected_skills": [
                    {"name": "", "reason": "Invalid."},
                ],
                "additional_search_terms": [],
            })

    def test_invalid_search_term_is_rejected(self):
        with self.assertRaises(QwenWorkerError):
            QwenWorker._validate_skill_selection({
                "selected_skills": [],
                "additional_search_terms": [123],
            })


if __name__ == "__main__":
    unittest.main()

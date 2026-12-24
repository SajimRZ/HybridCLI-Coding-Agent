
import tempfile
import unittest
from pathlib import Path

from core.skill_loader import SkillLoader
from core.skill_retriever import SkillRetriever
from core.skill_selector import (
    SkillSelector,
    SkillSelectionError,
)


class FakeWorker:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def select_skills(
        self,
        request,
        catalog,
        project_context="",
    ):
        self.calls.append({
            "request": request,
            "catalog": catalog,
            "project_context": project_context,
        })

        if not self.responses:
            raise AssertionError("Unexpected worker call")

        return self.responses.pop(0)


class SkillSelectorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

        (self.root / "config.toml").write_text(
            '[skills]\n'
            'directories = ["skills"]\n'
            'max_skill_size_kb = 256\n',
            encoding="utf-8",
        )

        self._write_skill(
            "godot-animation",
            """
name: godot-animation
description: Create animations and configure SpriteFrames in Godot.
tags:
  - animation
  - sprites
keywords:
  - SpriteFrames
  - AnimationTree
related:
  - godot-character
""",
        )

        self._write_skill(
            "godot-character",
            """
name: godot-character
description: Implement character controllers and movement.
tags:
  - character
  - movement
keywords:
  - locomotion
""",
        )

        self._write_skill(
            "godot-ui",
            """
name: godot-ui
description: Build user interfaces and menus in Godot.
tags:
  - ui
  - interface
keywords:
  - Control nodes
""",
        )

        loader = SkillLoader(
            brain_root=self.root,
            config_path=self.root / "config.toml",
        )

        self.retriever = SkillRetriever(loader)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _write_skill(self, name, frontmatter):
        skill_dir = self.root / "skills" / name
        skill_dir.mkdir(parents=True)

        content = (
            "---\n"
            + frontmatter.strip()
            + "\n---\n"
            + f"# {name}\n\n"
            + f"Instructions for {name}.\n"
        )

        (skill_dir / "SKILL.md").write_text(
            content,
            encoding="utf-8",
        )

    async def test_prepare_combines_qwen_and_python_retrieval(self):
        worker = FakeWorker([
            {
                "selected_skills": [
                    {
                        "name": "godot-animation",
                        "reason": "The task needs walking animations.",
                    }
                ],
                "additional_search_terms": [
                    "SpriteFrames",
                    "directional movement",
                ],
            }
        ])

        selector = SkillSelector(worker, self.retriever)

        result = await selector.prepare(
            "Create a walking animation for the player."
        )

        names = {
            skill.skill.name
            for skill in result.all_loaded
        }

        self.assertIn("godot-animation", names)
        self.assertIn("godot-character", names)

        selected = {
            skill.name: skill
            for skill in result.selected_skills
        }

        self.assertIn("qwen", selected["godot-animation"].sources)
        self.assertEqual(result.round_number, 1)

    async def test_unknown_qwen_skill_is_rejected(self):
        """Unknown skill that survives all 3 recovery options raises."""
        worker = FakeWorker([
            {
                "selected_skills": [
                    {
                        "name": "does-not-exist",
                        "reason": "Test.",
                    }
                ],
                "additional_search_terms": [],
            },
            {
                "selected_skills": [
                    {
                        "name": "does-not-exist",
                        "reason": "Still invalid.",
                    }
                ],
                "additional_search_terms": [],
            },
            {
                "selected_skills": [
                    {
                        "name": "does-not-exist",
                        "reason": "Still invalid.",
                    }
                ],
                "additional_search_terms": [],
            },
        ])

        selector = SkillSelector(worker, self.retriever)

        with self.assertRaises(SkillSelectionError):
            await selector.prepare("Create an animation.")

        self.assertEqual(selector.loaded_names, set())

    async def test_fuzzy_match_corrects_hallucinated_skill(self):
        """Option 1: fuzzy match auto-corrects a close-but-wrong skill name."""
        worker = FakeWorker([
            {
                "selected_skills": [
                    {
                        "name": "godot-anim",  # close to 'godot-animation'
                        "reason": "Animation is needed.",
                    }
                ],
                "additional_search_terms": [],
            }
        ])

        selector = SkillSelector(worker, self.retriever)

        result = await selector.prepare("Create an animation.")

        names = {
            skill.skill.name for skill in result.all_loaded
        }
        self.assertIn("godot-animation", names)
        self.assertEqual(result.round_number, 1)

    async def test_suggestions_retry_recovers(self):
        """Option 2: Qwen corrects itself after receiving suggestions."""
        worker = FakeWorker([
            {
                "selected_skills": [
                    {
                        "name": "godot-animationxxx",  # invalid
                        "reason": "Animation.",
                    }
                ],
                "additional_search_terms": [],
            },
            {
                "selected_skills": [
                    {
                        "name": "godot-animation",  # now valid
                        "reason": "Animation is required.",
                    }
                ],
                "additional_search_terms": [],
            },
        ])

        selector = SkillSelector(worker, self.retriever)

        result = await selector.prepare("Create an animation.")

        names = {
            skill.skill.name for skill in result.all_loaded
        }
        self.assertIn("godot-animation", names)
        self.assertEqual(result.round_number, 1)

    async def test_second_round_only_loads_new_skills(self):
        worker = FakeWorker([
            {
                "selected_skills": [
                    {
                        "name": "godot-animation",
                        "reason": "Animation is required.",
                    }
                ],
                "additional_search_terms": [],
            },
            {
                "selected_skills": [
                    {
                        "name": "godot-ui",
                        "reason": "The task also needs a UI.",
                    }
                ],
                "additional_search_terms": [],
            },
        ])

        selector = SkillSelector(worker, self.retriever)

        first = await selector.prepare(
            "Create a character animation."
        )

        first_loaded_names = {
            skill.skill.name
            for skill in first.newly_loaded
        }

        second = await selector.retrieve_additional(
            request="Create a character animation.",
            project_context="The project also contains a settings menu.",
        )

        second_loaded_names = {
            skill.skill.name
            for skill in second.newly_loaded
        }

        self.assertIn("godot-animation", first_loaded_names)
        self.assertIn("godot-ui", second_loaded_names)
        self.assertNotIn("godot-animation", second_loaded_names)

        self.assertEqual(len(second.all_loaded), len(selector.loaded_names))
        self.assertEqual(second.round_number, 2)

    async def test_additional_retrieval_requires_initial_preparation(self):
        worker = FakeWorker([])
        selector = SkillSelector(worker, self.retriever)

        with self.assertRaises(SkillSelectionError):
            await selector.retrieve_additional(
                "Create an animation."
            )

    async def test_build_context_contains_loaded_instructions(self):
        worker = FakeWorker([
            {
                "selected_skills": [
                    {
                        "name": "godot-animation",
                        "reason": "Animation is required.",
                    }
                ],
                "additional_search_terms": [],
            }
        ])

        selector = SkillSelector(worker, self.retriever)

        await selector.prepare("Create an animation.")

        context = selector.build_context()

        self.assertIn("Skill: godot-animation", context)
        self.assertIn(
            "Instructions for godot-animation.",
            context,
        )


if __name__ == "__main__":
    unittest.main()

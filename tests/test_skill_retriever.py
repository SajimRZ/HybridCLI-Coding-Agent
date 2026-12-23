
import tempfile
import unittest
from pathlib import Path

from core.skill_loader import SkillLoader
from core.skill_retriever import SkillRetriever, SkillRetrieverError


class SkillRetrieverTests(unittest.TestCase):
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
description: Create and configure animations in Godot.
tags:
  - animation
  - sprites
keywords:
  - SpriteFrames
  - AnimationTree
triggers:
  - animated character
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
related:
  - godot-animation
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
  - layout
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
            + "Test skill instructions.\n"
        )

        (skill_dir / "SKILL.md").write_text(
            content,
            encoding="utf-8",
        )

    def test_catalog_contains_metadata_without_loading_bodies(self):
        entries = self.retriever.catalog()
        names = {entry["name"] for entry in entries}

        self.assertEqual(
            names,
            {
                "godot-animation",
                "godot-character",
                "godot-ui",
            },
        )

        # Catalog generation should not call SkillLoader.load().
        original_load = self.retriever.loader.load

        def fail_if_loaded(*args, **kwargs):
            raise AssertionError("Catalog should not load skill bodies")

        self.retriever.loader.load = fail_if_loaded

        try:
            self.retriever.catalog()
        finally:
            self.retriever.loader.load = original_load

    def test_synonym_retrieval_finds_animation_skill(self):
        results = self.retriever.retrieve(
            "Create a walking animation for the player."
        )

        names = {candidate.name for candidate in results}

        self.assertIn("godot-animation", names)

    def test_related_skills_are_expanded(self):
        results = self.retriever.retrieve(
            query="",
            selected_names=["godot-animation"],
        )

        names = {candidate.name for candidate in results}

        self.assertIn("godot-animation", names)
        self.assertIn("godot-character", names)

    def test_explicit_selection_is_preserved(self):
        results = self.retriever.retrieve(
            query="unrelated request",
            limit=1,
            selected_names=["godot-ui"],
        )

        names = {candidate.name for candidate in results}

        self.assertIn("godot-ui", names)

    def test_unknown_explicit_skill_is_rejected(self):
        with self.assertRaises(SkillRetrieverError):
            self.retriever.retrieve(
                query="make a menu",
                selected_names=["not-a-real-skill"],
            )

    def test_load_selected_deduplicates_names(self):
        loaded = self.retriever.load_selected(
            ["godot-animation", "godot-animation"]
        )

        self.assertEqual(len(loaded), 1)
        self.assertEqual(
            loaded[0].skill.name,
            "godot-animation",
        )


if __name__ == "__main__":
    unittest.main()

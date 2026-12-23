from __future__ import annotations

import json
import tomllib

from pathlib import Path
from typing import Any

import httpx


class QwenWorkerError(Exception):
    pass


class QwenWorker:
    def __init__(self, config_path: Path):
        with config_path.open("rb") as file:
            config = tomllib.load(file)

        settings = config.get("worker", {})

        self.base_url = settings.get(
            "base_url",
            "http://127.0.0.1:8080/v1",
        ).rstrip("/")

        self.model = settings.get(
            "model",
            "q35-4b",
        )

        self.api_key = settings.get(
            "api_key",
            "local",
        )

        self.temperature = float(
            settings.get("temperature", 0.3)
        )

        self.max_tokens = int(
            settings.get("max_tokens", 1024)
        )

        self.timeout = float(
            settings.get("timeout_seconds", 180)
        )

        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )

    async def close(self) -> None:
        await self.client.aclose()

    
    @staticmethod
    def _build_skill_selection_prompt() -> str:
        return """
You are Brain's skill-selection specialist.

Your job is to identify which available skills will help another
worker complete the user's task.

You do not execute tools, modify files, or perform the task yourself.

You receive:
- The user's objective.
- Project reconnaissance context, if available.
- A catalog of available skills with names and descriptions.

Selection rules:
1. Select every skill that could materially help with the task.
2. Prefer recall over precision. Missing an important skill is worse
   than selecting a few additional useful skills.
3. Consider skills that address different parts of the task.
4. Use the skill names exactly as provided in the catalog.
5. Do not invent skill names.
6. Use additional_search_terms for relevant technical concepts,
   APIs, nodes, classes, systems, and implementation details.
7. Do not select skills merely because they share generic words
   with the request.
8. Do not write implementation plans or perform the task.

Return exactly one JSON object in this format:

{
  "selected_skills": [
    {
      "name": "exact-skill-name",
      "reason": "Why this skill is relevant."
    }
  ],
  "additional_search_terms": [
    "technical concept",
    "API or system name"
  ]
}

Return valid JSON only. Do not use Markdown fences or explanations.
""".strip()

    @staticmethod
    def _validate_skill_selection(
        result: dict[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(result, dict):
            raise QwenWorkerError(
                "Skill selection must be a JSON object."
            )

        selected = result.get("selected_skills")
        search_terms = result.get("additional_search_terms")

        if not isinstance(selected, list):
            raise QwenWorkerError(
                "Skill selection is missing a selected_skills list."
            )

        if not isinstance(search_terms, list):
            raise QwenWorkerError(
                "Skill selection is missing an "
                "additional_search_terms list."
            )

        normalized_skills = []
        seen_names = set()

        for item in selected:
            if not isinstance(item, dict):
                raise QwenWorkerError(
                    "Each selected skill must be an object."
                )

            name = item.get("name")
            reason = item.get("reason", "")

            if not isinstance(name, str) or not name.strip():
                raise QwenWorkerError(
                    "Each selected skill must have a non-empty name."
                )

            if not isinstance(reason, str):
                raise QwenWorkerError(
                    f"Invalid selection reason for skill {name!r}."
                )

            name = name.strip()

            if name in seen_names:
                continue

            seen_names.add(name)

            normalized_skills.append({
                "name": name,
                "reason": reason.strip(),
            })

        normalized_terms = []

        for term in search_terms:
            if not isinstance(term, str):
                raise QwenWorkerError(
                    "Every additional search term must be a string."
                )

            term = term.strip()

            if term and term not in normalized_terms:
                normalized_terms.append(term)

        return {
            "selected_skills": normalized_skills,
            "additional_search_terms": normalized_terms,
        }

    async def select_skills(
        self,
        request: str,
        catalog: list[dict[str, Any]],
        project_context: str = "",
    ) -> dict[str, Any]:
        """
        Ask the same Qwen worker to select skills from a lightweight catalog.

        This call does not expose MCP tools to the model.
        """
        if not isinstance(request, str) or not request.strip():
            raise QwenWorkerError(
                "Skill selection requires a non-empty request."
            )

        if not isinstance(catalog, list):
            raise QwenWorkerError(
                "Skill catalog must be a list."
            )

        user_payload = {
            "request": request,
            "project_context": project_context,
            "available_skills": catalog,
        }

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": self._build_skill_selection_prompt(),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        user_payload,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                },
            ],
            "temperature": 0.1,
            "max_tokens": min(self.max_tokens, 1024),
            "response_format": {
                "type": "json_object",
            },
        }

        try:
            response = await self.client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
            )

            response.raise_for_status()
            data = response.json()

        except httpx.TimeoutException as exc:
            raise QwenWorkerError(
                f"Qwen skill selection timed out: {exc}"
            ) from exc

        except httpx.HTTPStatusError as exc:
            raise QwenWorkerError(
                f"llama.cpp returned HTTP "
                f"{exc.response.status_code} during skill selection: "
                f"{exc.response.text[:2000]}"
            ) from exc

        except httpx.HTTPError as exc:
            raise QwenWorkerError(
                f"Could not connect to llama.cpp for skill selection: {exc}"
            ) from exc

        except ValueError as exc:
            raise QwenWorkerError(
                "llama.cpp returned invalid JSON during skill selection."
            ) from exc

        try:
            content = data["choices"][0]["message"]["content"]

            if not isinstance(content, str):
                raise ValueError("Content is not text.")

            result = json.loads(content)

        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise QwenWorkerError(
                "Qwen returned an invalid skill-selection response. "
                f"Raw response: {str(data)[:2000]}"
            ) from exc

        return self._validate_skill_selection(result)


    @staticmethod
    def _build_system_prompt(
        tools: list[dict[str, Any]],
    ) -> str:
        tool_data = json.dumps(
            tools,
            ensure_ascii=False,
            separators=(",", ":"),
        )

        return f"""
You are the reasoning and implementation worker inside Brain.

You do not execute tools yourself.
You request tool execution by returning a structured JSON response.
The Python runtime validates and executes every tool request.

You must return exactly one JSON object.

There are two valid response types.

1. Request a tool:

{{
  "type": "tool_call",
  "tool": "server.tool_name",
  "arguments": {{}}
}}

2. Finish the response:

{{
  "type": "final",
  "content": "Your response here."
}}

Rules:
- Never invent tool names.
- Only request tools listed in the available tools.
- Arguments must match the tool's input schema.
- Do not claim a tool succeeded before receiving its result.
- When a tool returns an error, inspect it before deciding what to do.
- You may request multiple tools sequentially, but only one per response.
- When the task is complete, return a final response.
- Do not wrap JSON in Markdown fences.
- Do not include explanations outside the JSON object.

Available tools:

{tool_data}
""".strip()

    @staticmethod
    def _convert_messages(
        messages: list[dict[str, Any]],
        system_prompt: str,
    ) -> list[dict[str, str]]:
        result = [
            {
                "role": "system",
                "content": system_prompt,
            }
        ]

        for message in messages:
            role = message.get("role")
            content = message.get("content", "")

            if role == "system":
                # Workflow or task context becomes part
                # of the system instructions.
                result[0]["content"] += (
                    "\n\nAdditional task context:\n"
                    + str(content)
                )

            elif role in ("user", "assistant"):
                result.append({
                    "role": role,
                    "content": str(content),
                })

            elif role == "tool":
                status = message.get(
                    "tool_status",
                    "unknown",
                )

                name = message.get(
                    "name",
                    "unknown",
                )

                result.append({
                    "role": "user",
                    "content": (
                        f"Tool result from {name} "
                        f"(status: {status}):\n"
                        f"{content}\n\n"
                        "Use this actual result to decide "
                        "your next action."
                    ),
                })

        return result

    async def respond(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:

        system_prompt = self._build_system_prompt(tools)

        api_messages = self._convert_messages(
            messages,
            system_prompt,
        )

        payload = {
            "model": self.model,
            "messages": api_messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "response_format": {
                "type": "json_object",
            },
        }

        try:
            response = await self.client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
            )

            response.raise_for_status()

            data = response.json()

        except httpx.TimeoutException as exc:
            raise QwenWorkerError(
                f"Qwen request timed out: {exc}"
            ) from exc

        except httpx.HTTPStatusError as exc:
            raise QwenWorkerError(
                f"llama.cpp returned HTTP "
                f"{exc.response.status_code}: "
                f"{exc.response.text[:2000]}"
            ) from exc

        except httpx.HTTPError as exc:
            raise QwenWorkerError(
                f"Could not connect to llama.cpp: {exc}"
            ) from exc

        except ValueError as exc:
            raise QwenWorkerError(
                "llama.cpp returned invalid JSON."
            ) from exc

        try:
            content = data["choices"][0]["message"]["content"]

            if not isinstance(content, str):
                raise ValueError("Content is not text.")

            result = json.loads(content)

        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise QwenWorkerError(
                "Qwen did not return a valid JSON response. "
                f"Raw response: {str(data)[:2000]}"
            ) from exc

        if not isinstance(result, dict):
            raise QwenWorkerError(
                "Qwen response must be a JSON object."
            )

        return result
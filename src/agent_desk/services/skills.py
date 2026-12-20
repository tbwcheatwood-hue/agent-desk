"""Skill drafting, installation into Hermes profiles, and live example verification."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from ..contracts import CODING, PERSONAL, WORKSPACES, RunEvent, SkillEntry
from ..paths import _atomic_write
from .context import ServiceContext


class SkillMixin(ServiceContext):
    def list_skills(self) -> list[SkillEntry]:
        return self.store.list_skills()

    @staticmethod
    def _slugify(name: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
        return slug or f"skill-{uuid.uuid4().hex[:6]}"

    def save_skill(
        self,
        *,
        name: str,
        description: str,
        instructions: str,
        version: str = "0.1.0",
        required_tools: list[str] | None = None,
        permission_scope: str = "workspace-only",
        fixture: dict[str, Any] | None = None,
        skill_id: str | None = None,
    ) -> SkillEntry:
        if not name.strip():
            raise ValueError("Skill name is required.")
        if not instructions.strip():
            raise ValueError("Skill instructions are required.")
        now = time.time()
        existing = self.store.get_skill(skill_id) if skill_id else None
        slug = existing.slug if existing else self._slugify(name)
        taken = [s for s in self.store.list_skills() if s.slug == slug and (existing is None or s.id != existing.id)]
        if taken:
            slug = f"{slug}-{uuid.uuid4().hex[:4]}"
        fx = fixture if fixture is not None else (existing.fixture if existing else {})
        if not fx:
            fx = {"prompt": "Reply with exactly: SKILL READY", "expected_contains": ["SKILL READY"]}
        entry = SkillEntry(
            id=existing.id if existing else f"skill-{uuid.uuid4().hex[:10]}",
            name=name.strip(),
            slug=slug,
            version=version.strip() or ("0.1.0" if existing is None else existing.version),
            description=description.strip(),
            instructions=instructions.strip(),
            required_tools=list(required_tools if required_tools is not None else (existing.required_tools if existing else [])),
            permission_scope=permission_scope,
            source=existing.source if existing else "user",
            status=existing.status if existing else "draft",
            fixture=fx,
            last_verified_at=existing.last_verified_at if existing else None,
            last_verified_result=existing.last_verified_result if existing else "",
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        self.store.add_skill(entry)
        if existing and existing.status in ("installed", "verified", "failed"):
            self.install_skill(entry.id, publish=True)
        return self.store.get_skill(entry.id)  # type: ignore[return-value]

    def delete_skill(self, skill_id: str) -> None:
        skill = self.store.get_skill(skill_id)
        if skill is None:
            return
        for ws in WORKSPACES:
            path = self.paths.profile_home(ws) / "skills" / skill.slug / "SKILL.md"
            if path.exists():
                path.unlink()
        self.store.delete_skill(skill_id)

    def install_skill(self, skill_id: str, *, workspace: str = CODING, publish: bool = False) -> SkillEntry:
        skill = self.store.get_skill(skill_id)
        if skill is None:
            raise ValueError("Unknown skill.")
        # Skills are available to both profiles, but tool permissions come from the
        # workspace scope, never from the skill text.
        for ws in WORKSPACES:
            folder = self.paths.profile_home(ws) / "skills" / skill.slug
            folder.mkdir(parents=True, exist_ok=True)
            body = (
                "---\n"
                f"name: {skill.name}\n"
                f"description: {json.dumps(skill.description or skill.name)}\n"
                f"version: {skill.version}\n"
                "---\n\n"
                f"{skill.instructions.strip()}\n"
            )
            _atomic_write(folder / "SKILL.md", body, 0o644)
        new_status = "installed" if not publish else (skill.status if skill.status in ("verified", "failed") else "installed")
        self.store.update_skill(skill_id, status=new_status, updated_at=time.time())
        return self.store.get_skill(skill_id)  # type: ignore[return-value]

    def verify_skill(self, skill_id: str, workspace: str = PERSONAL) -> SkillEntry:
        """Run the skill against a real model example through the selected provider."""
        skill = self.store.get_skill(skill_id)
        if skill is None:
            raise ValueError("Unknown skill.")
        fixture = skill.fixture or {}
        prompt = str(fixture.get("prompt") or "Reply with exactly: SKILL READY")
        expected = [str(x) for x in (fixture.get("expected_contains") or ["SKILL READY"])]
        regex = str(fixture.get("expected_regex") or "")
        pid = self.settings.provider(workspace)
        model = self.settings.model(workspace)
        started = time.time()
        try:
            result = self.registry.chat(
                workspace,
                pid,
                model,
                [
                    {"role": "system", "content": f"You are executing an installed Agent Desk skill: {skill.name}.\n{skill.instructions}"},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=400,
                timeout=60.0,
            )
            content = result["content"]
            missing = [x for x in expected if x.lower() not in content.lower()]
            regex_ok = True
            if regex:
                try:
                    regex_ok = re.search(regex, content, flags=re.I | re.S) is not None
                except re.error:
                    regex_ok = False
            passed = bool(content.strip()) and not missing and regex_ok
            summary = (
                f"PASS in {result['latency_ms']:.0f} ms via {pid} ({result.get('served_model') or model}); "
                f"expected substrings satisfied: {', '.join(expected)}."
                if passed
                else f"FAIL via {pid} ({model}): "
                + (f"missing {missing}; " if missing else "")
                + (f"regex {regex!r} did not match; " if not regex_ok else "")
                + f"model said: {content[:160]!r}"
            )
            status = "verified" if passed else "failed"
        except Exception as exc:  # noqa: BLE001
            summary = f"FAIL: the live example could not run through {pid}: {exc}"
            status = "failed"
        self.store.update_skill(skill_id, status=status, last_verified_at=time.time(), last_verified_result=summary, updated_at=time.time())
        self.store.add_event(
            RunEvent(
                run_id="",
                session_id="",
                workspace=workspace,
                kind="runtime_event",
                tool="skill_verify",
                summary=f"Skill '{skill.name}' {status}: {summary}",
                data={"skill_id": skill_id, "status": status, "elapsed_s": round(time.time() - started, 1)},
            )
        )
        return self.store.get_skill(skill_id)  # type: ignore[return-value]

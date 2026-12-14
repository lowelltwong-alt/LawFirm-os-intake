# AI Table of Contents

| Need | Read |
|---|---|
| Understand the repo | `README.md`, `REPO_ROLE.md`, `NON_GOALS.md` |
| Understand authority | `skill-agent-manifest.json`, `repo_topology.yaml`, `contracts.lock.json`, `docs/sibling-repo-entry-points.md`, `docs/lawfirm-os-integration.md` |
| Understand governance-map mirror | `.ai/control/governance-dependency-map-mirror.json`, `scripts/validate_governance_dependency_map_mirror.py`, upstream governance dependency map |
| Understand real-work shadow gate | `docs/real-work-shadow-mode-readiness.md`, upstream Substrate real-work shadow-mode gate |
| Build code | `AGENTS.md`, `docs/ai-handoff/BUILDER_BRIEF.md`, `docs/ai-handoff/FIRST_10_PRS.md` |
| Work on the living budget, attorney-edit capture, or payer guidelines at scale | `docs/living-budget-mvp.md`, `docs/ai-handoff/CODEX_CARRIER_GUIDELINE_SCALE_REQUIREMENT.md`, `src/lawfirm_os_intake/living_budget.py`, `src/lawfirm_os_intake/living_budget_extraction.py`, `src/lawfirm_os_intake/budget_version_capture.py` |
| Understand DAD-style asset & learning layer (ported) | `docs/ai-handoff/LAW_FIRM_OS_DAD_LAYER_ARCHITECTURE_PLAN.md`, `docs/ai-handoff/HARD_KERNELS_FOR_FABLE_DAD_LAYER.md`, `docs/ai-handoff/OPUS_4_8_DAD_LAYER_INTAKE_PROMPT.md`, `docs/ai-handoff/FABLE_MASTER_ARCHITECT_DAD_LAYER_PROMPT.md` |
| Review bounded-leakage calibration candidates | `docs/fable/bounded-leakage-calibration-kernel.opus-draft.md`, `docs/fable/codex-learning-leakage-build-packet.opus-draft.md`, `docs/decisions/TRACE-2026-07-10-cal-dp-candidate-mechanism.md` |
| Review qualitative-rule disclosure candidates | `docs/fable/learning-vs-leakage-hard-kernels.opus-draft.md`, `src/lawfirm_os_intake/lessons/`, `examples/synthetic/lessons/`, `docs/decisions/TRACE-2026-07-10-qrd-disclosure-control.md` |
| Review cross-boundary IFC candidates | `docs/fable/codex-learning-leakage-build-packet.opus-draft.md`, `src/lawfirm_os_intake/outbox/`, `examples/synthetic/outbox/`, `docs/decisions/TRACE-2026-07-10-ifc-crossing-proof.md` |
| Review Chinese-wall conflict candidates | `docs/fable/codex-learning-leakage-build-packet.opus-draft.md`, `src/lawfirm_os_intake/conflicts/`, `examples/synthetic/conflicts/`, `docs/decisions/TRACE-2026-07-10-chinese-wall-candidate.md` |
| Review Stage 6 crosswalk/OCG UI evidence | `docs/ai-handoff/STAGE_6_HANDOFF_REVIEW_UI_QA_CROSSWALK_OCG_EVIDENCE.md`, `src/lawfirm_os_intake/review_ui_crosswalk_ocg_evidence.py`, `apps/legal-intake-budget/src/App.tsx` |
| Use Claude | `CLAUDE.md`, `docs/claude-agent-sdk-operating-contract.md`, `docs/claude-for-legal-lessons.md` |
| Understand workflow | `docs/workflow/intake-to-budget.md`, `workflow/intake-to-budget.workflow.yaml` |
| Understand practice context | `docs/practice-context.md`, `config/context_precedence.yaml` |
| Understand specialists | `docs/agent-architecture.md`, `agents/`, `prompts/`, `harnesses/` |
| Understand chunking/graph | `docs/chunking-and-evidence-graph.md` |
| Understand budgets | `docs/legal-budget-design.md`, `templates/legal-budget-review-form.md`, `docs/carrier-rejection-learning-loop-roadmap.md` |
| Review L&E replay confirmation anchors | `docs/decisions/TRACE-2026-07-18-le-replay-confirmation-anchors.md`, `examples/synthetic/labor-employment/labor-employment-budget-outcome-replay-input-pack.json`, `src/lawfirm_os_intake/labor_employment_budget_outcome_replay_input_pack.py` |
| Review replay-aware L&E workbench evidence | `docs/decisions/TRACE-2026-07-18-le-replay-aware-workbench.md`, `apps/legal-intake-budget/src/fixtures/demo-labor-employment-budget-outcome-replay-input-pack-report.json`, `apps/legal-intake-budget/src/App.tsx` |
| Edit synthetic budget inputs | `docs/synthetic-budget-input-catalog.md`, `config/synthetic-carrier-rate-card.yaml`, `config/budget-driver-policy.yaml`, `config/synthetic-carrier-guideline.yaml`, `config/labor-employment-budget-fact-needs.yaml`, `config/budget_policy.yaml`, `fixtures/synthetic/*-sandbox/` |
| Understand owner handoffs | `DATA_FLOW_MAP.md`, `ENDPOINTS_AND_COMMANDS.md`, `promotion/cross_repo_promotion_package.json` |
| Understand human gates | `docs/human-review.md`, `config/human_gates.yaml` |
| Understand testing and public data | `docs/evaluation-plan.md`, `docs/public-data-test-plan.md`, `docs/synthetic-data-plan.md`, `docs/data/courtlistener-early-case-dataset-strategy.md` |
| Understand review UI drop-in | `apps/legal-intake-budget/README.md`, `apps/legal-intake-budget/CLAUDE_DESIGN_BRIEF.md`, `apps/legal-intake-budget/src/data-contract.ts` |
| Understand Rust readiness | `docs/rust-ingestion-transition-plan.md`, `config/rust-tool-ladder.json`, `docs/decisions/ADR-004-rust-ready-ingestion-boundary.md` |
| Understand failure risk | `PREMORTEM.md`, `THREAT_MODEL.md` |
| Know completion criteria | `DEFINITION_OF_DONE.md`, `ROADMAP.md`, `BUILD_VERIFICATION.md` |

<!-- BEGIN DIGITAL_ASSET_DIRECTORY_TOC_ROWS -->
| Path | What It Is | Tags | Use When |
| --- | --- | --- | --- |
| `.digital-asset/dad-integration.json` | Versioned DAD enrollment contract and approved write boundary. | dad, enrollment, governance | Confirm DAD cadence, control planes, approval IDs, and managed paths. |
| `.digital-asset/context-map.json` | Repo context to DAD asset/control-plane route map. | dad, context, assets | Choose relevant DAD assets, skills, templates, or architecture references for a task. |
| `.digital-asset/governance-map.yaml` | Repo-local governance dependency mirror. | governance, authority, dependencies | Check local authority boundaries and DAD-managed surfaces. |
| `.digital-asset/data-map.yaml` | Repo-local sensitive-boundary and data-movement map. | data-map, privacy, release | Check what data can move through DAD mail or public-facing release paths. |
| `.digital-asset/mail/` | Candidate-only DAD inbox/outbox/archive. | mail, suggestions, daily | Read or send cross-repo suggestions without mutating source authority. |
| `.digital-asset/assets/index.jsonl` | Repo-local metadata-only digital asset cards using compact DAD address layers. | assets, address-model, learning | Record source-owned asset pointers, workflow refs, validation refs, and learning deltas without copying private content. |
<!-- END DIGITAL_ASSET_DIRECTORY_TOC_ROWS -->

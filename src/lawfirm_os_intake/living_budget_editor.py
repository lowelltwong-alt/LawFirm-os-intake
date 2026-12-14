"""Local web editor for the living budget (synthetic-only candidate).

One page, served from the Python standard library on 127.0.0.1. The attorney edits
hours, expenses, and driver counts in a grid. Saving creates a new budget version;
the server works out what changed, so capture does not depend on the browser or on
anyone describing their edits. The page can download the current version as Excel,
and an edited workbook can be read back as a fallback capture path.

Nothing here adopts or submits a budget, calls a model, or reaches a network beyond
the local loopback interface.
"""

from __future__ import annotations

import copy
import io
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .living_budget import LivingBudgetInputError
from .living_budget_editor_page import EDITOR_PAGE
from .living_budget_learning import (
    BudgetVersionStore,
    attribute_edits,
    budget_totals,
    reprice_for_driver_change,
    select_why_prompts,
)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def apply_grid(budget: dict[str, Any], grid: dict[str, Any]) -> dict[str, Any]:
    """Apply edited cells ``{line_id: {"hours": {role: h}, "expenses": x}}`` to a budget."""
    updated = copy.deepcopy(budget)
    known = {line["line_id"] for line in updated["lines"]}
    unknown = set(grid) - known
    if unknown:
        raise LivingBudgetInputError(f"unknown budget lines: {sorted(unknown)}")
    for line in updated["lines"]:
        cells = grid.get(line["line_id"])
        if not cells:
            continue
        for role, hours in cells.get("hours", {}).items():
            if role not in updated["rates_by_role"]:
                raise LivingBudgetInputError(f"unknown role: {role}")
            value = float(hours)
            if not 0 <= value < float("inf"):
                raise LivingBudgetInputError("hours must be zero or more")
            line["hours"][role] = round(value, 4)
        if "expenses" in cells:
            value = float(cells["expenses"])
            if not 0 <= value < float("inf"):
                raise LivingBudgetInputError("expenses must be zero or more")
            line["expenses"] = round(value, 2)
    updated["totals"] = budget_totals(updated)
    return updated


def save_edit(
    template: dict[str, Any],
    store: BudgetVersionStore,
    *,
    drivers: dict[str, float] | None,
    grid: dict[str, Any],
    author: str,
    saved_at: str | None = None,
) -> dict[str, Any]:
    """Save one attorney edit as a new version and return what the system inferred."""
    latest = store.latest()
    if latest is None:
        raise LivingBudgetInputError("no automated draft exists for this matter yet")
    previous = latest["budget"]
    unknown = set(drivers or {}) - set(previous["drivers"])
    if unknown:
        raise LivingBudgetInputError(f"unknown drivers: {sorted(unknown)}")
    edited = reprice_for_driver_change(template, previous, drivers or {})
    edited = apply_grid(edited, grid)
    attributions = attribute_edits(template, previous, edited)
    if not attributions:
        return {"saved": False, "version": latest["version"], "attributions": [], "why_prompts": []}
    record = store.append(edited, author_kind="human_edit", author=author, saved_at=saved_at)
    prompts = select_why_prompts(
        template,
        attributions,
        budget_total_before=previous["totals"]["total"],
        prompts_already_asked=len(store.why_answers()),
    )
    return {
        "saved": True,
        "version": record["version"],
        "totals": record["budget"]["totals"],
        "attributions": attributions,
        "why_prompts": prompts,
    }


def export_xlsx(store: BudgetVersionStore) -> bytes:
    """The latest version as an Excel workbook: a Budget sheet and a Versions sheet."""
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter

    latest = store.latest()
    if latest is None:
        raise LivingBudgetInputError("nothing to export")
    budget = latest["budget"]
    roles = sorted(budget["rates_by_role"])
    book = Workbook()
    sheet = book.active
    sheet.title = "Budget"
    sheet.append(["SYNTHETIC - proposed for review, not adopted or submitted"])
    sheet.append(
        ["Matter", budget["matter_id"], "Version", latest["version"], "Path", budget["scenario_id"]]
    )
    sheet.append([])
    sheet.append(
        [
            "Line",
            "UTBMS code",
            "Stage",
            "Task",
            *[f"{r} hours" for r in roles],
            *[f"{r} rate" for r in roles],
            "Fees",
            "Expenses",
            "Total",
        ]
    )
    first = sheet.max_row + 1
    for line in budget["lines"]:
        row = sheet.max_row + 1
        hours = [float(line["hours"].get(r, 0.0)) for r in roles]
        rates = [float(budget["rates_by_role"][r]) for r in roles]
        hour_cols = [get_column_letter(5 + i) for i in range(len(roles))]
        rate_cols = [get_column_letter(5 + len(roles) + i) for i in range(len(roles))]
        fees = "=" + "+".join(
            f"{h}{row}*{r}{row}" for h, r in zip(hour_cols, rate_cols, strict=True)
        )
        fee_col = get_column_letter(5 + 2 * len(roles))
        exp_col = get_column_letter(6 + 2 * len(roles))
        sheet.append(
            [
                line["line_id"],
                line["utbms_code"],
                line["stage"],
                line["label"],
                *hours,
                *rates,
                fees,
                float(line["expenses"]),
                f"={fee_col}{row}+{exp_col}{row}",
            ]
        )
    last = sheet.max_row
    total_col = get_column_letter(7 + 2 * len(roles))
    sheet.append([])
    sheet.append(
        ["Total", *[None] * (5 + 2 * len(roles)), f"=SUM({total_col}{first}:{total_col}{last})"]
    )
    drivers = book.create_sheet("Drivers")
    drivers.append(["Driver", "Count", "Source"])
    for name, value in sorted(budget["drivers"].items()):
        drivers.append([name, value, budget.get("driver_provenance", {}).get(name, "")])
    versions = book.create_sheet("Versions")
    versions.append(["Version", "Saved at", "Author kind", "Author", "Total", "Edits"])
    for record in store.versions():
        versions.append(
            [
                record["version"],
                record["saved_at"],
                record["author_kind"],
                record["author"],
                record["budget"]["totals"]["total"],
                len(record["edits"]),
            ]
        )
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def read_xlsx_grid(data: bytes) -> dict[str, Any]:
    """Fallback capture: read hours and expenses back from an edited export.

    Returns ``{"grid": ..., "drivers": ...}`` for ``save_edit``. Only the Budget and
    Drivers sheets are read; formulas, formatting, and extra sheets are ignored.
    """
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data), data_only=False)
    sheet = book["Budget"]
    rows = list(sheet.iter_rows(values_only=True))
    header_index = next(i for i, row in enumerate(rows) if row and row[0] == "Line")
    header = [str(c) if c is not None else "" for c in rows[header_index]]
    grid: dict[str, Any] = {}
    for row in rows[header_index + 1 :]:
        if not row or row[0] in (None, "Total"):
            continue
        cells: dict[str, Any] = {"hours": {}}
        for name, value in zip(header, row, strict=False):
            if name.endswith(" hours"):
                cells["hours"][name[: -len(" hours")]] = float(value or 0.0)
            elif name == "Expenses":
                cells["expenses"] = float(value or 0.0)
        grid[str(row[0])] = cells
    drivers = {}
    if "Drivers" in book.sheetnames:
        for name, value, *_ in list(book["Drivers"].iter_rows(values_only=True))[1:]:
            if name is not None and value is not None:
                drivers[str(name)] = float(value)
    return {"grid": grid, "drivers": drivers}


def _state(store: BudgetVersionStore) -> dict[str, Any]:
    versions = store.versions()
    latest = versions[-1]
    return {
        "budget": latest["budget"],
        "version": latest["version"],
        "draft_total": versions[0]["budget"]["totals"]["total"],
        "versions": [
            {
                "version": v["version"],
                "saved_at": v["saved_at"],
                "author_kind": v["author_kind"],
                "author": v["author"],
                "total": v["budget"]["totals"]["total"],
                "edits": len(v["edits"]),
            }
            for v in versions
        ],
        "chain_ok": store.verify_chain(),
    }


def make_handler(template: dict[str, Any], store: BudgetVersionStore, author: str) -> type:
    class Handler(BaseHTTPRequestHandler):
        def _send(
            self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: Any) -> None:
            self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

        def _body(self) -> Any:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 2_000_000:
                raise LivingBudgetInputError("request too large")
            return json.loads(self.rfile.read(length) or b"{}")

        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/":
                self._send(200, EDITOR_PAGE.encode("utf-8"), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._json(200, _state(store))
            elif self.path == "/export.xlsx":
                self._send(
                    200,
                    export_xlsx(store),
                    XLSX_MIME,
                    {"Content-Disposition": 'attachment; filename="budget.xlsx"'},
                )
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            try:
                body = self._body()
                if self.path == "/api/reprice":
                    latest = store.latest()
                    assert latest is not None
                    self._json(
                        200,
                        {
                            "budget": reprice_for_driver_change(
                                template, latest["budget"], body.get("drivers", {})
                            )
                        },
                    )
                elif self.path == "/api/save":
                    result = save_edit(
                        template,
                        store,
                        drivers=body.get("drivers"),
                        grid=body.get("grid", {}),
                        author=author,
                    )
                    self._json(200, {**result, "state": _state(store)})
                elif self.path == "/api/why":
                    store.record_why_answer(
                        version=int(body["version"]),
                        prompt_id=str(body["prompt_id"]),
                        answer=body.get("answer"),
                    )
                    self._json(200, {"recorded": True})
                else:
                    self._json(404, {"error": "not found"})
            except (LivingBudgetInputError, KeyError, ValueError, TypeError) as error:
                self._json(400, {"error": str(error)})

    return Handler


def serve_editor(
    template: dict[str, Any],
    run_dir: str | Path,
    *,
    port: int = 8765,
    author: str = "synthetic-attorney",
) -> ThreadingHTTPServer:
    """Build the loopback-only server. The caller runs ``serve_forever``."""
    store = BudgetVersionStore(run_dir)
    if store.latest() is None:
        raise LivingBudgetInputError("create the automated draft before opening the editor")
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(template, store, author))

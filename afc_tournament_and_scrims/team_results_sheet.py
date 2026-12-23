"""
afc_tournament_and_scrims/team_results_sheet.py - the team results spreadsheet (inbox #684, plan Task 5).

WHY (owner 2026-12-23)
    "let's just be able to upload only the results of teams, without having to add players." The
    owner picked BOTH ways in: typed in the results grid, and a spreadsheet for a whole group. On the
    mockup: "let there be a sample of how the spreadsheet should look like that people can download".

WHAT THIS MODULE OWNS (and nothing else does)
    - THE FORMAT: sheet_header() and HOW_TO_FILL. The group template, the downloadable sample and the
      parser all use them, so the three can never disagree about a column name or a rule.
    - READING: read_sheet() turns xlsx or csv bytes into a table (first sheet only); parse_table()
      turns the table into rows of (placement, kills) per map, with a coded error per bad cell.
    - DECIDING: preview() matches each sheet name to a team in the group (capitals and spaces ignored,
      never a guess between two teams that read the same), checks every map with the shared
      validate_placements, and lists what saving would change. It writes nothing.
    - SAVING: commit() re-reads the same file, refuses unless the preview is clean, and writes every
      map through result_writes.write_team_result_row, the one write every result door uses, so a map
      uploaded here stores exactly what the grid stores for the same numbers.

SHEET FORMAT
    Row 1: "Team", then "MATCH <n> placement", "MATCH <n> kills" for each map ("MATCH 1", never
    "1 of 8": the owner's labelling rule). One row per team below it. Both cells of a map empty = the
    team did not play that map. Kills without a placement = refused. Numbers only; kills 0 to 200.
    Row numbers in errors and in `picks` are the spreadsheet's own (the header is row 1).

CALLED BY
    views_team_results_sheet.py (GET team-sheet-sample/, GET team-sheet-template/, POST
    team-sheet-preview/, POST team-sheet-commit/), consumed by TeamSheetUploadDialog.tsx.
CONNECTS TO
    StageGroupCompetitor (the group's teams), Match (the group's maps), team_only.py (whether a map is
    already team-only), result_writes (the write), views.validate_placements (the placement rules),
    views._fold_flagged_kills_into_saved_match and maybe_autocomplete_event (what a grid save runs
    after it, so a sheet save behaves the same).
"""
import csv
import io
import re

from django.db import transaction

from . import result_writes, roster_roles, team_only
from .models import Match, StageGroupCompetitor, TournamentPlayerMatchStats, TournamentTeamMatchStats

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_BYTES = 2 * 1024 * 1024
KILLS_MAX = 200
PLACEMENT_MAX = 100
RESULTS_SHEET = "Results"
HOW_TO_FILL_SHEET = "How to fill"

HOW_TO_FILL = [
    "How to fill this sheet",
    "",
    "One row per team. Keep each team's name as it is on the site; capitals and extra spaces are ignored.",
    "For each map, write the team's finishing position (1 is the winner) and its kills.",
    "A team that did not play a map: leave both of that map's cells empty.",
    "Kills with no finishing position are refused.",
    "Two teams cannot share a finishing position on the same map, and every map needs a winner (position 1).",
    f"Numbers only. Kills from 0 to {KILLS_MAX}.",
    "Only the first sheet (Results) is read. Save as .xlsx or .csv, up to 2 MB.",
    "Upload it from the group's results page: Upload spreadsheet. You see a preview and nothing is saved until you confirm.",
]
SAMPLE_NOTE = ("This sample uses invented teams. Download the template from your group to get your own "
               "teams and maps.")

# The sample (owner 2026-12-23): invented teams, three maps, Example Team D did not play MATCH 3.
SAMPLE_TEAMS = ["Example Team A", "Example Team B", "Example Team C",
                "Example Team D", "Example Team E", "Example Team F"]
SAMPLE_RESULTS = [
    [(1, 11), (4, 6), (2, 9)],
    [(3, 7), (1, 12), (5, 3)],
    [(2, 9), (6, 2), (1, 10)],
    [(5, 4), (2, 8), (None, None)],
    [(4, 5), (3, 7), (3, 6)],
    [(6, 2), (5, 4), (4, 5)],
]

_COLUMN = re.compile(r"^\s*MATCH\s+(\d+)\s+(placement|kills)\s*$", re.IGNORECASE)


class SheetError(Exception):
    """A refusal the endpoints answer as 400 {message, code}."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# ── the format ──────────────────────────────────────────────────────────────────────────────────
def sheet_header(n_maps):
    return header_for(range(1, n_maps + 1))


def header_for(match_numbers):
    cols = ["Team"]
    for n in match_numbers:
        cols += [f"MATCH {n} placement", f"MATCH {n} kills"]
    return cols


def _workbook_bytes(header, rows, note=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = RESULTS_SHEET
    ws.append(header)
    for r in rows:
        ws.append(r)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDF3E4")
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
    ws.column_dimensions["A"].width = 26
    ws.freeze_panes = "B2"
    how = wb.create_sheet(HOW_TO_FILL_SHEET)
    for line in HOW_TO_FILL + ([note] if note else []):
        how.append([line])
    how["A1"].font = Font(bold=True, size=13)
    how.column_dimensions["A"].width = 110
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def group_teams(group):
    """The group's active teams, in seeding order: the rows of the template and the names a sheet
    is matched against."""
    rows = (StageGroupCompetitor.objects
            .filter(stage_group=group, tournament_team__isnull=False, status="active")
            .select_related("tournament_team__team")
            .order_by("pk"))
    return [r.tournament_team for r in rows]


def group_maps(group):
    return list(Match.objects.filter(group=group).order_by("match_number"))


def build_template(group):
    maps = group_maps(group)
    header = header_for([m.match_number for m in maps])
    return _workbook_bytes(header, [[tt.team.team_name] for tt in group_teams(group)])


def build_sample():
    rows = []
    for name, maps in zip(SAMPLE_TEAMS, SAMPLE_RESULTS):
        row = [name]
        for placement, kills in maps:
            row += [placement, kills]
        rows.append(row)
    return _workbook_bytes(sheet_header(len(SAMPLE_RESULTS[0])), rows, note=SAMPLE_NOTE)


# ── reading ─────────────────────────────────────────────────────────────────────────────────────
def _clean(value):
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _trim(table):
    out = []
    for row in table:
        cells = [_clean(c) for c in row]
        while cells and cells[-1] is None:
            cells.pop()
        if cells:
            out.append(cells)
    return out


def read_sheet(data):
    """xlsx or csv bytes -> list of rows (lists of cell values), first sheet only, empty rows and
    trailing empty cells dropped. Raises SheetError("sheet_unreadable") when it cannot be read."""
    if data[:4] == b"PK\x03\x04":
        try:
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            ws = wb.worksheets[0]
            table = [list(r) for r in ws.iter_rows(values_only=True)]
            wb.close()
        except Exception:
            raise SheetError("sheet_unreadable", "This file could not be read as a spreadsheet. "
                             "Save it again as .xlsx or .csv and upload it.")
        return _trim(table)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise SheetError("sheet_unreadable", "This file could not be read as a spreadsheet. "
                         "Save it again as .xlsx or .csv (UTF-8) and upload it.")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return _trim(list(csv.reader(io.StringIO(text), dialect)))


def _number(value, low, high):
    """An integer in [low, high], from an int, a whole float or digits; None when it is not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        n = value
    elif isinstance(value, float) and value.is_integer():
        n = int(value)
    elif isinstance(value, str) and re.fullmatch(r"\d+", value):
        n = int(value)
    else:
        return None
    return n if low <= n <= high else None


def parse_table(table):
    """Rows of the sheet -> {"map_numbers", "unknown_columns", "rows": [{row, name, maps, errors}]}.
    maps is {match_number: (placement or None, kills or None)}; (None, None) = did not play."""
    if not table:
        raise SheetError("sheet_empty", "The sheet is empty. Download the template and fill it in.")
    header = [str(c) if c is not None else "" for c in table[0]]
    columns, unknown = {}, []
    for idx, title in enumerate(header[1:], start=1):
        m = _COLUMN.match(title)
        if m:
            columns.setdefault(int(m.group(1)), {})[m.group(2).lower()] = idx
        elif title.strip():
            unknown.append(title.strip())
    if not columns:
        raise SheetError("sheet_no_map_columns", 'The first row needs map columns such as "MATCH 1 '
                         'placement" and "MATCH 1 kills". Download the template to start from.')

    rows = []
    for offset, cells in enumerate(table[1:], start=2):
        def cell(i):
            return cells[i] if i is not None and i < len(cells) else None

        name = str(cell(0)).strip() if cell(0) is not None else ""
        errors, maps = [], {}
        for n in sorted(columns):
            p_raw, k_raw = cell(columns[n].get("placement")), cell(columns[n].get("kills"))
            if p_raw is None and k_raw is None:
                maps[n] = (None, None)
                continue
            if p_raw is None:
                errors.append({"code": "sheet_kills_without_placement",
                               "message": f"Row {offset}, MATCH {n}: kills with no finishing position. "
                                          f"Add the position, or clear the kills if the team did not play."})
                maps[n] = (None, None)
                continue
            placement = _number(p_raw, 1, PLACEMENT_MAX)
            kills = 0 if k_raw is None else _number(k_raw, 0, KILLS_MAX)
            if placement is None or kills is None:
                errors.append({"code": "sheet_number_invalid",
                               "message": f"Row {offset}, MATCH {n}: write whole numbers only, a position "
                                          f"from 1 and kills from 0 to {KILLS_MAX}."})
                maps[n] = (None, None)
                continue
            maps[n] = (placement, kills)
        if not name:
            errors.append({"code": "sheet_team_name_missing",
                           "message": f"Row {offset}: the team name is empty."})
        rows.append({"row": offset, "name": name, "maps": maps, "errors": errors})
    return {"map_numbers": sorted(columns), "unknown_columns": unknown, "rows": rows}


def normalise_name(value):
    return " ".join(str(value or "").split()).casefold()


# ── deciding ────────────────────────────────────────────────────────────────────────────────────
def preview(group, event, table, picks=None):
    """What saving this table would do. Writes nothing. `picks` maps a sheet row number (str or int)
    to a tournament_team_id chosen by hand for a name that did not match, or matched two teams."""
    from .views import validate_placements

    picks = {str(k): v for k, v in (picks or {}).items()}
    parsed = parse_table(table)
    teams = group_teams(group)
    by_id = {tt.tournament_team_id: tt for tt in teams}
    by_name = {}
    for tt in teams:
        by_name.setdefault(normalise_name(tt.team.team_name), []).append(tt)
    maps_by_number = {m.match_number: m for m in group_maps(group)}

    out_teams, assigned = [], {}
    for r in parsed["rows"]:
        candidates = by_name.get(normalise_name(r["name"]), [])
        status, chosen = ("matched", candidates[0]) if len(candidates) == 1 else (
            "ambiguous" if candidates else "unmatched", None)
        pick = picks.get(str(r["row"]))
        errors = list(r["errors"])
        if pick not in (None, ""):
            try:
                chosen = by_id[int(pick)]
                status = "picked"
            except (KeyError, TypeError, ValueError):
                errors.append({"code": "sheet_pick_invalid",
                               "message": f"Row {r['row']}: the team picked is not in this group."})
        if chosen is not None:
            assigned.setdefault(chosen.tournament_team_id, []).append(r["row"])
        out_teams.append({
            "row": r["row"], "sheet_name": r["name"], "status": status,
            "tournament_team_id": chosen.tournament_team_id if chosen else None,
            "team_name": chosen.team.team_name if chosen else None,
            "candidates": [{"tournament_team_id": c.tournament_team_id, "team_name": c.team.team_name}
                           for c in candidates] if status == "ambiguous" else [],
            "maps": {str(n): {"placement": p, "kills": k} for n, (p, k) in r["maps"].items()},
            "errors": errors,
        })

    for t in out_teams:
        rows_for_team = assigned.get(t["tournament_team_id"], [])
        if len(rows_for_team) > 1:
            t["errors"].append({"code": "sheet_team_twice",
                                "message": f"{t['team_name']} is on rows {', '.join(map(str, rows_for_team))}. "
                                           f"Each team can only be on one row."})

    unknown = list(parsed["unknown_columns"])
    out_maps = []
    for n in parsed["map_numbers"]:
        match = maps_by_number.get(n)
        if match is None:
            unknown += [f"MATCH {n} placement", f"MATCH {n} kills"]
            continue
        cells = [t["maps"][str(n)] for t in out_teams]
        if all(c["placement"] is None and c["kills"] is None for c in cells):
            continue  # the column is there but empty: this map is left as it is
        placements = [c["placement"] for c in cells if c["placement"] is not None]
        errors, warnings = [], []
        message = validate_placements(placements, noun="team")
        if message:
            errors.append({"code": "sheet_map_invalid", "message": f"MATCH {n}: {message}"})
        if TournamentPlayerMatchStats.objects.filter(team_stats__match=match).exists():
            warnings.append({"code": "sheet_replaces_player_kills",
                             "message": f"MATCH {n} has player kills saved. Saving replaces them with the "
                                        f"team totals in this sheet."})
        becomes = not team_only.is_team_only(match, event)
        if becomes:
            warnings.append({"code": "sheet_sets_team_only",
                             "message": f"MATCH {n} will be set to team results only."})
        out_maps.append({"match_id": match.match_id, "match_number": n, "errors": errors,
                         "warnings": warnings, "becomes_team_only": becomes})

    in_sheet = {t["tournament_team_id"] for t in out_teams if t["tournament_team_id"]}
    missing = [tt.team.team_name for tt in teams if tt.tournament_team_id not in in_sheet]
    warnings = []
    if missing and out_maps:
        warnings.append({"code": "sheet_teams_missing",
                         "message": f"Not in the sheet, saved as did not play on the maps it fills: "
                                    f"{', '.join(missing)}."})

    resolved = all(t["tournament_team_id"] for t in out_teams)
    clean = not any(t["errors"] for t in out_teams) and not any(m["errors"] for m in out_maps)
    return {
        "ok": bool(out_maps) and resolved and clean,
        "teams": out_teams,
        "maps": out_maps,
        "unknown_columns": unknown,
        "warnings": warnings,
        "group_teams": [{"tournament_team_id": tt.tournament_team_id, "team_name": tt.team.team_name}
                        for tt in teams],
    }


def _first_refusal(pv):
    """The single code commit() answers when the preview is not clean, most fundamental first."""
    for t in pv["teams"]:
        if t["status"] in ("unmatched", "ambiguous") and not t["tournament_team_id"]:
            return SheetError("sheet_team_unmatched" if t["status"] == "unmatched" else "sheet_team_ambiguous",
                              f"Row {t['row']}: pick the team for \"{t['sheet_name']}\" before saving.")
    for t in pv["teams"]:
        if t["errors"]:
            return SheetError(t["errors"][0]["code"], t["errors"][0]["message"])
    for m in pv["maps"]:
        if m["errors"]:
            return SheetError(m["errors"][0]["code"], m["errors"][0]["message"])
    return SheetError("sheet_no_results", "The sheet has no results to save for this group's maps.")


# ── saving ──────────────────────────────────────────────────────────────────────────────────────
def commit(group, event, table, picks, actor):
    """Save every map the sheet fills, all or nothing. Raises SheetError when the preview of the same
    table is not clean. Returns {"saved_maps": [match_id, ...]}."""
    from .views import _fold_flagged_kills_into_saved_match, _get_lb_for_match, maybe_autocomplete_event

    pv = preview(group, event, table, picks)
    if not pv["ok"]:
        raise _first_refusal(pv)

    maps = {m.match_id: m for m in group_maps(group)}
    plan = []
    for m in pv["maps"]:
        match = maps[m["match_id"]]
        lb = _get_lb_for_match(match)
        if not lb:
            raise SheetError("no_leaderboard_linked_found",
                             f"MATCH {m['match_number']} has no leaderboard yet, so it cannot be scored.")
        try:
            ctx = result_writes.scoring_context(match)
        except ValueError as exc:
            raise SheetError("sheet_map_invalid", f"MATCH {m['match_number']}: {exc}")
        plan.append((match, lb, ctx, m["becomes_team_only"], m["match_number"]))

    group_ids = [t["tournament_team_id"] for t in pv["group_teams"]]
    by_team = {t["tournament_team_id"]: t for t in pv["teams"]}

    with transaction.atomic():
        for match, lb, ctx, becomes, n in plan:
            # Bonus and penalty are not in the sheet: carry each team's stored ones over the rewrite.
            kept = {r.tournament_team_id: (r.bonus_points or 0, r.penalty_points or 0)
                    for r in TournamentTeamMatchStats.objects.filter(match=match)}
            TournamentPlayerMatchStats.objects.filter(team_stats__match=match).delete()
            TournamentTeamMatchStats.objects.filter(match=match).delete()
            roles = roster_roles.frozen_roles_for_match(match)
            for tt_id in group_ids:
                cell = (by_team.get(tt_id) or {}).get("maps", {}).get(str(n)) or {}
                placement = cell.get("placement")
                bonus, penalty = kept.get(tt_id, (0, 0))
                result_writes.write_team_result_row(
                    match=match, tournament_team_id=tt_id, ctx=ctx, frozen_roles=roles,
                    row={"placement": placement, "played": placement is not None,
                         "players": [], "kills": cell.get("kills") or 0,
                         "bonus_points": bonus, "penalty_points": penalty})
            fields = ["result_inputted"]
            match.result_inputted = True
            if becomes:
                match.team_results_only = True
                fields.append("team_results_only")
            if not match.leaderboard_id:
                match.leaderboard = lb
                fields.append("leaderboard")
            match.save(update_fields=fields)

    # What a grid save runs after its transaction, so a sheet save behaves the same.
    for match, *_ in plan:
        try:
            _fold_flagged_kills_into_saved_match(event, match)
        except Exception:
            import logging
            logging.getLogger("afc_tournament_and_scrims").exception(
                "flagged-kill fold-in failed for match %s", match.match_id)
    try:
        maybe_autocomplete_event(event, actor)
    except Exception:
        pass
    return {"saved_maps": [match.match_id for match, *_ in plan]}

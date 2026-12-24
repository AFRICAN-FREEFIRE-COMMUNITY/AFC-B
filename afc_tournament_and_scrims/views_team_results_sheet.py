"""
afc_tournament_and_scrims/views_team_results_sheet.py - the team results spreadsheet endpoints (inbox #684).

WHY (owner 2026-12-23)
    Team-only results "typed in the grid AND a spreadsheet upload", and a downloadable sample ("let
    there be a sample of how the spreadsheet should look like that people can download"). Every rule
    lives in team_results_sheet.py; these views only authenticate, gate, read the upload and answer.

ENDPOINTS
    GET  events/team-sheet-sample/
         -> the filled example .xlsx (invented teams, no event data). AUTH: any signed-in user.
    GET  events/team-sheet-template/?group_id=<id>
         -> the group's own .xlsx: its teams and its maps, empty cells to fill.
    POST events/team-sheet-preview/   multipart {group_id, file, picks (optional, as on commit)}
         -> 200 team_results_sheet.preview(): {ok, teams[], maps[], unknown_columns[], warnings[],
            group_teams[]}. Saves NOTHING.
    POST events/team-sheet-commit/    multipart {group_id, file, picks: '{"<sheet row>": <tournament_team_id>}'}
         -> 200 {message, saved_maps[]}. The server re-reads the file, so what is saved is what the
            preview showed; refused with the preview's first problem otherwise.
    AUTH (template, preview, commit): Bearer session token; AFC event admins, or an org member with
         can_upload_results on the event's owning org (the gate of manual result entry). Checked
         BEFORE the file is read (R88).
    REFUSALS: 401 invalid_missing_authorization_token / invalid_expired_session_token; 403
         not_permission_manage_results; 400 group_required, endpoint_team_events, file_required,
         sheet_too_large, sheet_type_not_allowed, sheet_unreadable, sheet_empty, sheet_no_map_columns,
         sheet_picks_invalid, and the preview's own codes on commit (sheet_team_unmatched, ...).
    UPLOAD SAFETY (R69, R70, R87): the type comes from the BYTES (afc_auth.upload_safety.sniff_upload),
         xlsx or csv only, 2 MB cap, parsed in memory and never stored.

CALLED BY (frontend): TeamSheetUploadDialog.tsx, on the admin leaderboard edit page and the organizer
    leaderboard page, beside the screenshot bulk upload.
"""
import json
import re

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from afc_auth.upload_safety import sniff_upload
from afc_auth.views import validate_token

from . import team_results_sheet as sheet
from .models import StageGroups


def _user_or_refusal(request):
    auth = request.headers.get("Authorization")
    if not auth or not auth.startswith("Bearer "):
        return None, Response({"message": "Please sign in to continue.", "code": "invalid_missing_authorization_token"}, status=401)
    user = validate_token(auth.split(" ")[1])
    if not user:
        return None, Response({"message": "Invalid or expired session token.", "code": "invalid_expired_session_token"}, status=401)
    return user, None


def _gate(request, group_id):
    """(user, group, event, refusal). Ownership first, then the event kind, then nothing else."""
    from .views import _is_event_admin, org_can_event

    user, refusal = _user_or_refusal(request)
    if refusal:
        return None, None, None, refusal
    if not group_id:
        return None, None, None, Response({"message": "group_id is required.", "code": "group_required"}, status=400)
    group = get_object_or_404(StageGroups.objects.select_related("stage__event"), group_id=group_id)
    event = group.stage.event
    if not _is_event_admin(user) and not org_can_event(user, "can_upload_results", event):
        return None, None, None, Response({"message": "You do not have permission to manage results for this event.", "code": "not_permission_manage_results"}, status=403)
    if event.participant_type == "solo":
        return None, None, None, Response({"message": "This endpoint is for TEAM events only.", "code": "endpoint_team_events"}, status=400)
    return user, group, event, None


def _xlsx(data, filename):
    resp = HttpResponse(data, content_type=sheet.XLSX_MIME)
    safe = re.sub(r"[^A-Za-z0-9 ,._-]+", "", filename).strip() or "Team results.xlsx"
    resp["Content-Disposition"] = f'attachment; filename="{safe}"'
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


def _table_or_refusal(request):
    """Read the uploaded sheet into a table: size cap, type from the bytes, parse in memory."""
    upload = request.FILES.get("file")
    if not upload:
        return None, Response({"message": "Choose the filled spreadsheet to upload.", "code": "file_required"}, status=400)
    if upload.size > sheet.MAX_BYTES:
        return None, Response({"message": "The spreadsheet is larger than 2 MB. Remove anything but the results and try again.", "code": "sheet_too_large"}, status=400)
    kind, ext, _mime = sniff_upload(upload, {"office", "text"})
    if kind not in ("office", "text") or ext not in (".xlsx", ".zip", ".csv", ".txt"):
        return None, Response({"message": "Upload the sheet as .xlsx or .csv (an old .xls file has to be saved as .xlsx first).", "code": "sheet_type_not_allowed"}, status=400)
    upload.seek(0)
    try:
        return sheet.read_sheet(upload.read()), None
    except sheet.SheetError as exc:
        return None, Response({"message": exc.message, "code": exc.code}, status=400)


def _picks_or_refusal(request):
    """The hand picks for names that did not match: {"<sheet row>": tournament_team_id}. Optional on
    preview (the dialog re-previews after each pick, so the server decides when the sheet is ready)
    and on commit; absent means none."""
    raw = request.data.get("picks") or "{}"
    try:
        picks = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(picks, dict):
            raise ValueError
    except (ValueError, TypeError):
        return None, Response({"message": "picks must be an object of sheet row to team.", "code": "sheet_picks_invalid"}, status=400)
    return picks, None


@api_view(["GET"])
def team_sheet_sample(request):
    _user, refusal = _user_or_refusal(request)
    if refusal:
        return refusal
    return _xlsx(sheet.build_sample(), "Team results sample.xlsx")


@api_view(["GET"])
def team_sheet_template(request):
    _user, group, event, refusal = _gate(request, request.query_params.get("group_id"))
    if refusal:
        return refusal
    return _xlsx(sheet.build_template(group), f"{event.event_name}, {group.group_name}.xlsx")


@api_view(["POST"])
def team_sheet_preview(request):
    _user, group, event, refusal = _gate(request, request.data.get("group_id"))
    if refusal:
        return refusal
    picks, refusal = _picks_or_refusal(request)
    if refusal:
        return refusal
    table, refusal = _table_or_refusal(request)
    if refusal:
        return refusal
    try:
        return Response(sheet.preview(group, event, table, picks), status=200)
    except sheet.SheetError as exc:
        return Response({"message": exc.message, "code": exc.code}, status=400)


@api_view(["POST"])
def team_sheet_commit(request):
    user, group, event, refusal = _gate(request, request.data.get("group_id"))
    if refusal:
        return refusal
    picks, refusal = _picks_or_refusal(request)
    if refusal:
        return refusal
    table, refusal = _table_or_refusal(request)
    if refusal:
        return refusal
    try:
        done = sheet.commit(group, event, table, picks, user)
    except sheet.SheetError as exc:
        return Response({"message": exc.message, "code": exc.code}, status=400)
    count = len(done["saved_maps"])
    return Response({"message": f"{count} map{'s' if count != 1 else ''} saved.", **done}, status=200)

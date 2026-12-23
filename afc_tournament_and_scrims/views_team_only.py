"""
afc_tournament_and_scrims/views_team_only.py - the per-map "team results only" switch (inbox #684).

WHY (owner 2026-12-23)
    "There should be a way to attribute scores to teams, especially for events that we can't get
    metrics ... without having to add players." The owner picked a switch for the whole event
    (Event.team_results_only, written through edit_event like every other contract field) AND a
    switch per map ("2 and 3"). This module is the per-map half.

ENDPOINT
    POST events/set-match-team-only/
        body     {match_id, team_results_only: true | false | null}
                 true / false = this map's own choice, which beats the event switch either way;
                 null = follow the event again.
        200      {message, match_id, team_results_only, team_results_only_own, team_results_only_source}
                 (the same three keys every match payload carries, from team_only.match_fields)
        400      match_required, team_results_only_invalid, endpoint_team_events (solo events take
                 no team results), no_leaderboard_linked_found
        401      invalid_missing_authorization_token, invalid_expired_session_token
        403      not_permission_manage_results
        AUTH     Bearer session token; AFC event admins, or an org member holding can_upload_results
                 on the event's owning org. The same gate as manual result entry, because choosing
                 how a map is entered is part of entering it.

    Switching never rewrites a stored result (spec 5.2): the grid shows what is stored, and the
    map is rewritten only when it is saved again in its new mode.

CALLED BY (frontend)
    MapTeamOnlySwitch.tsx on the results grid: ManualMatchResultStep (admin leaderboard page and
    organizer leaderboard page), GroupResultsEditor and the admin leaderboard edit page.
CONNECTS TO
    Match.team_results_only (the column), team_only.py (the one rule every reader and door asks),
    views._get_lb_for_match (how a map finds its event, the same lookup the result doors use).
"""
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from afc_auth.views import validate_token

from . import team_only
from .models import Match


def _parse_switch(raw):
    """true / false / null, and the spellings a form or a query string sends. Anything else is
    refused rather than guessed, because a wrong guess silently changes how a map is scored."""
    if raw is None or raw == "" or (isinstance(raw, str) and raw.strip().lower() in ("null", "none")):
        return None, True
    if isinstance(raw, bool):
        return raw, True
    if isinstance(raw, str) and raw.strip().lower() in ("true", "1"):
        return True, True
    if isinstance(raw, str) and raw.strip().lower() in ("false", "0"):
        return False, True
    return None, False


@api_view(["POST"])
def set_match_team_only(request):
    # Lazy import, like views_team_submissions._can_review: views.py imports this app's modules.
    from .views import _get_lb_for_match, _is_event_admin, org_can_event

    auth = request.headers.get("Authorization")
    if not auth or not auth.startswith("Bearer "):
        return Response({"message": "Please sign in to continue.", "code": "invalid_missing_authorization_token"}, status=401)
    user = validate_token(auth.split(" ")[1])
    if not user:
        return Response({"message": "Invalid or expired session token.", "code": "invalid_expired_session_token"}, status=401)

    match_id = request.data.get("match_id")
    if not match_id:
        return Response({"message": "match_id is required.", "code": "match_required"}, status=400)
    match = get_object_or_404(Match, match_id=match_id)
    lb = _get_lb_for_match(match)
    if not lb:
        return Response({"message": "No leaderboard linked/found for this match.", "code": "no_leaderboard_linked_found"}, status=400)
    event = lb.event

    # Ownership before validation (R88): a stranger learns nothing about the body's rules.
    if not _is_event_admin(user) and not org_can_event(user, "can_upload_results", event):
        return Response({"message": "You do not have permission to manage results for this event.", "code": "not_permission_manage_results"}, status=403)

    if event.participant_type == "solo":
        return Response({"message": "This endpoint is for TEAM events only.", "code": "endpoint_team_events"}, status=400)

    value, ok = _parse_switch(request.data.get("team_results_only"))
    if not ok:
        return Response({"message": "team_results_only must be true, false or null.", "code": "team_results_only_invalid"}, status=400)

    match.team_results_only = value
    match.save(update_fields=["team_results_only"])
    return Response({
        "message": "Map updated.",
        "match_id": match.match_id,
        **team_only.match_fields(match, event),
    }, status=200)

"""
Teams submit their own per-map results, organizers approve them (owner 2026-08-04, item 6).

WHAT THIS IS: five endpoints. A player on a registered team proposes their team's row for one
map; the organizer sees a queue of proposals for the match, and approves (optionally after
correcting it) or rejects with a reason. Approval is the only thing here that touches the
standings, and it does so through result_writes.write_team_result_row, the same function
views.enter_team_match_result_manual uses, so an approved submission produces exactly the rows
the organizer would have produced by typing it themselves.

WHY IT IS BUILT THIS WAY: see the TeamMapResultSubmission docstring in models.py for the state
machine, why a team submits only its OWN row, and what stays auditable.

WHO CALLS WHAT
    GET    events/team-map-results/open/?event=<slug>    team member       -> maps open to claim now
    POST   events/team-map-results/submit/               team member       -> submit or replace
    GET    events/team-map-results/mine/?match_id=       team member       -> my team's rows
    GET    events/team-map-results/queue/?match_id=      organizer / admin -> the review queue
    POST   events/team-map-results/<id>/approve/         organizer / admin -> write the result
    POST   events/team-map-results/<id>/reject/          organizer / admin -> refuse, with why

FRONTEND SURFACES THAT CONSUME THEM
    * the team's own event page, "Submit our result" for a map, and the list of what it has
      already submitted with each row's status and any rejection note;
    * the organizer's event results page, a "Team submissions" queue beside the existing manual
      entry and OCR review, so a map can be assembled from what the teams sent.

CONVENTION NOTE: function-based @api_view views with the inline Authorization header +
validate_token preamble, the house idiom in views.py and afc_sso/admin_api.py. Admin gating uses
role__role_name__in through the existing _is_event_admin / org_can_event helpers, never the buggy
role_name__in (UserRoles has no such column, it lives on Roles).
"""
import datetime

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status as http
from rest_framework.decorators import api_view
from rest_framework.response import Response

from afc_auth.views import validate_token

from . import result_writes, roster_roles
from .models import (
    Match,
    TeamMapResultSubmission,
    TournamentTeam,
    TournamentTeamMatchStats,
    TournamentTeamMember,
)


# ──────────────────────────────────────────────────────────────────────────────
# Shared preamble
# ──────────────────────────────────────────────────────────────────────────────
def _require_user(request):
    """(user, None) or (None, Response). Same status codes as the rest of the AFC API:
    400 for a missing or malformed header, 401 for a token that does not resolve."""
    auth = request.headers.get("Authorization")
    if not auth or not auth.startswith("Bearer "):
        return None, Response({"message": "Invalid or missing Authorization token."},
                              status=http.HTTP_400_BAD_REQUEST)
    user = validate_token(auth.split(" ")[1])
    if not user:
        return None, Response({"message": "Invalid or expired session token."},
                              status=http.HTTP_401_UNAUTHORIZED)
    return user, None


def _match_and_event(match_id):
    """The match plus the event that owns it, resolved through the match's leaderboard the
    same way the manual entry endpoint does. Returns (match, event, error_response)."""
    from .views import _get_lb_for_match

    match = get_object_or_404(Match, match_id=match_id)
    lb = _get_lb_for_match(match)
    if not lb:
        return match, None, Response(
            {"message": "No leaderboard linked/found for this match."},
            status=http.HTTP_400_BAD_REQUEST)
    return match, lb.event, None


def _can_review(user, event):
    """AFC event admins always; otherwise an org member holding can_upload_results on the
    event's owning org. Exactly the gate enter_team_match_result_manual applies, because
    approving a submission and typing the result by hand are the same act."""
    from .views import _is_event_admin, org_can_event

    return _is_event_admin(user) or org_can_event(user, "can_upload_results", event)


def _team_for_submitter(user, match, event):
    """The TournamentTeam this user may submit for on this match, or (None, reason).

    Two conditions, and both matter. The user has to be an ACTIVE member of the team's event
    roster, which is what stops a player submitting for a team they merely follow. The team has
    to be in THIS match, which is what stops a team in group A filing results for group B.
    """
    member_team_ids = list(
        TournamentTeamMember.objects
        .filter(user=user, tournament_team__event=event, status__in=["active", "approved"])
        .values_list("tournament_team_id", flat=True)
    )
    if not member_team_ids:
        return None, "You are not on a team registered for this event."

    # The teams actually playing this match, read from the group the match belongs to. A match
    # with no group (a bare fixture) falls back to the event's teams, which is the same
    # latitude the manual entry endpoint allows.
    playing_ids = _teams_in_match(match, event)
    for team_id in member_team_ids:
        if team_id in playing_ids:
            return TournamentTeam.objects.filter(pk=team_id).first(), None

    return None, "Your team is not playing in this match."


def _teams_in_match(match, event):
    """Set of tournament_team_ids eligible to appear in this match."""
    group = getattr(match, "stage_group", None) or getattr(match, "group", None)
    if group is not None:
        from .models import StageGroupCompetitor

        ids = set(
            StageGroupCompetitor.objects
            .filter(stage_group=group)
            .values_list("tournament_team_id", flat=True)
        )
        ids.discard(None)
        if ids:
            return ids
    return set(
        TournamentTeam.objects.filter(event=event).values_list("tournament_team_id", flat=True))


# ──────────────────────────────────────────────────────────────────────────────
# Claims open once the map's group has started (owner 2026-10-23, inbox #379; 2026-10-24, #389)
# ──────────────────────────────────────────────────────────────────────────────
# Owner, with a phone screenshot of the form offering "GROUP STAGE / Group A / 1": "it should only
# open for matches, stages or groups that are actively playing." Before this, a team could file a
# claim for any map of the event, days before it was played or weeks after, and the event page
# listed every map, including groups the team was not in.
#
#
# Then, the next day (#389), on "only accepted while their group is playing": "and also after it
# has happened, just not before it has happened." So there is no closing time any more: a team that
# finds its result missing a week later can still send it, and the organizer still decides.
#
# And the same day (#393): "admins or organizers can set when it closes". The event's
# team_result_claims_close_hours, set beside "Let teams submit their own map results" on both edit
# pages, closes them that many hours after each group's start; empty keeps them open for good.
#
# THE RULE, decided once here and read by both the submit refusal and the open-maps list, so the
# page can never offer a map the server would then refuse:
#   opens   at the GROUP's start: playing_date + playing_time, read in the EVENT's own time zone
#           (_event_zone, the same reading registration windows and status updates use);
#   closes  team_result_claims_close_hours after that start, or never when it is empty.
# Timing is per GROUP, not per map: a group's maps are played back to back from one start time
# and the schedule holds no per-map start. A map whose group has no start time has not started as
# far as anyone can tell, so it is refused the same way as one that starts later.

# Refusal codes, translated on the website by serverMessages.json (lib/i18n/serverMessage.ts).
CLAIM_NOT_OPEN_YET = "claims_not_open_yet"
CLAIM_CLOSED = "claims_closed"


def claim_opens_at(group, event):
    """When team claims open for this group's maps (its start), as an aware datetime."""
    from .views import _event_zone

    return timezone.make_aware(
        datetime.datetime.combine(group.playing_date, group.playing_time), _event_zone(event))


def claim_closes_at(group, event):
    """When claims for this group close (an aware datetime), or None when the event keeps them open."""
    hours = getattr(event, "team_result_claims_close_hours", None)
    return claim_opens_at(group, event) + datetime.timedelta(hours=hours) if hours else None


def claim_state(match, event, now=None):
    """None when claims are open for this match, else the refusal code."""
    group = getattr(match, "group", None)
    if group is None or not group.playing_date or group.playing_time is None:
        return CLAIM_NOT_OPEN_YET
    now = now or timezone.now()
    if now < claim_opens_at(group, event):
        return CLAIM_NOT_OPEN_YET
    closes = claim_closes_at(group, event)
    if closes is not None and now > closes:
        return CLAIM_CLOSED
    return None


CLAIM_REFUSALS = {
    CLAIM_NOT_OPEN_YET: "Results for this map open when its group starts playing.",
    CLAIM_CLOSED: "Results for this map are closed: the organizer's time for sending them has passed.",
}


# How many players may be marked as having played ONE map, by event format. AFC runs duo events
# as well as squad ones, and a hardcoded four made every duo event impossible to submit for.
# Anything unrecognised falls back to the squad size: that is what almost every event is, and a
# wrong-but-generous cap is refused by the organizer, while a wrong-but-strict one blocks a whole
# event with no way around it. Mirrored on the team's form so it can say so before sending.
PLAYERS_PER_MAP = {"solo": 1, "duo": 2, "squad": 4}
SQUAD_PLAYERS_PER_MAP = 4


def players_per_map(participant_type):
    return PLAYERS_PER_MAP.get((participant_type or "").strip().lower(), SQUAD_PLAYERS_PER_MAP)


def _clean_payload(raw, tournament_team=None, event=None):
    """Validate a team's proposed row. Returns (payload, error_message).

    Deliberately narrow: placement, played, bonus/penalty and a player list. A team cannot send
    a tournament_team_id (it is taken from their membership, never from the body) and cannot
    send point columns (those are computed from the scoring settings at approval time). Anything
    else in the body is ignored rather than rejected, so a future field on the form does not
    break older clients.
    """
    if not isinstance(raw, dict):
        return None, "results must be an object describing your team's row."

    played = bool(raw.get("played", True))

    try:
        placement = int(raw.get("placement") or 0)
    except (TypeError, ValueError):
        return None, "placement must be a whole number."
    if played and placement <= 0:
        return None, "placement is required when your team played this map."

    players_in = raw.get("players")
    if not isinstance(players_in, list) or not players_in:
        return None, "players must be a non-empty list."

    players = []
    for entry in players_in:
        if not isinstance(entry, dict) or not entry.get("user_id"):
            continue
        try:
            players.append({
                "user_id": int(entry["user_id"]),
                "played": bool(entry.get("played", True)),
                "kills": max(0, int(entry.get("kills") or 0)),
                "damage": max(0, int(entry.get("damage") or 0)),
                "assists": max(0, int(entry.get("assists") or 0)),
            })
        except (TypeError, ValueError):
            return None, "kills, damage and assists must be whole numbers."

    if not players:
        return None, "players must include at least one player with a user_id."

    # ── the players must be ON the submitting team's roster for THIS event ──
    # Without this, the endpoint validated only that the SUBMITTER was on the team and then
    # trusted the entire player list, so a captain could put any user_id in the payload and,
    # once approved, those kills landed in that stranger's ranking. The human approval could
    # not catch it either: the organizer's queue showed the placement and the TOTAL kills, and
    # never named a player. A review step that cannot show the reviewer the thing being
    # reviewed is not a safeguard.
    #
    # The roster is the FROZEN per-event one (TournamentTeamMember), not the club roster, for
    # the same reason the role stamp reads it: it is what this team actually fielded here.
    # A nonexistent id is refused by the same check, which also removes the FK IntegrityError
    # that used to surface as a 500 for the ORGANIZER at approve time, on a payload somebody
    # else had sent.
    if tournament_team is not None:
        rostered = set(
            TournamentTeamMember.objects.filter(tournament_team=tournament_team)
            .values_list("user_id", flat=True)
        )
        strangers = [p["user_id"] for p in players if p["user_id"] not in rostered]
        if strangers:
            return None, (
                "Every player must be on your roster for this event. "
                f"Not on it: {', '.join(str(s) for s in strangers)}."
            )

    # How many can play a map depends on the EVENT, not on a constant: AFC runs duo events as
    # well as squad ones. Hardcoding four made every duo event impossible to submit for, since
    # the form and this check disagreed with the format the organizer had actually chosen.
    # Unknown or missing participant_type falls back to the squad size, which is what the
    # overwhelming majority of events are.
    max_played = players_per_map(getattr(event, "participant_type", None))
    if len([p for p in players if p["played"]]) > max_played:
        return None, (
            f"At most {max_played} players can be marked as having played a map "
            f"in this event."
        )

    return {
        "placement": placement if played else 0,
        "played": played,
        # Bonus and penalty are an ORGANIZER's judgement (a ruling, a sanction), never a
        # team's to propose, so they are pinned to zero here and can only be set by the
        # organizer when they approve.
        "bonus_points": 0,
        "penalty_points": 0,
        "players": players,
    }, None


def _player_names_for(submission):
    """``{user_id: username}`` for every player named in this submission's payloads.

    Both payloads are read, not just the submitted one, so a row the organizer corrected still
    shows a name for anyone they added. Missing ids simply do not appear, and the frontend falls
    back to the id: a deleted account should not blank the whole row.
    """
    from afc_auth.models import User

    ids = set()
    for payload in (submission.submitted_payload, submission.approved_payload):
        for entry in (payload or {}).get("players", []) or []:
            if isinstance(entry, dict) and entry.get("user_id"):
                ids.add(entry["user_id"])
    if not ids:
        return {}
    return {
        str(uid): name
        for uid, name in User.objects.filter(user_id__in=ids).values_list("user_id", "username")
    }


def _serialize(submission, *, include_payload=True):
    team = submission.tournament_team
    out = {
        "submission_id": submission.submission_id,
        "match_id": submission.match_id,
        "tournament_team_id": submission.tournament_team_id,
        "team_name": getattr(getattr(team, "team", None), "team_name", "") or "",
        "status": submission.status,
        "submitted_by": submission.submitted_by_id,
        "submitted_by_username": getattr(submission.submitted_by, "username", ""),
        # ISO 8601 UTC. The frontend renders it through LocalTime so every viewer reads it in
        # their own timezone; nothing here is pre-formatted.
        "submitted_at": submission.submitted_at.isoformat() if submission.submitted_at else None,
        "reviewed_by_username": getattr(submission.reviewed_by, "username", "") or "",
        # Who the payload's user_ids actually ARE. The queue has to name them: an organizer
        # approving "12 kills" cannot tell whose ranking those kills land in from a total, and
        # approval is the only safeguard between a submission and the standings. Resolved here
        # rather than in the frontend so the queue cannot render a bare id when a lookup fails.
        "player_names": _player_names_for(submission),
        "reviewed_at": submission.reviewed_at.isoformat() if submission.reviewed_at else None,
        "review_note": submission.review_note or "",
    }
    if include_payload:
        out["submitted_payload"] = submission.submitted_payload
        out["approved_payload"] = submission.approved_payload
    return out


# ──────────────────────────────────────────────────────────────────────────────
# 1) submit_team_map_result  (POST events/team-map-results/submit/)
# ──────────────────────────────────────────────────────────────────────────────
@api_view(["POST"])
def submit_team_map_result(request):
    """A team member proposes their own team's row for one map.

    REQUEST: {"match_id": 12, "results": {placement, played, players:[{user_id, kills, damage,
    assists, played}]}}.
    RESPONSE 201: {"message", "submission": {...}}.
    AUTH: Bearer SessionToken, and the caller must be an active member of a team playing this
    match. 403 when they are not on a team, or their team is not in this match.

    REFUSALS, and why each exists:
      * the event has not switched submissions on            -> 403, most organizers do not want this
      * the match already has an APPROVED result for the team -> 409, a team cannot overwrite a
        ruling by resubmitting; the organizer can still approve a later submission themselves
      * a second pending submission                           -> the first is REPLACED, not queued,
        so the organizer always sees one current answer per team

    CONSUMED BY: the team's own event page, "Submit our result" for a map.
    """
    user, err = _require_user(request)
    if err:
        return err

    match_id = request.data.get("match_id")
    if not match_id:
        return Response({"message": "match_id is required."}, status=http.HTTP_400_BAD_REQUEST)

    match, event, err = _match_and_event(match_id)
    if err:
        return err

    if event.participant_type == "solo":
        return Response({"message": "This endpoint is for TEAM events only."},
                        status=http.HTTP_400_BAD_REQUEST)

    if not event.allow_team_result_submissions:
        return Response(
            {"message": "This event is not accepting result submissions from teams."},
            status=http.HTTP_403_FORBIDDEN)

    # TEAM-ONLY MAP (inbox #684): a submission carries player rows; a map switched to team results
    # only refuses it (team_only.refusal). Open-roster events are not affected.
    from . import team_only
    _team_only_body = team_only.refusal(match, event)
    if _team_only_body:
        return Response(_team_only_body, status=http.HTTP_400_BAD_REQUEST)

    team, reason = _team_for_submitter(user, match, event)
    if not team:
        return Response({"message": reason}, status=http.HTTP_403_FORBIDDEN)

    # Only while the map's group is playing (inbox #379). After the team check, so a stranger
    # learns nothing about the schedule from the refusal they get.
    shut = claim_state(match, event)
    if shut:
        return Response({"message": CLAIM_REFUSALS[shut], "code": shut},
                        status=http.HTTP_403_FORBIDDEN)

    payload, err_msg = _clean_payload(
        request.data.get("results"), tournament_team=team, event=event)
    if err_msg:
        return Response({"message": err_msg}, status=http.HTTP_400_BAD_REQUEST)

    # An approved result is a decision the organizer already made. Letting a team resubmit over
    # it would mean the last team to press the button decides what happened.
    if TeamMapResultSubmission.objects.filter(
            match=match, tournament_team=team, status="approved").exists():
        return Response(
            {"message": "Your result for this map has already been approved. "
                        "Ask the organizer if it needs to change."},
            status=http.HTTP_409_CONFLICT)

    with transaction.atomic():
        # Replace rather than queue: one pending answer per team per map (enforced by the
        # partial unique constraint on the model, and done here so the team sees a clean
        # replacement instead of a constraint error).
        TeamMapResultSubmission.objects.filter(
            match=match, tournament_team=team, status="pending").delete()

        submission = TeamMapResultSubmission.objects.create(
            match=match,
            tournament_team=team,
            submitted_by=user,
            submitted_payload=payload,
            status="pending",
        )

    return Response(
        {"message": "Result submitted. The organizer will review it.",
         "submission": _serialize(submission)},
        status=http.HTTP_201_CREATED)


# ──────────────────────────────────────────────────────────────────────────────
# 2) my_team_map_results  (GET events/team-map-results/mine/?match_id=)
# ──────────────────────────────────────────────────────────────────────────────
@api_view(["GET"])
def my_team_map_results(request):
    """Every submission the caller's own team has made for one match.

    PURPOSE: so a team can see what it sent, whether it was approved, and, when it was not, the
    reason. Scoped to the caller's own team: a team cannot read another team's proposals.

    CONSUMED BY: the team's own event page, under the submit form.
    """
    user, err = _require_user(request)
    if err:
        return err

    match_id = request.GET.get("match_id")
    if not match_id:
        return Response({"message": "match_id is required."}, status=http.HTTP_400_BAD_REQUEST)

    match, event, err = _match_and_event(match_id)
    if err:
        return err

    team, reason = _team_for_submitter(user, match, event)
    if not team:
        return Response({"message": reason}, status=http.HTTP_403_FORBIDDEN)

    rows = (TeamMapResultSubmission.objects
            .filter(match=match, tournament_team=team)
            .select_related("submitted_by", "reviewed_by", "tournament_team__team"))
    return Response({"submissions": [_serialize(r) for r in rows]}, status=http.HTTP_200_OK)


# ──────────────────────────────────────────────────────────────────────────────
# 2b) open_team_map_results  (GET events/team-map-results/open/?event=<slug>)
# ──────────────────────────────────────────────────────────────────────────────
@api_view(["GET"])
def open_team_map_results(request):
    """The maps the caller's team may send a result for RIGHT NOW (inbox #379).

    PURPOSE: the event page's "which map are you sending?" picker. It used to list every map of
    the event; it lists only the maps of groups the caller's team is in that have started
    (claim_state above): open from the group's start, and still open after it (#389).

    REQUEST: ?event=<event slug>.
    RESPONSE 200: {"maps": [{match_id, match_number, match_map, stage_name, group_name,
    opens_at, closes_at}]}, the group that started last first (the map a team just played is on top);
    closes_at is null when the event keeps claims open (#393).
    Empty when the event does not take team results, the caller is on no team here, or none of
    their groups has started yet: the page then shows no form.
    404 {code: event_not_found} for an unknown slug.
    AUTH: Bearer SessionToken. Only the caller's own team's groups are ever listed.

    CONSUMED BY: app/(user)/tournaments/[slug]/_components/EventDetailsWrapper.tsx through
    lib/teamMapResults.ts teamMapResultsApi.openMaps.
    """
    from .models import Event

    user, err = _require_user(request)
    if err:
        return err

    slug = (request.GET.get("event") or "").strip()
    event = Event.objects.filter(slug=slug).first() if slug else None
    if event is None:
        return Response({"message": "Event not found.", "code": "event_not_found"},
                        status=http.HTTP_404_NOT_FOUND)
    if not event.allow_team_result_submissions or event.participant_type == "solo":
        return Response({"maps": []}, status=http.HTTP_200_OK)

    member_team_ids = set(
        TournamentTeamMember.objects
        .filter(user=user, tournament_team__event=event, status__in=["active", "approved"])
        .values_list("tournament_team_id", flat=True))
    if not member_team_ids:
        return Response({"maps": []}, status=http.HTTP_200_OK)

    now = timezone.now()
    out, playing = [], {}
    # Latest group first, its maps in play order: the map a team just played is at the top.
    matches = (Match.objects.filter(group__stage__event=event)
               .select_related("group__stage")
               .order_by("-group__playing_date", "-group__playing_time", "-group_id", "match_number"))
    for match in matches:
        group = match.group
        if group.group_id not in playing:
            # One start check and one roster read per group, not per map.
            open_now = claim_state(match, event, now) is None
            playing[group.group_id] = open_now and bool(member_team_ids & _teams_in_match(match, event))
        if not playing[group.group_id]:
            continue
        out.append({
            "match_id": match.match_id,
            "match_number": match.match_number,
            "match_map": match.match_map or None,
            "stage_name": group.stage.stage_name,
            "group_name": group.group_name,
            "opens_at": claim_opens_at(group, event).isoformat(),
            "closes_at": (lambda c: c.isoformat() if c else None)(claim_closes_at(group, event)),
        })
    return Response({"maps": out}, status=http.HTTP_200_OK)


# ──────────────────────────────────────────────────────────────────────────────
# 3) team_map_result_queue  (GET events/team-map-results/queue/?match_id=)
# ──────────────────────────────────────────────────────────────────────────────
@api_view(["GET"])
def team_map_result_queue(request):
    """The organizer's review queue for one match: every team's submission, newest first.

    Each row carries a `conflicts` list, which is the one thing an organizer cannot see by
    reading the submissions one at a time: another team claiming the same placement on this
    map. Two teams cannot both have come first, so a placement claimed twice means at least one
    of them is wrong and the organizer should look before approving either.

    Conflicts are reported, never blocked at submission time. Blocking would let one team's
    early mistake stop a second team from filing anything at all.

    ?status=pending narrows it; the default returns everything so the organizer can see what
    they already approved or rejected.

    CONSUMED BY: the organizer's event results page, "Team submissions".
    """
    user, err = _require_user(request)
    if err:
        return err

    match_id = request.GET.get("match_id")
    if not match_id:
        return Response({"message": "match_id is required."}, status=http.HTTP_400_BAD_REQUEST)

    match, event, err = _match_and_event(match_id)
    if err:
        return err

    if not _can_review(user, event):
        return Response({"message": "You do not have permission."}, status=http.HTTP_403_FORBIDDEN)

    rows = list(TeamMapResultSubmission.objects
                .filter(match=match)
                .select_related("submitted_by", "reviewed_by", "tournament_team__team"))

    wanted = (request.GET.get("status") or "").strip()
    if wanted:
        rows = [r for r in rows if r.status == wanted]

    # Placement -> the live claims on it. Only pending and approved rows can conflict; a
    # rejected or superseded row is not claiming anything any more.
    claims = {}
    for row in rows:
        if row.status not in ("pending", "approved"):
            continue
        placement = (row.approved_payload or row.submitted_payload or {}).get("placement")
        if placement:
            claims.setdefault(int(placement), []).append(row)

    out = []
    for row in rows:
        data = _serialize(row)
        placement = (row.approved_payload or row.submitted_payload or {}).get("placement")
        conflicts = []
        if placement and row.status in ("pending", "approved"):
            for other in claims.get(int(placement), []):
                if other.submission_id == row.submission_id:
                    continue
                conflicts.append({
                    "submission_id": other.submission_id,
                    "tournament_team_id": other.tournament_team_id,
                    "team_name": getattr(getattr(other.tournament_team, "team", None),
                                         "team_name", "") or "",
                    "status": other.status,
                    "placement": int(placement),
                })
        data["conflicts"] = conflicts
        out.append(data)

    return Response({"submissions": out, "match_id": match.match_id}, status=http.HTTP_200_OK)


# ──────────────────────────────────────────────────────────────────────────────
# 4) approve_team_map_submission  (POST events/team-map-results/<id>/approve/)
# ──────────────────────────────────────────────────────────────────────────────
@api_view(["POST"])
def approve_team_map_submission(request, submission_id):
    """Approve one team's submission, writing it into the standings.

    REQUEST: optional {"results": {...}} to correct the row before approving, and optional
    bonus_points / penalty_points, which only an organizer may set. Send nothing and the team's
    own numbers are approved as sent.

    WHY THE ORGANIZER CAN EDIT: real submissions arrive with a transposed digit or a missing
    player. Forcing reject-and-resubmit would cost the organizer a round trip for a typo, which
    is the very cost this feature exists to remove. What was submitted and what was approved are
    both kept, so the correction is visible afterwards rather than silent.

    RESPONSE 200: {"message", "submission", "team_stats_id"}.
    AUTH: event admin, or an org member with can_upload_results, the same gate as manual entry.

    A team that already had an approved submission for this map has it marked `superseded`, and
    the stats row is replaced rather than duplicated (result_writes clears the team's row first),
    so approving a correction is safe and leaves the earlier decision in the audit trail.

    CONSUMED BY: the organizer's "Team submissions" queue.
    """
    user, err = _require_user(request)
    if err:
        return err

    submission = get_object_or_404(
        TeamMapResultSubmission.objects.select_related(
            "match", "tournament_team", "tournament_team__team"),
        pk=submission_id)

    match, event, err = _match_and_event(submission.match_id)
    if err:
        return err

    if not _can_review(user, event):
        return Response({"message": "You do not have permission."}, status=http.HTTP_403_FORBIDDEN)

    # TEAM-ONLY MAP (inbox #684): a submission carries player rows; a map switched to team results
    # only refuses it (team_only.refusal). Open-roster events are not affected.
    from . import team_only
    _team_only_body = team_only.refusal(match, event)
    if _team_only_body:
        return Response(_team_only_body, status=http.HTTP_400_BAD_REQUEST)

    if submission.status not in ("pending", "rejected"):
        return Response(
            {"message": f"This submission is already {submission.status}."},
            status=http.HTTP_409_CONFLICT)

    # The organizer's corrections, when they sent any, otherwise the team's own row.
    payload = dict(submission.submitted_payload or {})
    if request.data.get("results") is not None:
        corrected, err_msg = _clean_payload(
            request.data.get("results"), tournament_team=submission.tournament_team,
            event=event)
        if err_msg:
            return Response({"message": err_msg}, status=http.HTTP_400_BAD_REQUEST)
        payload = corrected

    # Bonus and penalty are the organizer's alone, so they are read from THIS request and never
    # from what the team sent (_clean_payload pins the team's values to zero).
    for field in ("bonus_points", "penalty_points"):
        if request.data.get(field) is not None:
            try:
                payload[field] = int(request.data.get(field))
            except (TypeError, ValueError):
                return Response({"message": f"{field} must be a whole number."},
                                status=http.HTTP_400_BAD_REQUEST)

    try:
        ctx = result_writes.scoring_context(match)
    except ValueError as exc:
        return Response({"message": str(exc)}, status=http.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        # An earlier approval for the same team and map is history now, not a live result.
        (TeamMapResultSubmission.objects
         .filter(match=match, tournament_team=submission.tournament_team, status="approved")
         .exclude(pk=submission.pk)
         .update(status="superseded"))

        team_stats = result_writes.write_team_result_row(
            match=match,
            tournament_team_id=submission.tournament_team_id,
            row=payload,
            ctx=ctx,
            frozen_roles=roster_roles.frozen_roles_for_match(match),
        )

        submission.status = "approved"
        submission.approved_payload = payload
        submission.reviewed_by = user
        submission.reviewed_at = timezone.now()
        submission.review_note = (request.data.get("note") or "").strip()
        submission.save(update_fields=[
            "status", "approved_payload", "reviewed_by", "reviewed_at", "review_note"])

        # The match counts as having a result once any team's row is in. Mirrors what the manual
        # entry endpoint sets, so downstream readers (standings, autocomplete) behave the same.
        if not match.result_inputted:
            match.result_inputted = True
            match.save(update_fields=["result_inputted"])

    return Response(
        {"message": "Submission approved and the result recorded.",
         "submission": _serialize(submission),
         "team_stats_id": team_stats.team_stats_id},
        status=http.HTTP_200_OK)


# ──────────────────────────────────────────────────────────────────────────────
# 5) reject_team_map_submission  (POST events/team-map-results/<id>/reject/)
# ──────────────────────────────────────────────────────────────────────────────
@api_view(["POST"])
def reject_team_map_submission(request, submission_id):
    """Refuse a submission, with a reason the team will read.

    REQUEST: {"note": "why"} and the note is REQUIRED. A team told only "rejected" resubmits the
    same numbers, and the organizer pays for the round trip twice.

    RESPONSE 200: {"message", "submission"}. Writes nothing to the standings.
    AUTH: event admin, or an org member with can_upload_results.

    CONSUMED BY: the organizer's "Team submissions" queue.
    """
    user, err = _require_user(request)
    if err:
        return err

    submission = get_object_or_404(
        TeamMapResultSubmission.objects.select_related("match", "tournament_team"),
        pk=submission_id)

    match, event, err = _match_and_event(submission.match_id)
    if err:
        return err

    if not _can_review(user, event):
        return Response({"message": "You do not have permission."}, status=http.HTTP_403_FORBIDDEN)

    if submission.status != "pending":
        return Response({"message": f"This submission is already {submission.status}."},
                        status=http.HTTP_409_CONFLICT)

    note = (request.data.get("note") or "").strip()
    if not note:
        return Response(
            {"message": "Tell the team why it was rejected, so they can correct it."},
            status=http.HTTP_400_BAD_REQUEST)

    submission.status = "rejected"
    submission.reviewed_by = user
    submission.reviewed_at = timezone.now()
    submission.review_note = note
    submission.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])

    return Response({"message": "Submission rejected.", "submission": _serialize(submission)},
                    status=http.HTTP_200_OK)

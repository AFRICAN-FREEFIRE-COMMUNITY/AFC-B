"""
afc_tournament_and_scrims/team_only.py - THE one rule for "is this map scored from team results only?"

WHY THIS FILE EXISTS (inbox #684, owner 2026-12-23)
    "There should be a way to attribute scores to teams, especially for events that we can't get
    metrics, let's just be able to upload only the results of teams, without having to add players."
    The owner picked a switch for the whole event AND a switch per map ("2 and 3"). Three columns now
    bear on one question, so the question is answered here and nowhere else:

        Match.team_results_only   None = follow the event; True / False = this map's own choice
        Event.team_results_only   the event-wide switch (event_contract.py, read PUBLIC, write ORGANIZER)
        Event.open_roster         an open-roster event has always taken team results (owner 2026-09-11)

THE RULE
    A map's own choice wins in both directions. An unset map follows the event switch, then
    open_roster. team_only_source() names which of those decided, because two consumers need
    different halves of the answer:

        is_team_only()          the grid takes one kills number per team and no players.
                                True for "map", "event" and "open_roster".
        refuses_player_doors()  Capture uploads, the screenshot reader (OCR) and captains' own
                                submissions are refused on this map (owner-approved design call 3).
                                True ONLY for "map" and "event": an open-roster event keeps every
                                door it has today, so this feature changes nothing about it.

WHO ASKS (keep this list current)
    views.get_event_details / get_event_details_not_logged_in / get_all_leaderboard_details_for_event
        put match_fields() into every match payload, so the screens never work the rule out.
    The result doors call assert_player_doors_open() and answer TeamOnlyMap's code (plan Task 4).
    frontend: ManualMatchResultStep, GroupResultsEditor and the admin edit page read the match
        payload's `team_results_only` to choose the grid mode (lib/resultEntry.ts).

Takes the event as an argument rather than reaching match.group.stage.event, because every caller
already holds it and a serializer walking thirty maps would otherwise issue thirty queries.
"""

MAP = "map"
EVENT = "event"
OPEN_ROSTER = "open_roster"


def team_only_source(match, event):
    """Which switch makes this map team-only: "map", "event", "open_roster", or None (players)."""
    own = match.team_results_only
    if own is not None:
        return MAP if own else None
    if event.team_results_only:
        return EVENT
    if event.open_roster:
        return OPEN_ROSTER
    return None


def is_team_only(match, event):
    """True when the grid takes one kills number per team and no player rows on this map."""
    return team_only_source(match, event) is not None


def refuses_player_doors(match, event):
    """True when Capture, OCR and captain submissions must refuse this map (the new switches only)."""
    return team_only_source(match, event) in (MAP, EVENT)


def match_fields(match, event):
    """The three keys every match payload carries. `team_results_only` is the resolved answer the
    screens act on; `_own` is the map's switch as stored (None = follows the event), which the map
    switch control shows; `_source` says why, so the grid can word its note (open roster or not)."""
    return {
        "team_results_only": is_team_only(match, event),
        "team_results_only_own": match.team_results_only,
        "team_results_only_source": team_only_source(match, event),
    }


class TeamOnlyMap(Exception):
    """Raised by assert_player_doors_open. Doors turn it into a 400 carrying `code` and `message`."""

    code = "map_team_only"
    message = ("This map is set to team results only, so it takes team placements and kills, not "
               "player results. Switch the map back to player results first.")


def assert_player_doors_open(match, event):
    """Raise TeamOnlyMap when a door that writes PLAYER results must refuse this map."""
    if refuses_player_doors(match, event):
        raise TeamOnlyMap()


def refusal(match, event):
    """The 400 body a door that writes PLAYER results answers on this map, or None when it is open.
    Doors: views.upload_team_match_result (Capture + log file), views.upload_match_result_image (OCR),
    views_team_submissions (submit + approve). The OCR review commit raises TeamOnlyMap instead."""
    if refuses_player_doors(match, event):
        return {"message": TeamOnlyMap.message, "code": TeamOnlyMap.code}
    return None


def players_refusal(match, event, results_payload):
    """Manual entry and edit post a whole map; on a map the new switches made team-only they may carry
    team totals but not player rows. Returns the 400 body when a team still posts players."""
    if not refuses_player_doors(match, event):
        return None
    for item in results_payload or []:
        if isinstance(item, dict) and (item.get("players") or []):
            return {
                "message": ("This map is set to team results only. Enter each team's total kills "
                            "instead of player kills, or switch the map back to player results."),
                "code": "map_team_only_players",
            }
    return None

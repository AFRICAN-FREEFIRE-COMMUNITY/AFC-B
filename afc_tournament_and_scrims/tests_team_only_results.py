"""Team-only results (inbox #684, owner 2026-12-23): score a map from team placement + team kills alone.

WHAT THE OWNER ASKED
    "There should be a way to attribute scores to teams, especially for events that we can't get
    metrics, let's just be able to upload only the results of teams, without having to add players."
    Picked in the same session: a switch for the whole event AND a switch per map ("2 and 3").

WHAT THIS FILE PINS
    1. The one rule (afc_tournament_and_scrims/team_only.py): a map's own switch wins in both
       directions, an unset map follows the event, and an open-roster event keeps its existing
       team-only grid WITHOUT closing Capture / OCR / submissions (those refuse only on the new
       switches).
    2. Every match payload the screens read carries the resolved answer, so no screen works it out.
    3. Flipping the event switch rewrites nothing already stored.

Spec: WEBSITE/tasks/team-only-results-design-2026-12-23.md. Plan: tasks/plan-team-only-results-2026-12-23.md.
Run: DB_PORT=3397 AFC_TEST_DB_NAME=test_afc_teamonly python manage.py test afc_tournament_and_scrims.tests_team_only_results
"""
import json
from datetime import date, time, timedelta

from django.test import Client, TestCase, override_settings

from afc_auth.models import SessionToken, User, UserProfile
from afc_team.models import Team
from afc_tournament_and_scrims.models import (
    Event,
    Leaderboard,
    Match,
    StageGroups,
    Stages,
    TournamentPlayerMatchStats,
    TournamentTeam,
    TournamentTeamMatchStats,
)


def _user(username, role="player"):
    u = User.objects.create(
        username=username, email=f"{username}@x.com", full_name=username.title(),
        role=role, password="x", country="Nigeria", uid=None,
    )
    UserProfile.objects.create(user=u)
    return u, SessionToken.objects.create(user=u, token=f"tok_{username}").token


# Kill point 2 and a placement table that is not the default, so a test that only "passes" because
# both sides fell back to defaults cannot pass here.
SCORING = {"placement_points": {"1": 12, "2": 9, "3": 8, "4": 7}, "kill_point": 2}


@override_settings(GOOGLE_OAUTH_CLIENT_ID="gid", VENT_CLIENT_ID="", VENT_CLIENT_SECRET="")
class TeamOnlyFixture(TestCase):
    """One squad event, one battle royale group with two maps, two teams. Shared by every test class
    in this file so the later tasks (write door, recounts, refusals) build on the same ground."""

    def setUp(self):
        self.admin, self.token = _user("teamonlyadmin", role="admin")
        self.event = Event.objects.create(
            event_name="Team Only Cup", slug="team-only-cup",
            competition_type="tournament", participant_type="squad",
            event_type="online", event_mode="single",
            max_teams_or_players=16, number_of_stages=1,
            start_date=date.today() + timedelta(days=1),
            end_date=date.today() + timedelta(days=2),
            registration_open_date=date.today() - timedelta(days=1),
            registration_end_date=date.today(),
            creator=self.admin,
        )
        self.stage = Stages.objects.create(
            event=self.event, stage_name="Stage 1",
            start_date=date.today() + timedelta(days=1),
            end_date=date.today() + timedelta(days=2),
            number_of_groups=1, stage_format="battle_royale",
            teams_qualifying_from_stage=4,
        )
        self.group = StageGroups.objects.create(
            stage=self.stage, group_name="Group 1",
            playing_date=date.today() + timedelta(days=1),
            playing_time=time(18, 0), teams_qualifying=4, match_count=2,
        )
        self.leaderboard = Leaderboard.objects.create(
            leaderboard_name="Group 1 LB", event=self.event, stage=self.stage, group=self.group,
            creator=self.admin, placement_points=SCORING["placement_points"], kill_point=2.0,
            leaderboard_method="manual",
        )
        self.match = Match.objects.create(
            leaderboard=self.leaderboard, group=self.group, match_number=1, match_map="Bermuda",
            scoring_settings=SCORING)
        self.match2 = Match.objects.create(
            leaderboard=self.leaderboard, group=self.group, match_number=2, match_map="Purgatory",
            scoring_settings=SCORING)
        self.tt_a, self.player_a = self._competitor("ALPHA SQUAD")
        self.tt_b, self.player_b = self._competitor("BRAVO SQUAD")

    def _competitor(self, team_name):
        owner, _ = _user(f"owner{team_name.replace(' ', '').lower()}")
        team = Team.objects.create(
            team_name=team_name, team_owner=owner, team_creator=owner,
            country="Nigeria", join_settings="open",
        )
        return TournamentTeam.objects.create(event=self.event, team=team), owner

    def post(self, path, body, token=None):
        return Client().post(
            path, data=json.dumps(body), content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token or self.token}",
        )

    def match_payloads(self, path):
        resp = self.post(path, {"slug": self.event.slug})
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        payload = resp.json()
        details = payload.get("event_details", payload)
        out = {}
        for stage in details.get("stages", []):
            for group in stage.get("groups", []):
                for m in group.get("matches", []):
                    out[m["match_id"]] = m
        return out


# ── 1. the one rule ──────────────────────────────────────────────────────────────────────────────
class TheRuleTests(TeamOnlyFixture):
    def _source(self, own, event_on, open_roster=False):
        from afc_tournament_and_scrims import team_only
        self.event.team_results_only = event_on
        self.event.open_roster = open_roster
        self.match.team_results_only = own
        return team_only.team_only_source(self.match, self.event)

    def test_map_on_beats_event_off(self):
        self.assertEqual(self._source(True, False), "map")

    def test_map_off_beats_event_on(self):
        self.assertIsNone(self._source(False, True))

    def test_unset_follows_event(self):
        self.assertEqual(self._source(None, True), "event")
        self.assertIsNone(self._source(None, False))

    def test_open_roster_is_team_only_but_keeps_doors_open(self):
        from afc_tournament_and_scrims import team_only
        self.assertEqual(self._source(None, False, open_roster=True), "open_roster")
        self.assertTrue(team_only.is_team_only(self.match, self.event))
        self.assertFalse(team_only.refuses_player_doors(self.match, self.event))

    def test_only_the_new_switches_refuse_player_doors(self):
        from afc_tournament_and_scrims import team_only
        self._source(True, False)
        self.assertTrue(team_only.refuses_player_doors(self.match, self.event))
        self._source(None, True)
        self.assertTrue(team_only.refuses_player_doors(self.match, self.event))
        self._source(False, True, open_roster=True)
        self.assertFalse(team_only.is_team_only(self.match, self.event))
        self.assertFalse(team_only.refuses_player_doors(self.match, self.event))


# ── 2. every payload the screens read carries the answer ─────────────────────────────────────────
class PayloadTests(TeamOnlyFixture):
    KEYS = ("team_results_only", "team_results_only_own", "team_results_only_source")

    def setUp(self):
        super().setUp()
        Event.objects.filter(pk=self.event.pk).update(team_results_only=True)
        Match.objects.filter(pk=self.match2.pk).update(team_results_only=False)

    def _check(self, path):
        rows = self.match_payloads(path)
        first, second = rows[self.match.match_id], rows[self.match2.match_id]
        for key in self.KEYS:
            self.assertIn(key, first, f"{path} match payload lacks {key}")
        self.assertEqual(
            (first["team_results_only"], first["team_results_only_own"], first["team_results_only_source"]),
            (True, None, "event"))
        self.assertEqual(
            (second["team_results_only"], second["team_results_only_own"], second["team_results_only_source"]),
            (False, False, None))

    def test_event_details_carries_resolved_fields(self):
        self._check("/events/get-event-details/")

    def test_public_event_details_agrees(self):
        self._check("/events/get-event-details-not-logged-in/")

    def test_event_contract_exposes_the_event_switch(self):
        resp = self.post("/events/get-event-details/", {"slug": self.event.slug})
        details = resp.json().get("event_details", resp.json())
        self.assertIs(details.get("team_results_only"), True)


# ── 3. flipping the switch rewrites nothing ──────────────────────────────────────────────────────
class SwitchRewritesNothingTests(TeamOnlyFixture):
    def test_switching_event_on_changes_no_stored_row(self):
        ts = TournamentTeamMatchStats.objects.create(
            match=self.match, tournament_team=self.tt_a, placement=2, kills=5,
            placement_points=9, kill_points=5, total_points=14, played=True,
        )
        TournamentPlayerMatchStats.objects.create(team_stats=ts, player=self.player_a, kills=5, played=True)

        def snapshot():
            team = list(TournamentTeamMatchStats.objects.order_by("pk").values())
            players = list(TournamentPlayerMatchStats.objects.order_by("pk").values())
            return team, players

        before = snapshot()
        resp = self.post("/events/edit-event/", {"event_id": self.event.event_id, "team_results_only": True})
        self.assertIn(resp.status_code, (200, 201), resp.content[:400])
        self.event.refresh_from_db()
        self.assertTrue(self.event.team_results_only)
        self.assertEqual(snapshot(), before)


class EveryMatchPayloadCarriesTheFieldsTests(TestCase):
    """A fourth hand-built match payload must not be added without the team-only keys (the `played`
    key drifted exactly this way, test_played_round_trip). Counts the LIVE lines of views.py, skipping
    the commented-out old copies, so a comment cannot satisfy it (R47)."""

    def test_every_match_payload_carries_the_fields(self):
        from pathlib import Path
        src = (Path(__file__).parent / "views.py").read_text(encoding="utf-8").splitlines()
        live = [ln.strip() for ln in src if not ln.lstrip().startswith("#")]
        payloads = sum(1 for ln in live if ln == '"match_number": match.match_number,')
        carried = sum(1 for ln in live if ln == "**team_only.match_fields(match, event),")
        self.assertGreaterEqual(payloads, 3)
        self.assertEqual(carried, payloads)


# ── 4. one write door, and the typed-total stamp (plan Task 2) ───────────────────────────────────
class WriteDoorTests(TeamOnlyFixture):
    ENTER = "/events/enter-team-match-result-manual/"
    EDIT = "/events/edit-match-result/"

    def setUp(self):
        super().setUp()
        # A second player on ALPHA, so a map can have one player in and one sitting out.
        self.bench, _ = _user("alphabench")

    def save(self, path, match, results):
        resp = self.post(path, {"match_id": match.match_id, "results": results})
        self.assertEqual(resp.status_code, 200, resp.content[:400])

    def team_row(self, match, tt):
        return TournamentTeamMatchStats.objects.get(match=match, tournament_team=tt)

    def snapshot(self, match):
        """Every stored column of the map, minus the row ids a re-save necessarily changes."""
        teams = sorted(
            ({k: v for k, v in r.items() if k != "team_stats_id"}
             for r in TournamentTeamMatchStats.objects.filter(match=match).values()),
            key=lambda r: r["tournament_team_id"])
        players = sorted(
            ({k: v for k, v in r.items() if k not in ("player_stats_id", "team_stats_id")}
             for r in TournamentPlayerMatchStats.objects.filter(team_stats__match=match).values()),
            key=lambda r: r["player_id"])
        return teams, players

    def test_edit_keeps_team_level_kills(self):
        """THE REPORTED HOLE: edit_match_result kept its own copy of the write and ignored the
        team-level kills, so re-saving an entered team-only map stored 0."""
        self.save(self.ENTER, self.match, [
            {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 1, "played": True, "players": [], "kills": 7},
            {"tournament_team_id": self.tt_b.tournament_team_id, "placement": 2, "played": True, "players": [], "kills": 3},
        ])
        self.save(self.EDIT, self.match, [
            {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 1, "played": True, "players": [], "kills": 9},
            {"tournament_team_id": self.tt_b.tournament_team_id, "placement": 2, "played": True, "players": [], "kills": 3},
        ])
        self.assertEqual(self.team_row(self.match, self.tt_a).kills, 9)
        self.assertEqual(self.team_row(self.match, self.tt_b).kills, 3)

    def test_edit_matches_enter(self):
        """Four doors, one write: the same map through enter and through edit stores the same
        columns, including a player who sat out and a team entered as a total."""
        results = [
            {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 2, "played": True,
             "bonus_points": 1, "penalty_points": 0,
             "players": [{"user_id": self.player_a.pk, "kills": 4, "played": True},
                         {"user_id": self.bench.pk, "kills": 0, "played": False}]},
            {"tournament_team_id": self.tt_b.tournament_team_id, "placement": 1, "played": True,
             "players": [], "kills": 5},
        ]
        self.save(self.ENTER, self.match, results)
        entered = self.snapshot(self.match)
        self.save(self.EDIT, self.match, results)
        self.assertEqual(self.snapshot(self.match), entered)

    def test_stamp_only_on_team_level_branch(self):
        self.save(self.ENTER, self.match, [
            {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 2, "played": True,
             "players": [{"user_id": self.player_a.pk, "kills": 4, "played": True}]},
            {"tournament_team_id": self.tt_b.tournament_team_id, "placement": 1, "played": True,
             "players": [], "kills": 5},
        ])
        self.assertFalse(self.team_row(self.match, self.tt_a).kills_typed_as_total)
        self.assertTrue(self.team_row(self.match, self.tt_b).kills_typed_as_total)

    def test_typed_total_scores_like_player_sum(self):
        """Placement 3 and 6 kills score the same typed as a total or summed 4 + 2 from players."""
        other = {"tournament_team_id": self.tt_b.tournament_team_id, "placement": 1, "played": True,
                 "players": [], "kills": 0}
        self.save(self.ENTER, self.match, [
            {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 3, "played": True,
             "players": [], "kills": 6}, other])
        self.save(self.ENTER, self.match2, [
            {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 3, "played": True,
             "players": [{"user_id": self.player_a.pk, "kills": 4, "played": True},
                         {"user_id": self.bench.pk, "kills": 2, "played": True}]}, other])
        typed, summed = self.team_row(self.match, self.tt_a), self.team_row(self.match2, self.tt_a)
        self.assertEqual((typed.kills, typed.total_points), (summed.kills, summed.total_points))
        self.assertEqual(typed.total_points, 8 + 6 * 2)


# ── 5. recounts keep typed totals (plan Task 3) ──────────────────────────────────────────────────
class RecountTests(TeamOnlyFixture):
    """MAP 1 is entered as team totals; MAP 2 looks like a Capture upload (player rows). Every recount
    the event can run must leave MAP 1's typed kills alone while still rebuilding MAP 2."""

    def setUp(self):
        super().setUp()
        resp = self.post("/events/enter-team-match-result-manual/", {"match_id": self.match.match_id, "results": [
            {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 1, "played": True, "players": [], "kills": 7},
            {"tournament_team_id": self.tt_b.tournament_team_id, "placement": 2, "played": True, "players": [], "kills": 3},
        ]})
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        ts = TournamentTeamMatchStats.objects.create(
            match=self.match2, tournament_team=self.tt_a, placement=2, kills=4,
            placement_points=9, kill_points=8, total_points=17, played=True)
        TournamentPlayerMatchStats.objects.create(team_stats=ts, player=self.player_a, kills=4, played=True)
        TournamentTeamMatchStats.objects.create(
            match=self.match2, tournament_team=self.tt_b, placement=1, kills=0,
            placement_points=12, kill_points=0, total_points=12, played=True)

    def typed(self):
        row = TournamentTeamMatchStats.objects.get(match=self.match, tournament_team=self.tt_a)
        return row.kills, row.kill_points, row.total_points

    def test_recompute_keeps_typed_totals(self):
        from afc_tournament_and_scrims.views import _recompute_team_kills_for_event
        before = self.typed()
        self.assertEqual(before, (7, 14, 26))
        _recompute_team_kills_for_event(self.event)
        self.assertEqual(self.typed(), before)
        # ...while a player-built row is still rebuilt from its players.
        self.assertEqual(
            TournamentTeamMatchStats.objects.get(match=self.match2, tournament_team=self.tt_a).kills, 4)

    def test_flag_toggle_keeps_typed_totals(self):
        resp = Client().patch(
            "/events/flagged-kills/set/",
            data=json.dumps({"event_id": self.event.event_id, "count_flagged_kills": False}),
            content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.token}")
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        self.assertEqual(self.typed(), (7, 14, 26))

    def test_fold_adds_no_flag_on_top_of_a_typed_total(self):
        """A typed total IS the team's whole kill count: a flag left over from an earlier Capture
        upload of this map must not be added on top of it."""
        from afc_tournament_and_scrims.models import MatchKillFlag
        from afc_tournament_and_scrims.views import _fold_flagged_kills_into_saved_match
        MatchKillFlag.objects.create(match=self.match, tournament_team=self.tt_a, uid="123",
                                     name="ringer", kills=2, reason="not_on_roster", count_kills=True)
        _fold_flagged_kills_into_saved_match(self.event, self.match)
        self.assertEqual(self.typed(), (7, 14, 26))

    def test_team_rankings_count_typed_rows(self):
        """Spec 5.5: nothing to build, team rankings read the stored team row. Pinned so a later
        change to the rankings cannot quietly drop typed maps."""
        from afc_rankings import aggregation
        play_day = date(2099, 5, 10)
        Match.objects.filter(pk__in=[self.match.pk, self.match2.pk]).update(played_on=play_day)
        Event.objects.filter(pk=self.event.pk).update(
            event_status="completed", tournament_tier="tier_3", is_draft=False)
        agg = aggregation.compute_team_monthly(self.tt_a.team, date(2099, 5, 1))
        self.assertEqual(agg.total_kills, 7 + 4)


# ── 6. the map switch endpoint and the doors that refuse (plan Task 4) ───────────────────────────
class MapSwitchTests(TeamOnlyFixture):
    URL = "/events/set-match-team-only/"

    def test_set_switch_round_trip(self):
        for value, resolved in ((True, True), (False, False), (None, False)):
            resp = self.post(self.URL, {"match_id": self.match.match_id, "team_results_only": value})
            self.assertEqual(resp.status_code, 200, resp.content[:400])
            self.assertEqual(resp.json()["team_results_only_own"], value)
            row = self.match_payloads("/events/get-event-details/")[self.match.match_id]
            self.assertEqual((row["team_results_only_own"], row["team_results_only"]), (value, resolved))

    def test_set_switch_rejects_a_value_that_is_not_true_false_or_null(self):
        resp = self.post(self.URL, {"match_id": self.match.match_id, "team_results_only": "maybe"})
        self.assertEqual((resp.status_code, resp.json().get("code")), (400, "team_results_only_invalid"))

    def test_set_switch_needs_a_match(self):
        resp = self.post(self.URL, {"team_results_only": True})
        self.assertEqual((resp.status_code, resp.json().get("code")), (400, "match_required"))

    def test_set_switch_refuses_stranger(self):
        _, stranger = _user("switchstranger")
        resp = self.post(self.URL, {"match_id": self.match.match_id, "team_results_only": True}, token=stranger)
        self.assertEqual((resp.status_code, resp.json().get("code")), (403, "not_permission_manage_results"))
        self.match.refresh_from_db()
        self.assertIsNone(self.match.team_results_only)

    def test_set_switch_refuses_signed_out(self):
        resp = Client().post(self.URL, data=json.dumps({"match_id": self.match.match_id, "team_results_only": True}),
                             content_type="application/json")
        self.assertEqual(resp.status_code, 401)

    def test_set_switch_refuses_solo(self):
        Event.objects.filter(pk=self.event.pk).update(participant_type="solo")
        resp = self.post(self.URL, {"match_id": self.match.match_id, "team_results_only": True})
        self.assertEqual((resp.status_code, resp.json().get("code")), (400, "endpoint_team_events"))


class RefusingDoorsTests(TeamOnlyFixture):
    """With this map's own switch ON, every door that writes PLAYER results refuses with a code."""

    def setUp(self):
        super().setUp()
        Match.objects.filter(pk=self.match.pk).update(team_results_only=True)
        self.match.refresh_from_db()

    def multipart(self, path, data):
        return Client().post(path, data=data, HTTP_AUTHORIZATION=f"Bearer {self.token}")

    def assertRefused(self, resp, code="map_team_only"):
        self.assertEqual(resp.status_code, 400, resp.content[:400])
        self.assertEqual(resp.json().get("code"), code)

    def test_log_upload_refused(self):
        """The Capture client and the match-log upload both arrive here."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        resp = self.multipart("/events/upload-team-match-result/", {
            "match_id": self.match.match_id,
            "file": SimpleUploadedFile("match.txt", b"TeamName: ALPHA SQUAD", content_type="text/plain")})
        self.assertRefused(resp)
        self.assertFalse(TournamentTeamMatchStats.objects.filter(match=self.match).exists())

    # No AI key, so a regression that lets the request through can never reach Gemini from a test.
    @override_settings(GEMINI_API_KEY="")
    def test_ocr_upload_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        resp = self.multipart("/events/upload-match-result-image/", {
            "match_id": self.match.match_id,
            "images": SimpleUploadedFile("shot.png", b"\x89PNG\r\n\x1a\n0000", content_type="image/png")})
        self.assertRefused(resp)

    def test_ocr_commit_refused(self):
        from afc_ocr.services.commit import commit_team_result
        from afc_tournament_and_scrims.team_only import TeamOnlyMap
        with self.assertRaises(TeamOnlyMap):
            commit_team_result(self.match, [])

    def test_submission_refused(self):
        Event.objects.filter(pk=self.event.pk).update(allow_team_result_submissions=True)
        resp = self.post("/events/team-map-results/submit/", {
            "match_id": self.match.match_id,
            "results": {"placement": 1, "played": True, "players": []}}, token=None)
        self.assertRefused(resp)

    def test_approval_refused(self):
        from afc_tournament_and_scrims.models import TeamMapResultSubmission
        sub = TeamMapResultSubmission.objects.create(
            match=self.match, tournament_team=self.tt_a, submitted_by=self.player_a,
            submitted_payload={"placement": 1, "played": True, "players": []}, status="pending")
        resp = self.post(f"/events/team-map-results/{sub.pk}/approve/", {})
        self.assertRefused(resp)
        sub.refresh_from_db()
        self.assertEqual(sub.status, "pending")

    def test_manual_player_entries_refused(self):
        body = {"match_id": self.match.match_id, "results": [
            {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 1, "played": True,
             "players": [{"user_id": self.player_a.pk, "kills": 3, "played": True}]},
            {"tournament_team_id": self.tt_b.tournament_team_id, "placement": 2, "played": True,
             "players": [], "kills": 1}]}
        self.assertRefused(self.post("/events/enter-team-match-result-manual/", body), "map_team_only_players")
        self.assertRefused(self.post("/events/edit-match-result/", body), "map_team_only_players")
        # The same map as team totals goes through.
        body["results"][0] = {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 1,
                              "played": True, "players": [], "kills": 3}
        self.assertEqual(self.post("/events/enter-team-match-result-manual/", body).status_code, 200)

    def test_open_roster_capture_still_accepted(self):
        """An open-roster event keeps every door it had: the map follows the event, the grid is
        team-only, but the log upload is not refused for that reason."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        Match.objects.filter(pk=self.match.pk).update(team_results_only=None)
        Event.objects.filter(pk=self.event.pk).update(open_roster=True)
        resp = self.multipart("/events/upload-team-match-result/", {
            "match_id": self.match.match_id,
            "file": SimpleUploadedFile("match.txt", b"TeamName: ALPHA SQUAD", content_type="text/plain")})
        self.assertNotEqual(resp.json().get("code"), "map_team_only", resp.content[:400])

"""Team results spreadsheet: template, sample, preview, commit (inbox #684, plan Task 5).

The owner asked for team-only results "typed in the grid AND a spreadsheet upload", and on the
mockup: "let there be a sample of how the spreadsheet should look like that people can download".

WHAT THIS FILE PINS
    - the template carries the group's own teams and maps, the sample carries invented ones, and both
      read back through the same parser (one header, one rule list: team_results_sheet.py);
    - the preview saves nothing, matches names ignoring capitals and spaces, and never guesses
      between two teams whose names read the same;
    - the commit stores exactly what the grid would store for the same numbers (four doors, one
      write), sets the map to team results only, keeps bonus and penalty, and leaves a map the sheet
      does not carry untouched;
    - the upload is sniffed, capped and refused with a code; strangers are refused.

Run: DB_PORT=3397 AFC_TEST_DB_NAME=test_afc_teamonly python manage.py test afc_tournament_and_scrims.tests_team_results_sheet
"""
import csv
import io
import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from openpyxl import Workbook, load_workbook

from afc_team.models import Team
from afc_tournament_and_scrims.models import (
    Match,
    StageGroupCompetitor,
    TournamentTeam,
    TournamentTeamMatchStats,
)
from afc_tournament_and_scrims.tests_team_only_results import TeamOnlyFixture, _user

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def xlsx_bytes(rows, extra_sheet=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "Results"
    for r in rows:
        ws.append(r)
    if extra_sheet:
        other = wb.create_sheet("Notes")
        for r in extra_sheet:
            other.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def csv_bytes(rows):
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode("utf-8")


HEAD2 = ["Team", "MATCH 1 placement", "MATCH 1 kills", "MATCH 2 placement", "MATCH 2 kills"]
HEAD1 = ["Team", "MATCH 1 placement", "MATCH 1 kills"]


class SheetFixture(TeamOnlyFixture):
    def setUp(self):
        super().setUp()
        for tt in (self.tt_a, self.tt_b):
            StageGroupCompetitor.objects.create(stage_group=self.group, tournament_team=tt)

    def upload(self, path, data, extra=None, token=None, name="results.xlsx"):
        body = {"group_id": self.group.group_id,
                "file": SimpleUploadedFile(name, data, content_type=XLSX)}
        body.update(extra or {})
        return Client().post(path, data=body, HTTP_AUTHORIZATION=f"Bearer {token or self.token}")

    def preview(self, rows, **kw):
        resp = self.upload("/events/team-sheet-preview/", xlsx_bytes(rows), **kw)
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        return resp.json()

    def commit(self, rows, picks=None, expect=200):
        resp = self.upload("/events/team-sheet-commit/", xlsx_bytes(rows),
                           extra={"picks": json.dumps(picks or {})})
        self.assertEqual(resp.status_code, expect, resp.content[:400])
        return resp.json()

    def row(self, match, tt):
        return TournamentTeamMatchStats.objects.get(match=match, tournament_team=tt)


class TemplateAndSampleTests(SheetFixture):
    def test_template_columns(self):
        resp = Client().get(f"/events/team-sheet-template/?group_id={self.group.group_id}",
                            HTTP_AUTHORIZATION=f"Bearer {self.token}")
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        self.assertEqual(resp["Content-Type"], XLSX)
        self.assertIn("attachment", resp["Content-Disposition"])
        wb = load_workbook(io.BytesIO(resp.content))
        self.assertEqual(wb.sheetnames, ["Results", "How to fill"])
        rows = [[c.value for c in r] for r in wb["Results"].iter_rows()]
        self.assertEqual(rows[0], HEAD2)
        self.assertEqual([r[0] for r in rows[1:]], ["ALPHA SQUAD", "BRAVO SQUAD"])

    def test_sample_reads_back_clean(self):
        from afc_tournament_and_scrims import team_results_sheet as sheet
        table = sheet.read_sheet(sheet.build_sample())
        self.assertEqual(table[0], sheet.sheet_header(3))
        parsed = sheet.parse_table(table)
        self.assertEqual(len(parsed["rows"]), 6)
        self.assertEqual(sorted(parsed["map_numbers"]), [1, 2, 3])
        team_d = next(r for r in parsed["rows"] if r["name"] == "Example Team D")
        self.assertEqual(team_d["maps"][3], (None, None))
        self.assertEqual([e for r in parsed["rows"] for e in r["errors"]], [])

    def test_sample_needs_sign_in(self):
        self.assertEqual(Client().get("/events/team-sheet-sample/").status_code, 401)
        resp = Client().get("/events/team-sheet-sample/", HTTP_AUTHORIZATION=f"Bearer {self.token}")
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, XLSX))

    def test_only_first_sheet_read(self):
        from afc_tournament_and_scrims import team_results_sheet as sheet
        data = xlsx_bytes([HEAD1, ["ALPHA SQUAD", 1, 3]], extra_sheet=[["junk", "x"], ["BRAVO SQUAD", 2]])
        self.assertEqual(sheet.read_sheet(data), [HEAD1, ["ALPHA SQUAD", 1, 3]])


class PreviewTests(SheetFixture):
    def test_preview_matches_case_and_spaces(self):
        out = self.preview([HEAD1, ["  alpha   SQUAD ", 1, 7], ["Bravo Squad", 2, 3]])
        self.assertTrue(out["ok"], out)
        self.assertEqual([t["tournament_team_id"] for t in out["teams"]],
                         [self.tt_a.tournament_team_id, self.tt_b.tournament_team_id])

    def test_preview_ambiguous_names_need_a_pick(self):
        owner, _ = _user("ownertwin")
        twin = Team.objects.create(team_name="Alpha  Squad", team_owner=owner, team_creator=owner,
                                   country="Nigeria", join_settings="open")
        tt_twin = TournamentTeam.objects.create(event=self.event, team=twin)
        StageGroupCompetitor.objects.create(stage_group=self.group, tournament_team=tt_twin)
        out = self.preview([HEAD1, ["alpha squad", 1, 7], ["BRAVO SQUAD", 2, 3]])
        self.assertFalse(out["ok"])
        first = out["teams"][0]
        self.assertEqual((first["status"], first["tournament_team_id"]), ("ambiguous", None))
        self.assertEqual(len(first["candidates"]), 2)

    def test_preview_takes_picks(self):
        # The dialog re-previews after each hand pick, so the server, not the screen, decides "ok".
        out = self.preview([HEAD1, ["ALPHA SQUADD", 1, 7], ["BRAVO SQUAD", 2, 3]],
                           extra={"picks": json.dumps({"2": self.tt_a.tournament_team_id})})
        self.assertTrue(out["ok"], out)
        self.assertEqual((out["teams"][0]["status"], out["teams"][0]["tournament_team_id"]),
                         ("picked", self.tt_a.tournament_team_id))

    def test_preview_flags_a_pick_that_doubles_a_team(self):
        out = self.preview([HEAD1, ["ALPHA SQUADD", 1, 7], ["BRAVO SQUAD", 2, 3]],
                           extra={"picks": json.dumps({"2": self.tt_b.tournament_team_id})})
        self.assertFalse(out["ok"])
        self.assertIn("sheet_team_twice", [e["code"] for e in out["teams"][0]["errors"]])

    def test_preview_refuses_picks_that_are_not_an_object(self):
        resp = self.upload("/events/team-sheet-preview/", xlsx_bytes([HEAD1, ["ALPHA SQUAD", 1, 7]]),
                           extra={"picks": "[1]"})
        self.assertEqual((resp.status_code, resp.json()["code"]), (400, "sheet_picks_invalid"))

    def test_preview_reports_unknown_map_column(self):
        out = self.preview([HEAD1 + ["MATCH 4 placement", "MATCH 4 kills"],
                            ["ALPHA SQUAD", 1, 7, 1, 1], ["BRAVO SQUAD", 2, 3, 2, 2]])
        self.assertEqual(out["unknown_columns"], ["MATCH 4 placement", "MATCH 4 kills"])
        self.assertEqual([m["match_number"] for m in out["maps"]], [1])

    def test_kills_without_placement_is_row_error(self):
        out = self.preview([HEAD1, ["ALPHA SQUAD", None, 7], ["BRAVO SQUAD", 1, 3]])
        self.assertFalse(out["ok"])
        self.assertEqual([e["code"] for e in out["teams"][0]["errors"]], ["sheet_kills_without_placement"])

    def test_number_that_is_not_a_number_is_row_error(self):
        out = self.preview([HEAD1, ["ALPHA SQUAD", "first", 7], ["BRAVO SQUAD", 1, 300]])
        self.assertFalse(out["ok"])
        self.assertEqual([e["code"] for t in out["teams"] for e in t["errors"]],
                         ["sheet_number_invalid", "sheet_number_invalid"])

    def test_duplicate_placement_is_map_error(self):
        out = self.preview([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 1, 3]])
        self.assertFalse(out["ok"])
        self.assertTrue(out["maps"][0]["errors"])

    def test_team_left_out_of_the_sheet_is_a_warning(self):
        out = self.preview([HEAD1, ["ALPHA SQUAD", 1, 7]])
        self.assertTrue(out["ok"], out)
        self.assertIn("BRAVO SQUAD", " ".join(w["message"] for w in out["warnings"]))

    def test_preview_warns_before_replacing_player_kills(self):
        ts = TournamentTeamMatchStats.objects.create(match=self.match, tournament_team=self.tt_a,
                                                     placement=1, kills=4, played=True)
        from afc_tournament_and_scrims.models import TournamentPlayerMatchStats
        TournamentPlayerMatchStats.objects.create(team_stats=ts, player=self.player_a, kills=4, played=True)
        out = self.preview([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 2, 3]])
        self.assertEqual([w["code"] for w in out["maps"][0]["warnings"]],
                         ["sheet_replaces_player_kills", "sheet_sets_team_only"])

    def test_preview_saves_nothing(self):
        self.preview([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 2, 3]])
        self.assertFalse(TournamentTeamMatchStats.objects.exists())
        self.match.refresh_from_db()
        self.assertIsNone(self.match.team_results_only)


class CommitTests(SheetFixture):
    def test_commit_matches_manual_entry(self):
        """Four doors, one write: the sheet and the grid store the same columns for the same map."""
        self.commit([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 2, 3]])
        resp = self.post("/events/enter-team-match-result-manual/", {"match_id": self.match2.match_id, "results": [
            {"tournament_team_id": self.tt_a.tournament_team_id, "placement": 1, "played": True, "players": [], "kills": 7},
            {"tournament_team_id": self.tt_b.tournament_team_id, "placement": 2, "played": True, "players": [], "kills": 3},
        ]})
        self.assertEqual(resp.status_code, 200, resp.content[:300])

        def cols(match):
            return sorted(({k: v for k, v in r.items() if k not in ("team_stats_id", "match_id")}
                           for r in TournamentTeamMatchStats.objects.filter(match=match).values()),
                          key=lambda r: r["tournament_team_id"])
        self.assertEqual(cols(self.match), cols(self.match2))
        self.assertTrue(all(r["kills_typed_as_total"] for r in cols(self.match)))

    def test_commit_sets_map_team_only(self):
        out = self.commit([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 2, 3]])
        self.assertEqual(out["saved_maps"], [self.match.match_id])
        self.match.refresh_from_db()
        self.assertIs(self.match.team_results_only, True)
        self.assertTrue(self.match.result_inputted)

    def test_commit_leaves_a_map_already_team_only_by_the_event_alone(self):
        from afc_tournament_and_scrims.models import Event
        Event.objects.filter(pk=self.event.pk).update(team_results_only=True)
        self.commit([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 2, 3]])
        self.match.refresh_from_db()
        self.assertIsNone(self.match.team_results_only)

    def test_both_blank_is_did_not_play(self):
        self.commit([HEAD2, ["ALPHA SQUAD", 1, 7, 1, 2], ["BRAVO SQUAD", 2, 3, None, None]])
        self.assertFalse(self.row(self.match2, self.tt_b).played)
        self.assertTrue(self.row(self.match, self.tt_b).played)

    def test_missing_map_left_untouched(self):
        TournamentTeamMatchStats.objects.create(match=self.match2, tournament_team=self.tt_a,
                                                placement=1, kills=9, total_points=30, played=True)
        self.commit([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 2, 3]])
        self.assertEqual((self.row(self.match2, self.tt_a).kills, self.row(self.match2, self.tt_a).total_points), (9, 30))
        self.match2.refresh_from_db()
        self.assertIsNone(self.match2.team_results_only)

    def test_commit_keeps_bonus_and_penalty(self):
        TournamentTeamMatchStats.objects.create(match=self.match, tournament_team=self.tt_a,
                                                placement=2, kills=1, played=True,
                                                bonus_points=5, penalty_points=2)
        self.commit([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 2, 3]])
        r = self.row(self.match, self.tt_a)
        self.assertEqual((r.bonus_points, r.penalty_points, r.total_points), (5, 2, 12 + 14 + 5 - 2))

    def test_commit_refuses_an_unmatched_name(self):
        out = self.commit([HEAD1, ["ALPHA SQUADD", 1, 7], ["BRAVO SQUAD", 2, 3]], expect=400)
        self.assertEqual(out["code"], "sheet_team_unmatched")
        self.assertFalse(TournamentTeamMatchStats.objects.exists())

    def test_commit_uses_picks(self):
        self.commit([HEAD1, ["ALPHA SQUADD", 1, 7], ["BRAVO SQUAD", 2, 3]],
                    picks={"2": self.tt_a.tournament_team_id})
        self.assertEqual(self.row(self.match, self.tt_a).kills, 7)

    def test_commit_refuses_two_rows_for_one_team(self):
        out = self.commit([HEAD1, ["ALPHA SQUADD", 1, 7], ["BRAVO SQUAD", 2, 3]],
                          picks={"2": self.tt_b.tournament_team_id}, expect=400)
        self.assertEqual(out["code"], "sheet_team_twice")

    def test_commit_refuses_a_bad_map_and_writes_nothing(self):
        out = self.commit([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 1, 3]], expect=400)
        self.assertEqual(out["code"], "sheet_map_invalid")
        self.assertFalse(TournamentTeamMatchStats.objects.exists())

    def test_csv_accepted(self):
        resp = self.upload("/events/team-sheet-commit/",
                           csv_bytes([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 2, 3]]),
                           extra={"picks": "{}"}, name="results.csv")
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        self.assertEqual(self.row(self.match, self.tt_b).kills, 3)


class UploadSafetyTests(SheetFixture):
    def test_upload_refuses_large_and_wrong_type(self):
        big = self.upload("/events/team-sheet-preview/", b"PK\x03\x04" + b"0" * (2 * 1024 * 1024))
        self.assertEqual((big.status_code, big.json().get("code")), (400, "sheet_too_large"))
        png = self.upload("/events/team-sheet-preview/", b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        self.assertEqual((png.status_code, png.json().get("code")), (400, "sheet_type_not_allowed"))
        broken = self.upload("/events/team-sheet-preview/", b"PK\x03\x04not really a workbook")
        self.assertEqual((broken.status_code, broken.json().get("code")), (400, "sheet_unreadable"))

    def test_sheet_endpoints_refuse_stranger(self):
        _, stranger = _user("sheetstranger")
        data = xlsx_bytes([HEAD1, ["ALPHA SQUAD", 1, 7], ["BRAVO SQUAD", 2, 3]])
        t = Client().get(f"/events/team-sheet-template/?group_id={self.group.group_id}",
                         HTTP_AUTHORIZATION=f"Bearer {stranger}")
        p = self.upload("/events/team-sheet-preview/", data, token=stranger)
        c = self.upload("/events/team-sheet-commit/", data, extra={"picks": "{}"}, token=stranger)
        self.assertEqual([r.status_code for r in (t, p, c)], [403, 403, 403])
        self.assertFalse(TournamentTeamMatchStats.objects.exists())

    def test_solo_event_refused(self):
        from afc_tournament_and_scrims.models import Event
        Event.objects.filter(pk=self.event.pk).update(participant_type="solo")
        resp = self.upload("/events/team-sheet-preview/", xlsx_bytes([HEAD1]))
        self.assertEqual((resp.status_code, resp.json().get("code")), (400, "endpoint_team_events"))

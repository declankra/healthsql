"""Behavior checks for the healthsql command. Run: python3 -m unittest -v (in this folder)."""

import io
import json
import shutil
import sqlite3
import tempfile
import time
import unittest
import uuid
import zlib
from importlib.machinery import SourceFileLoader
from pathlib import Path

HERE = Path(__file__).parent
health = SourceFileLoader("healthsql", str(HERE / "healthsql.py")).load_module()

MIDNIGHT = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))  # today 00:00, this computer's clock


def day(back):
    return time.strftime("%Y-%m-%d", time.localtime(MIDNIGHT - back * 86400 + 43200))


def new_id():
    return str(uuid.uuid4()).upper()


def quantity(metric, value, unit, start, end, source="Apple Watch"):
    return {"k": "q", "t": "HKQuantityTypeIdentifier" + metric, "id": new_id(), "s": start, "e": end, "v": value,
            "u": unit, "src": "test." + source.replace(" ", ""), "srcName": source}


def stage(value, start, end, source):
    return {"k": "c", "t": "HKCategoryTypeIdentifierSleepAnalysis", "id": new_id(), "s": start, "e": end, "v": value,
            "src": "test." + source.replace(" ", ""), "srcName": source}


def total(metric, back, **stats):
    t = "HKQuantityTypeIdentifier" + metric
    return {"k": "day", "t": t, "id": "day:%s:%s" % (t, day(back)), "day": day(back), "s": MIDNIGHT - back * 86400, **stats}


def day_range(metric, first_back, last_back=0):
    t = "HKQuantityTypeIdentifier" + metric
    return {"k": "days", "t": t, "id": "days:" + t, "from": day(first_back), "to": day(last_back)}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "export"
        self.db = Path(self.tmp.name) / "health.db"
        self.seq = 0
        self.saved = (health.EXPORT_DIR, health.HEALTH_DB)
        health.EXPORT_DIR, health.HEALTH_DB = self.folder, self.db
        self.addCleanup(lambda: setattr(health, "EXPORT_DIR", self.saved[0]) or setattr(health, "HEALTH_DB", self.saved[1]))

    def write(self, records, synced=None):
        """One file as the iPhone writes it: JSON lines, raw deflate."""
        self.seq += 1
        chunks = self.folder / "v1"
        chunks.mkdir(parents=True, exist_ok=True)
        packer = zlib.compressobj(wbits=-15)
        raw = "".join(json.dumps(r) + "\n" for r in records).encode()
        (chunks / ("%s-%06d.jsonl.deflate" % (day(0), self.seq))).write_bytes(packer.compress(raw) + packer.flush())
        (self.folder / "status.json").write_text(json.dumps({"last_sync": synced or time.time(), "errors": {}}))

    def rows(self, query):
        return health.run_sql(query)["rows"]


class DailyTotals(Case):
    def test_a_walk_that_three_devices_recorded_counts_once(self):
        walk = (MIDNIGHT - 86400 + 36000, MIDNIGHT - 86400 + 39600)
        self.write([quantity("StepCount", 4000, "count", *walk, source="Apple Watch"),
                    quantity("StepCount", 3900, "count", *walk, source="iPhone"),
                    quantity("StepCount", 4100, "count", *walk, source="Oura"),
                    day_range("StepCount", 1), total("StepCount", 1, sum=4000, u="count")])
        self.assertEqual(self.rows("SELECT day, steps FROM daily"), [{"day": day(1), "steps": 4000.0}])
        self.assertEqual(self.rows("SELECT sum(value) AS raw FROM samples WHERE metric = 'StepCount'"), [{"raw": 12000.0}])

    def test_a_measure_that_does_not_add_up_has_average_low_and_high(self):
        self.write([day_range("HeartRate", 1), total("HeartRate", 1, avg=62.5, min=48, max=151, u="count/min")])
        self.assertEqual(self.rows("SELECT hr_avg, hr_min, hr_max FROM daily"), [{"hr_avg": 62.5, "hr_min": 48.0, "hr_max": 151.0}])
        self.assertEqual(self.rows("SELECT stat, value, min, max, unit FROM days"),
                         [{"stat": "avg", "value": 62.5, "min": 48.0, "max": 151.0, "unit": "count/min"}])

    def test_a_later_total_replaces_the_earlier_one(self):
        self.write([day_range("StepCount", 0), total("StepCount", 0, sum=1277, u="count")])
        self.write([day_range("StepCount", 0), total("StepCount", 0, sum=1200, u="count")])
        self.assertEqual(self.rows("SELECT steps FROM daily"), [{"steps": 1200.0}])

    def test_a_day_that_lost_all_its_records_loses_its_total(self):
        self.write([day_range("StepCount", 2), total("StepCount", 2, sum=500, u="count"), total("StepCount", 1, sum=900, u="count")])
        self.write([day_range("StepCount", 2), total("StepCount", 1, sum=900, u="count")])  # the phone asked again; day 2 is empty now
        self.assertEqual(self.rows("SELECT day, value FROM days ORDER BY day"), [{"day": day(1), "value": 900.0}])

    def test_two_ranges_in_one_file_apply_in_order(self):
        self.write([day_range("StepCount", 1), total("StepCount", 1, sum=500, u="count"), total("StepCount", 0, sum=10, u="count"),
                    day_range("StepCount", 1), total("StepCount", 0, sum=20, u="count")])
        self.assertEqual(self.rows("SELECT day, value FROM days"), [{"day": day(0), "value": 20.0}])


class Sleep(Case):
    def night(self, source, extra_minutes=0):
        bed = MIDNIGHT - 86400 - 7200  # 22:00, two evenings ago
        return [stage(3, bed, bed + 4 * 3600, source), stage(4, bed + 4 * 3600, bed + 5 * 3600, source),
                stage(5, bed + 5 * 3600, bed + 7 * 3600 + extra_minutes * 60, source)]

    def test_a_night_that_starts_before_midnight_stays_whole(self):
        self.write(self.night("Apple Watch"))
        self.assertEqual(self.rows("SELECT night, asleep_min, deep_min, rem_min, core_min FROM nights"),
                         [{"night": day(1), "asleep_min": 420.0, "deep_min": 60.0, "rem_min": 120.0, "core_min": 240.0}])

    def test_a_night_that_two_sources_recorded_comes_from_one(self):
        bed = MIDNIGHT - 86400 - 7200
        self.write(self.night("Apple Watch") + self.night("Oura", extra_minutes=30)
                   + [stage(0, bed - 600, bed + 8 * 3600, "iPhone")])  # the phone knows only time in bed
        self.assertEqual(self.rows("SELECT asleep_min, source_name FROM nights"), [{"asleep_min": 450.0, "source_name": "Oura"}])
        self.assertEqual(len(self.rows("SELECT * FROM nights_by_source")), 3)

    def test_the_night_is_on_the_row_of_the_day_it_ends(self):
        self.write(self.night("Apple Watch") + [day_range("StepCount", 1), total("StepCount", 1, sum=100, u="count")])
        self.assertEqual(self.rows("SELECT day, steps, asleep_min, sleep_source FROM daily"),
                         [{"day": day(1), "steps": 100.0, "asleep_min": 420.0, "sleep_source": "Apple Watch"}])


class Records(Case):
    def test_reading_a_file_twice_changes_nothing(self):
        self.write([quantity("StepCount", 10, "count", MIDNIGHT, MIDNIGHT + 60)])
        health.sync()
        sqlite3.connect(str(self.db)).execute("DELETE FROM files").connection.commit()  # as if the file were new
        health.sync()
        self.assertEqual(self.rows("SELECT count(*) AS n FROM samples"), [{"n": 1}])

    def test_a_record_deleted_on_the_phone_goes_and_stays_gone(self):
        step = quantity("StepCount", 77, "count", MIDNIGHT, MIDNIGHT + 60)
        self.write([step])
        self.write([{"k": "del", "id": step["id"]}])
        self.write([step])  # an old file read late must not bring it back
        self.assertEqual(self.rows("SELECT count(*) AS n FROM samples"), [{"n": 0}])

    def test_a_query_cannot_change_the_database(self):
        self.write([quantity("StepCount", 10, "count", MIDNIGHT, MIDNIGHT + 60)])
        with self.assertRaises(sqlite3.Error):
            health.run_sql("DELETE FROM records")

    def test_a_workout_has_its_distance_whatever_the_sport(self):
        ride = {"k": "w", "t": "HKWorkoutTypeIdentifier", "id": new_id(), "s": MIDNIGHT, "e": MIDNIGHT + 3600,
                "activity": "cycling", "duration": 3600, "src": "test.Watch", "srcName": "Apple Watch",
                "stats": {"HKQuantityTypeIdentifierDistanceCycling": {"sum": 30000, "u": "m"}}}
        self.write([ride])
        self.assertEqual(self.rows("SELECT activity, minutes, meters FROM workouts"), [{"activity": "cycling", "minutes": 60.0, "meters": 30000.0}])

    def test_the_files_the_iphone_app_wrote_in_the_simulator(self):
        shutil.copytree(HERE / "testdata/export", self.folder)
        row = self.rows("SELECT steps, distance_m, active_kcal, hr_min, hr_max, spo2, daylight_min, asleep_min, deep_min FROM daily")[0]
        self.assertEqual(row, {"steps": 1200.0, "distance_m": 13000.0, "active_kcal": 1150.0, "hr_min": 60.0, "hr_max": 180.0,
                               "spo2": 0.97, "daylight_min": 42.0, "asleep_min": 420.0, "deep_min": 60.0})
        self.assertEqual(self.rows("SELECT count(*) AS n FROM workouts"), [{"n": 3}])
        self.assertEqual(self.rows("SELECT count(*) AS n FROM samples WHERE metric = 'StepCount'"), [{"n": 1}])  # the other was deleted on the phone


class Csv(Case):
    def test_rows_come_out_as_csv_for_a_spreadsheet(self):
        self.write([day_range("StepCount", 1), total("StepCount", 1, sum=4000, u="count"), total("StepCount", 0, sum=120, u="count")])
        out = io.StringIO()
        real, sys_out = health.sys.stdout, out
        health.sys.stdout = sys_out
        try:
            code = health.main(["query", "--csv", "SELECT day, steps FROM daily ORDER BY day"])
        finally:
            health.sys.stdout = real
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().splitlines(), ["day,steps", "%s,4000" % day(1), "%s,120" % day(0)])


class Feed(Case):
    def test_no_folder_says_what_to_do(self):
        self.assertIn("Install", health.status()["problem"])

    def test_a_healthy_feed_has_no_problem(self):
        self.write([quantity("StepCount", 10, "count", MIDNIGHT, MIDNIGHT + 60)])
        out = health.status()
        self.assertTrue(out["ok"])
        self.assertIsNone(out["problem"])
        self.assertEqual(out["records"], 1)
        self.assertEqual(out["days"], 0)  # a valid export need not contain daily totals

    def test_records_can_arrive_before_the_first_export_finishes(self):
        self.write([quantity("StepCount", 10, "count", MIDNIGHT, MIDNIGHT + 60)])
        (self.folder / "status.json").rename(self.folder / "waiting")
        out = health.status()
        self.assertFalse(out["ok"])
        self.assertIsNone(out["phone_synced"])
        self.assertIn("Last sync", out["problem"])
        self.assertFalse(health.setup(wait=0)["ok"])
        self.assertEqual(health.overview()["problem"], out["problem"])
        sample = health.run_sql("SELECT value FROM samples")
        self.assertEqual(sample["rows"], [{"value": 10.0}])
        self.assertEqual(sample["problem"], out["problem"])

        self.write([day_range("StepCount", 0), total("StepCount", 0, sum=10, u="count")])
        out = health.status()
        self.assertTrue(out["ok"])
        self.assertIsNotNone(out["phone_synced"])
        self.assertEqual((out["records"], out["days"]), (1, 1))
        self.assertEqual(self.rows("SELECT steps FROM daily"), [{"steps": 10.0}])
        self.assertNotIn("problem", health.run_sql("SELECT 1"))

    def test_an_unusable_status_file_cannot_confirm_a_sync(self):
        self.write([quantity("StepCount", 10, "count", MIDNIGHT, MIDNIGHT + 60)])
        path = self.folder / "status.json"
        bad_times = [None, False, True, 0, -1, [], {}, "abc", float("nan"), float("inf"), 10**40]
        bad_files = ["{", "null", "[]", "{}"] + [json.dumps({"last_sync": t}) for t in bad_times]
        bad_files += [json.dumps({"last_sync": time.time(), "errors": ["broken"]}),
                      json.dumps({"last_sync": time.time(), "records": "broken"}),
                      json.dumps({"last_sync": time.time(), "limited_since": "broken"})]
        for data in bad_files:
            with self.subTest(data=data):
                path.write_text(data)
                out = health.status()
                self.assertFalse(out["ok"])
                self.assertIsNone(out["phone_synced"])
                self.assertEqual(out["records"], 1)

    def test_a_late_status_file_clears_the_warning_without_new_chunks(self):
        self.write([quantity("StepCount", 10, "count", MIDNIGHT, MIDNIGHT + 60)])
        status = self.folder / "status.json"
        waiting = status.rename(self.folder / "waiting")
        status.mkdir()  # the path exists but cannot be read as a file
        self.assertFalse(health.status()["ok"])
        status.rename(self.folder / "unreadable")
        waiting.rename(status)
        self.assertTrue(health.setup(wait=0)["ok"])
        self.assertEqual(health.status()["records"], 1)

    def test_status_can_arrive_before_the_records_it_announces(self):
        self.folder.mkdir()
        status = self.folder / "status.json"
        status.write_text(json.dumps({"last_sync": time.time(), "records": 0}))
        self.assertTrue(health.status()["ok"])  # Health really can have no records to share
        status.write_text(json.dumps({"last_sync": time.time(), "records": 73}))
        self.assertFalse(health.status()["ok"])
        self.assertIn("iCloud Drive", health.setup(wait=0)["problem"])
        shutil.copytree(HERE / "testdata/export/v1", self.folder / "v1")
        out = health.status()
        self.assertTrue(out["ok"])
        self.assertGreater(out["records"], 0)

    def test_specific_problems_take_priority_over_the_missing_sync_time(self):
        (self.folder / "v1").mkdir(parents=True)
        (self.folder / "status.json").write_text(json.dumps({"errors": {"days": "Could not read totals"}}))
        self.assertIn("Could not read totals", health.status()["problem"])
        (self.folder / "v1" / ".waiting.icloud").touch()
        self.assertIn("downloading", health.status()["problem"])

    def test_a_phone_that_went_quiet_is_named_in_every_answer(self):
        self.write([quantity("StepCount", 10, "count", MIDNIGHT, MIDNIGHT + 60)], synced=time.time() - 5 * 86400)
        self.assertIn("5 days ago", health.run_sql("SELECT 1")["problem"])

    def test_an_error_the_phone_reported_is_named_in_every_answer(self):
        self.write([quantity("StepCount", 10, "count", MIDNIGHT, MIDNIGHT + 60)])
        status = json.loads((self.folder / "status.json").read_text())
        status["errors"] = {"days": "Unable to invalidate interval: no data source available."}
        (self.folder / "status.json").write_text(json.dumps(status))
        out = health.run_sql("SELECT 1")
        self.assertIn("no data source available", out["problem"])
        self.assertFalse(health.status()["ok"])

    def test_a_phone_that_shares_only_recent_history_is_named_in_every_answer(self):
        self.write([quantity("StepCount", 10, "count", MIDNIGHT, MIDNIGHT + 60)])
        status = json.loads((self.folder / "status.json").read_text())
        status["limited_since"] = MIDNIGHT - 30 * 86400
        (self.folder / "status.json").write_text(json.dumps(status))
        out = health.run_sql("SELECT 1")
        self.assertEqual(out["partial_record"][:44], "The iPhone shares Health data only from " + day(30)[:4])
        self.assertEqual(health.status()["record_starts"], day(30))

    def test_a_percent_is_a_fraction_and_its_unit_says_so(self):
        self.write([quantity("OxygenSaturation", 0.97, "%", MIDNIGHT, MIDNIGHT + 60)])
        self.assertEqual(self.rows("SELECT value, unit FROM samples"), [{"value": 0.97, "unit": "fraction (0-1)"}])

    def test_every_view_in_the_overview_exists_and_none_is_left_out(self):
        self.write([])
        listed = set(health.overview()["views"])
        db = sqlite3.connect(str(self.db))
        real = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'view'")}
        db.close()
        self.assertEqual(listed - {"records"}, real)

    def test_the_overview_names_every_view_and_its_columns(self):
        self.write([day_range("StepCount", 0), total("StepCount", 0, sum=5, u="count")])
        out = health.overview()
        self.assertEqual(list(out["views"])[0], "daily")
        self.assertIn("steps", out["views"]["daily"]["columns"])
        self.assertEqual(out["metrics_with_daily_totals"][0]["metric"], "StepCount")
        for example in out["examples"]:
            health.run_sql(example)  # every example must run


class Mcp(Case):
    def ask(self, *messages):
        out = io.StringIO()
        health.mcp_serve(io.StringIO("".join(json.dumps(m) + "\n" for m in messages)), out)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_a_client_can_connect_list_the_tools_and_query(self):
        self.write([day_range("StepCount", 0), total("StepCount", 0, sum=5, u="count")])
        hello, tools, answer = self.ask(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "health_query", "arguments": {"sql": "SELECT steps FROM daily"}}})
        self.assertEqual(hello["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual([t["name"] for t in tools["result"]["tools"]], ["health_overview", "health_query"])
        self.assertEqual(json.loads(answer["result"]["content"][0]["text"])["rows"], [{"steps": 5.0}])

    def test_a_bad_query_comes_back_as_a_result_the_model_can_fix(self):
        self.write([])
        (answer,) = self.ask({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "health_query", "arguments": {"sql": "SELECT x FROM nope"}}})
        self.assertTrue(answer["result"]["isError"])
        self.assertIn("health_overview", answer["result"]["content"][0]["text"])

    def test_an_unknown_version_gets_ours_and_an_unknown_method_an_error(self):
        hello, lost, junk = self.ask(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}},
            {"jsonrpc": "2.0", "id": 2, "method": "nothing/here"},
            "not an object")[:2] + [None]
        self.assertEqual(hello["result"]["protocolVersion"], health.MCP_VERSIONS[0])
        self.assertEqual(lost["error"]["code"], -32601)


class Connect(Case):
    def test_a_client_file_gains_the_server_and_keeps_the_rest(self):
        config = Path(self.tmp.name) / "claude_desktop_config.json"
        config.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}))
        self.assertIn("connected", health.add_to_json(config, "/bin/healthsql"))
        after = json.loads(config.read_text())
        self.assertEqual(after["theme"], "dark")
        self.assertEqual(after["mcpServers"]["other"], {"command": "x"})
        self.assertEqual(after["mcpServers"]["healthsql"], {"command": "/bin/healthsql", "args": ["mcp"]})
        self.assertEqual(json.loads(Path(str(config) + ".before-healthsql").read_text())["mcpServers"], {"other": {"command": "x"}})
        self.assertEqual(health.add_to_json(config, "/bin/healthsql"), "already connected")

    def test_a_broken_client_file_is_left_alone(self):
        config = Path(self.tmp.name) / "mcp.json"
        config.write_text("{not json")
        self.assertIn("not changed", health.add_to_json(config, "/bin/healthsql"))
        self.assertEqual(config.read_text(), "{not json")

    def test_an_unknown_client_is_named_with_the_ones_that_work(self):
        self.assertIn("claude-code", health.connect(["emacs"])["emacs"])

    def test_a_copy_that_uvx_started_is_not_registered(self):
        argv, health.sys.argv = health.sys.argv, ["/Users/x/.cache/uv/archive-v0/abc/bin/healthsql"]
        self.addCleanup(setattr, health.sys, "argv", argv)
        self.assertIn("Install it first", health.connect(["cursor"])["cursor"])
        self.assertIn("install_first", health.connect([]))

    def test_setup_says_where_the_data_is_and_how_to_use_it(self):
        self.write([day_range("StepCount", 0), total("StepCount", 0, sum=5, u="count")])
        out = health.setup(wait=0)
        self.assertTrue(out["ok"])
        self.assertEqual(out["database"], str(self.db))
        self.assertIn("query", out["use_it_from_a_shell"])
        self.assertIn("healthsql", out["use_it_over_mcp"]["any_other_mcp_client"]["mcpServers"])


class Release(unittest.TestCase):
    def test_every_file_names_the_same_version(self):
        manifest = json.loads((HERE / "mcpb/manifest.json").read_text())
        server = json.loads((HERE / "server.json").read_text())
        packages = {p["registryType"]: p for p in server["packages"]}
        self.assertEqual(manifest["version"], health.VERSION)
        self.assertEqual(server["version"], health.VERSION)
        self.assertEqual(set(packages), {"pypi", "mcpb"})
        for package in packages.values():
            self.assertEqual(package["version"], health.VERSION)
        self.assertIn("/v%s/" % health.VERSION, packages["mcpb"]["identifier"])
        pypi = packages["pypi"]
        self.assertEqual(pypi["identifier"], "healthsql")
        self.assertEqual(pypi["runtimeHint"], "uvx")
        self.assertEqual(pypi["packageArguments"], [{"type": "positional", "value": "mcp", "isRequired": True}])
        self.assertEqual(pypi["transport"]["type"], "stdio")
        self.assertIn('version = "%s"' % health.VERSION, (HERE / "mcpb/pyproject.toml").read_text())

    def test_the_bundle_names_the_tools_the_server_has(self):
        manifest = json.loads((HERE / "mcpb/manifest.json").read_text())
        self.assertEqual([t["name"] for t in manifest["tools"]], [t["name"] for t in health.MCP_TOOLS])


if __name__ == "__main__":
    unittest.main()
